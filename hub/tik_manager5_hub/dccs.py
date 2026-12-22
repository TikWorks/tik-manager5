"""Finding DCC executables, starting them on a scene, and revealing files.

``DccResolver.resolve("maya", "2027")`` looks, in order, at the paths set in the hub's
Settings (one per version, ``"maya@2027"``, then one for any version, ``"maya"``), then
``TIK_<DCC>_EXE``, then the usual install folders on every fixed drive (the version that
saved the scene when given, else the newest) and the Microsoft Store, then PATH. A scene
saved by a version that is not installed resolves to nothing rather than to another major
version, which may not read it (Maya 2026 hangs on a Maya 2027 scene).
"""

from __future__ import annotations

import glob
import os
import re
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from tik_manager5.core import dccs as _registry

__all__ = [
    "KNOWN_DCCS",
    "DccExecutable",
    "DccResolver",
    "dcc_for_file",
    "display_name",
    "executable_key",
    "normalise_dcc",
    "launch_dcc",
    "open_with_viewer",
    "reveal",
    "split_executable_key",
    "starts_through_launcher",
    "version_in_path",
    "viewer_for",
]

#: Every DCC id, from the one table (``tik_manager5.core.dccs``, TM5-155).
KNOWN_DCCS = _registry.dcc_ids()


def display_name(dcc: str | None) -> str:
    """``"Maya"`` for ``"maya"``; an unknown name is title-cased."""
    return _registry.display_name(dcc)


def dcc_for_file(path: str) -> str | None:
    spec = _registry.spec_for_file(path)
    return spec.id if spec is not None else None


def normalise_dcc(dcc: str | None, scene_path: str | None = None) -> str | None:
    """A work's ``dcc`` as one of the known names (TM4 wrote "Maya", "houdini_fx")."""
    found = _registry.normalise(dcc)
    if found:
        return found
    name = (dcc or "").strip().lower()
    from_file = dcc_for_file(scene_path) if scene_path else None
    return from_file or (name or None)


@dataclass(frozen=True)
class DccExecutable:
    dcc: str
    path: str
    source: str


def _fixed_drives() -> list[str]:
    """Local fixed drives only: probing a mapped network drive that is down can stall the
    hub for seconds, and globbing install folders on every share is slow."""
    if sys.platform != "win32":
        return []
    from tik_manager5.integrations.detect import windows_fixed_drives

    return [f"{letter}:" for letter in windows_fixed_drives()]


def _store_paths(dcc: str) -> list[tuple[str, str]]:
    """``dcc``'s Microsoft Store installs here: (executable to start, version)."""
    from tik_manager5.integrations.detect import store_installs

    return [(str(install.executable), install.version) for install in store_installs(dcc)]


class DccResolver:
    def __init__(
        self,
        configured: Mapping[str, str] | None = None,
        *,
        platform: str | None = None,
        env: Callable[[str], str | None] | None = None,
        drives: Iterable[str] | None = None,
        exists: Callable[[str], bool] | None = None,
        globber: Callable[[str], list[str]] | None = None,
        store: Callable[[str], list[tuple[str, str]]] | None = None,
    ):
        self.configured = {k.lower(): v for k, v in (configured or {}).items()}
        self.platform = platform or sys.platform
        self._env = env or os.environ.get
        self._drives = list(drives) if drives is not None else _fixed_drives()
        self._exists = exists or os.path.isfile
        self._glob = globber or glob.glob
        # This computer's own packages, never for a ``platform`` that is only described.
        self._store = store or (_store_paths if platform is None else lambda dcc: [])
        self._store_found: dict[str, list[tuple[str, str]]] = {}

    @property
    def windows(self) -> bool:
        return self.platform == "win32"

    def resolve(
        self, dcc: str, preferred_version: str | None = None, *, pinned: str | None = None
    ) -> DccExecutable | None:
        """The executable to open a scene with. ``pinned`` is the version spec the project
        pins (``2025``, ``>=20.5,<21``; TM5-153): only versions it allows are picked, the
        scene's own version first when allowed, else the newest allowed. A path whose
        version cannot be read is allowed."""
        dcc = dcc.lower()
        allowed = _pinned_filter(pinned)
        if allowed is not None and preferred_version and not allowed(preferred_version):
            preferred_version = None  # the project's pin wins over the scene's version
        versioned = {
            version: path
            for key, path in self.configured.items()
            for name, version in [split_executable_key(key)]
            if name == dcc and version and self._exists(path)
            if allowed is None or allowed(version)
        }
        if versioned:
            wanted = (preferred_version or "").strip()
            if wanted:
                picked = pick_version(list(versioned), wanted)
                if picked:
                    return DccExecutable(dcc, versioned[picked], "settings")
            elif not self.configured.get(dcc) or allowed is not None:
                newest = pick_version(list(versioned), None)
                if newest:
                    return DccExecutable(dcc, versioned[newest], "settings")

        def fits(path: str) -> bool:
            if allowed is None:
                return True
            version = self.version_of(path, dcc)
            return not version or allowed(version)

        configured = self.configured.get(dcc)
        if configured and self._exists(configured) and fits(configured):
            return DccExecutable(dcc, configured, "settings")
        from_env = self._env(f"TIK_{dcc.upper()}_EXE")
        if from_env and self._exists(from_env) and fits(from_env):
            return DccExecutable(dcc, from_env, "environment")
        installed = self.installed(dcc)
        if allowed is not None:
            installed = [p for p in installed if fits(p)]
        if installed:
            # A Store path names no version, so its version stands for it.
            store = {path: version for path, version in self.store_packages(dcc) if version}
            candidates = {store.get(path, path): path for path in installed}
            picked = pick_version(list(candidates), preferred_version)
            return DccExecutable(dcc, candidates[picked], "install folder") if picked else None
        for name in _path_names(dcc):
            found = self._on_path(name)
            # A DCC on PATH fits the pin like any other (TM5-174: a Maya 2026 on PATH must not
            # open a task pinned to 2030).
            if found and fits(found):
                return DccExecutable(dcc, found, "PATH")
        return None

    def patterns(self, dcc: str) -> list[str]:
        if self.windows:
            pf = self._env("ProgramFiles") or r"C:\Program Files"
            roots: list[str] = []
            for root in [pf] + [d.rstrip("\\/") + r"\Program Files" for d in self._drives]:
                if root.lower() not in (r.lower() for r in roots):
                    roots.append(root)
            per_root = {
                "maya": [r"{r}\Autodesk\Maya*\bin\maya.exe", r"{r}\Maya*\bin\maya.exe"],
                "houdini": [
                    r"{r}\Side Effects Software\Houdini*\bin\houdinifx.exe",
                    r"{r}\Side Effects Software\Houdini*\bin\houdini.exe",
                ],
                "nuke": [r"{r}\Nuke*\Nuke*.exe"],
                "blender": [
                    r"{r}\Blender Foundation\Blender*\blender.exe",
                    r"{r}\Blender*\blender.exe",
                ],
                "3dsmax": [r"{r}\Autodesk\3ds Max *\3dsmax.exe"],
                "photoshop": [r"{r}\Adobe\Adobe Photoshop *\Photoshop.exe"],
                "krita": [r"{r}\Krita*\bin\krita.exe"],
                "substance": [
                    r"{r}\Adobe\Adobe Substance 3D Painter*\Adobe Substance 3D Painter.exe"
                ],
                "mari": [r"{r}\Mari*\Bundle\bin\Mari*.exe"],
                "katana": [r"{r}\Katana*\bin\katanaBin.exe"],
                "gaffer": [r"{r}\gaffer-*\bin\gaffer.cmd"],
                "cinema4d": [r"{r}\Maxon Cinema 4D *\Cinema 4D.exe"],
                "zbrush": [r"{r}\Maxon ZBrush *\ZBrush.exe", r"{r}\Pixologic\ZBrush *\ZBrush.exe"],
                "affinity": [
                    r"{r}\Affinity\Affinity\Affinity.exe",
                    r"{r}\Affinity\Photo *\Photo.exe",
                    r"{r}\Affinity\Designer *\Designer.exe",
                    r"{r}\Affinity\Publisher *\Publisher.exe",
                ],
            }.get(dcc, [])
            return [p.format(r=root) for root in roots for p in per_root]
        if self.platform == "darwin":
            return {
                "maya": ["/Applications/Autodesk/maya*/Maya.app/Contents/bin/maya"],
                "houdini": [
                    "/Applications/Houdini/Houdini*/Frameworks/Houdini.framework/Versions/"
                    "Current/Resources/bin/houdinifx",
                    "/Applications/Houdini/Houdini*/Frameworks/Houdini.framework/Versions/"
                    "Current/Resources/bin/houdini",
                ],
                "nuke": ["/Applications/Nuke*/Nuke*.app/Contents/MacOS/Nuke*"],
                "blender": ["/Applications/Blender*.app/Contents/MacOS/Blender"],
                "photoshop": [
                    "/Applications/Adobe Photoshop */Adobe Photoshop *.app/Contents/MacOS/"
                    "Adobe Photoshop *"
                ],
                "krita": ["/Applications/krita.app/Contents/MacOS/krita"],
                "substance": [
                    "/Applications/Adobe Substance 3D Painter*/Adobe Substance 3D Painter.app/"
                    "Contents/MacOS/Adobe Substance 3D Painter"
                ],
                "mari": ["/Applications/Mari*/Mari*.app/Contents/MacOS/Mari*"],
                "cinema4d": [
                    "/Applications/Maxon Cinema 4D */Cinema 4D.app/Contents/MacOS/Cinema 4D"
                ],
                "zbrush": ["/Applications/Maxon ZBrush */ZBrush.app/Contents/MacOS/ZBrush"],
                "affinity": [
                    "/Applications/Affinity.app/Contents/MacOS/Affinity",
                    "/Applications/Affinity Photo *.app/Contents/MacOS/Affinity Photo *",
                    "/Applications/Affinity Designer *.app/Contents/MacOS/Affinity Designer *",
                    "/Applications/Affinity Publisher *.app/Contents/MacOS/Affinity Publisher *",
                ],
            }.get(dcc, [])
        return {
            "maya": ["/usr/autodesk/maya*/bin/maya"],
            "houdini": ["/opt/hfs*/bin/houdinifx", "/opt/hfs*/bin/houdini"],
            "nuke": ["/usr/local/Nuke*/Nuke*", "/opt/Nuke*/Nuke*"],
            "blender": ["/opt/blender*/blender", "/usr/bin/blender", "/snap/bin/blender"],
            "krita": ["/usr/bin/krita", "/opt/krita*/bin/krita"],
            "substance": ["/opt/Adobe/Adobe_Substance_3D_Painter*/Adobe Substance 3D Painter"],
            "mari": ["/opt/Mari*/mari", "/usr/local/Mari*/mari"],
            "katana": ["/opt/Katana*/katana", "/usr/local/Katana*/katana"],
            "gaffer": ["/opt/gaffer-*/bin/gaffer", "/usr/local/gaffer-*/bin/gaffer"],
        }.get(dcc, [])

    def installed(self, dcc: str) -> list[str]:
        """One executable per install folder (houdinifx wins over houdini in the same bin)."""
        folders: set[str] = set()
        found: list[str] = []
        for pattern in self.patterns(dcc.lower()):
            for path in sorted(self._glob(pattern)):
                if os.path.splitext(path)[1].lower() in (".so", ".dll", ".dylib", ".py", ".txt"):
                    continue
                folder = os.path.dirname(path).lower()
                if folder not in folders:
                    folders.add(folder)
                    found.append(path)
        found.extend(path for path, _version in self.store_packages(dcc.lower()))
        return found

    def store_packages(self, dcc: str) -> list[tuple[str, str]]:
        """``dcc``'s Microsoft Store installs, (executable, version), looked up once."""
        if dcc not in self._store_found:
            self._store_found[dcc] = self._store(dcc)
        return self._store_found[dcc]

    def version_of(self, path: str, dcc: str) -> str:
        """The version of the ``dcc`` executable ``path``: what its Microsoft Store package
        says, else what its folder names."""
        for store_path, version in self.store_packages(dcc):
            if os.path.normcase(store_path) == os.path.normcase(path):
                return version
        return version_in_path(path)

    def _on_path(self, name: str) -> str | None:
        sep = ";" if self.windows else ":"
        names = [name + ext for ext in (".exe", ".bat", ".cmd")] if self.windows else [name]
        for folder in (self._env("PATH") or "").split(sep):
            if not folder:
                continue
            for candidate in names:
                path = os.path.join(folder, candidate)
                if self._exists(path):
                    return path
        return None


def executable_key(dcc: str, version: str = "") -> str:
    """The ``dcc_executables`` key of a DCC's path: ``maya@2027``, or ``maya`` for any
    version."""
    version = version.strip()
    return f"{dcc.lower()}@{version}" if version else dcc.lower()


def split_executable_key(key: str) -> tuple[str, str]:
    """(dcc, version) of a ``dcc_executables`` key; version "" for any."""
    name, _sep, version = key.partition("@")
    return name.strip().lower(), version.strip()


#: A Microsoft Store package's folder, ``<name>_<publisher>``: its digits are no version.
_STORE_FAMILY = re.compile(r"^[A-Za-z0-9.-]+_[a-z0-9]{13}$")


def starts_through_launcher(path: str) -> bool:
    """Whether ``path`` only starts the DCC and exits at once (``blender-launcher.exe``):
    its process ending does not mean that the DCC closed."""
    return re.split(r"[\\/]", path)[-1].lower() == "blender-launcher.exe"


def version_in_path(path: str) -> str:
    """The version an install folder names: ``Maya2027`` -> 2027, ``Houdini 20.5.332`` ->
    20.5.332, ``Nuke15.1v3`` -> 15.1v3, ``Blender 4.2`` -> 4.2, ``3ds Max 2025`` -> 2025,
    ``Adobe Photoshop 2025`` -> 2025, ``Maxon Cinema 4D 2024`` -> 2024, ``Mari7.0v1`` ->
    7.0v1. "" when it names none."""
    parts = re.split(r"[\\/]", path)
    for part in [*reversed(parts[:-1]), parts[-1]]:  # folders first, the file name last
        if _STORE_FAMILY.match(part):
            continue
        year = re.match(
            r"(?:3ds\s?max|adobe photoshop|maxon cinema 4d|maxon zbrush)\s?(\d{4})",
            part,
            re.IGNORECASE,
        )
        if year:
            return year.group(1)
        # Only when the version follows the name: a user folder "mario2" is not Mari 2.
        named = re.match(
            r"(?:mari|katana|gaffer)[\s-]?(\d+(?:\.\d+)*(?:v\d+)?)", part, re.IGNORECASE
        )
        if named:
            return named.group(1)
        match = re.search(r"(\d+(?:\.\d+)*(?:v\d+)?)", part)
        if match and part.lower().startswith(("maya", "houdini", "hfs", "nuke", "blender")):
            return match.group(1)
    return ""


def _pinned_filter(pinned: str | None) -> Callable[[str], bool] | None:
    """``matches(version)`` for a pinned version spec; None without a readable pin."""
    from tik_manager5.engine.preflight import VersionSpec

    if not (pinned or "").strip():
        return None
    try:
        return VersionSpec.parse(str(pinned)).matches
    except ValueError:
        return None


def _path_names(dcc: str) -> list[str]:
    return {"houdini": ["houdinifx", "houdini"], "nuke": ["Nuke", "nuke"]}.get(dcc, [dcc])


def _version_key(path: str) -> list[int]:
    return [int(n) for n in re.findall(r"\d+", path)]


def _candidate_version(candidate: str) -> str:
    """A bare version (a ``dcc_executables`` key, ``2027``) is its own; a path names its
    version in its install folder, or none."""
    if re.fullmatch(r"\d+(?:\.\d+)*(?:v\d+)?", candidate.strip()):
        return candidate.strip()
    return version_in_path(candidate)


def pick_version(candidates: list[str], preferred_version: str | None) -> str | None:
    """The candidate matching ``preferred_version``, else the newest of its major version,
    else None. Without a preferred version, the newest by the numbers in its path."""
    pool = list(candidates)
    wanted = (preferred_version or "").strip()
    if wanted:
        matching = [c for c in candidates if wanted.lower() in c.lower()]
        major = re.match(r"\d+", wanted)
        if not matching and major:
            # The major of the version a candidate names; only when none names it may one that
            # names no version (/usr/bin/blender, Krita (x64)) be it, as fits() allows for pins.
            wanted_major = int(major.group())
            majors = {c: re.match(r"\d+", _candidate_version(c)) for c in candidates}
            readable = [c for c, m in majors.items() if m and int(m.group()) == wanted_major]
            matching = readable or [c for c, m in majors.items() if not m]
        if not matching:
            return None
        pool = matching
    return sorted(pool, key=lambda c: (_version_key(c), c), reverse=True)[0] if pool else None


def open_arguments(dcc: str, scene: str) -> list[str]:
    return ["-file", scene] if dcc == "maya" else [scene]


def _add_zbrush_plugin_folder(env: dict[str, str]) -> None:
    """Put Tik Manager's ZBrush folder first on ``ZBRUSH_PLUGIN_PATH``: ZBrush runs the Tik
    Manager script from it (TM5-98)."""
    from tik_manager5.integrations.detect import Host
    from tik_manager5.integrations.install import zbrush_dir

    folder = str(zbrush_dir(Host.current()))
    current = [p for p in env.get("ZBRUSH_PLUGIN_PATH", "").split(os.pathsep) if p]
    if folder not in current:
        env["ZBRUSH_PLUGIN_PATH"] = os.pathsep.join([folder] + current)


def launch_dcc(
    exe: DccExecutable,
    project_root: str,
    *,
    scene: str | None = None,
    profile: Any = None,
    task_id: str | None = None,
    runtime_dir: str | None = None,
    plugin_dirs: Sequence[str] = (),
    popen: Callable[..., Any] | None = None,
) -> Any:
    """Start ``exe`` for a task (TM5-174), on ``scene`` or on no scene, with the launch
    ``profile``'s environment, paths and arguments (``tik_manager5.engine.launch``) and
    ``runtime_dir``, the folder the DCC serves the hub from so the hub attaches on its own."""
    from tik_manager5.engine.launch import launch_environment

    env = launch_environment(
        profile,
        project_root=project_root,
        task_id=task_id,
        runtime_dir=runtime_dir,
        plugin_dirs=plugin_dirs,
    )
    if exe.dcc == "zbrush":
        _add_zbrush_plugin_folder(env)
    args = [exe.path, *(getattr(profile, "args", ()) or ())]
    if scene:
        args += open_arguments(exe.dcc, scene)
    folder = os.path.dirname(scene) if scene else project_root
    return (popen or subprocess.Popen)(
        args, env=env, cwd=folder if folder and os.path.isdir(folder) else None
    )


#: File extension -> the user's ``viewers`` setting that opens it (TM4's viewer executables).
_VIEWERS = {
    ".abc": "alembic_viewer",
    ".usd": "usd_viewer",
    ".usda": "usd_viewer",
    ".usdc": "usd_viewer",
    ".usdz": "usd_viewer",
    ".fbx": "fbx_viewer",
    ".mov": "video_player",
    ".mp4": "video_player",
    ".avi": "video_player",
    ".mkv": "video_player",
    ".webm": "video_player",
}
_IMAGES = {".exr", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".dpx", ".tga", ".hdr", ".bmp"}


def viewer_for(path: str) -> str | None:
    """The ``viewers`` key for a file: an image is a sequence when its name has a frame
    number or the path is a folder of images. None when no viewer setting covers it."""
    ext = os.path.splitext(path)[1].lower()
    if ext in _VIEWERS:
        return _VIEWERS[ext]
    if ext in _IMAGES:
        name = os.path.basename(path)
        is_sequence = bool(re.search(r"(#+|%0\d+d|\$F\d*|[._]\d{3,}\.)", name))
        return "sequence_viewer" if is_sequence else "image_viewer"
    if os.path.isdir(path):
        try:
            names = os.listdir(path)
        except OSError:
            return None
        images = [n for n in names if os.path.splitext(n)[1].lower() in _IMAGES]
        return "sequence_viewer" if len(images) > 1 else None
    return None


def open_with_viewer(path: str, viewers: Mapping[str, str]) -> str:
    """Open ``path`` with the viewer the user set for its type, else with the program the
    system opens it with. Returns what opened it (for the status line)."""
    key = viewer_for(path)
    exe = str(viewers.get(key) or "").strip() if key else ""
    if exe:
        subprocess.Popen([exe, path], cwd=os.path.dirname(path) or None)
        return os.path.basename(exe)
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])
    return "the system viewer"


def reveal(path: str) -> None:
    """Show ``path`` selected in Explorer / Finder, or open its folder (Linux). A missing
    file reveals its nearest existing folder."""
    is_file = os.path.isfile(path)
    folder = os.path.dirname(path) if is_file else path
    while folder and not os.path.isdir(folder):
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent
    if sys.platform == "win32":
        args = ["explorer.exe", f"/select,{path}" if is_file else folder]
    elif sys.platform == "darwin":
        args = ["open", "-R", path] if is_file else ["open", folder]
    else:
        args = ["xdg-open", folder]
    subprocess.Popen(args)


def has_scene_for(version: dict[str, Any] | None, dcc: dict[str, Any] | None) -> bool:
    """Whether a publish version has an element ``dcc`` opens as a scene (one of its
    ``formats``), so Work from Publish can open it (TM5-115)."""
    if not version or not dcc:
        return False
    formats = {str(f).lower().lstrip(".") for f in dcc.get("formats") or ()}
    for element in version.get("elements") or ():
        ext = os.path.splitext(str(element.get("path", "")))[1].lower().lstrip(".")
        if not element.get("bundled") and (not formats or ext in formats):
            return True
    return False
