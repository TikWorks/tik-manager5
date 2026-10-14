"""Finding DCC executables, starting them on a scene, and revealing files.

``DccResolver.resolve("maya", "2027")`` looks, in order, at the settings file, then
``TIK_<DCC>_EXE``, then the usual install folders on every fixed drive (the version that
saved the scene when given, else the newest), then PATH. A scene saved by a version that is
not installed resolves to nothing rather than to another major version, which may not read
it (Maya 2026 hangs on a Maya 2027 scene).
"""

from __future__ import annotations

import glob
import os
import re
import string
import subprocess
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

__all__ = [
    "DISPLAY_NAMES",
    "DccExecutable",
    "DccResolver",
    "dcc_for_file",
    "display_name",
    "normalise_dcc",
    "open_in_dcc",
    "reveal",
]

KNOWN_DCCS = ("maya", "houdini", "nuke", "blender")

DISPLAY_NAMES = {
    "maya": "Maya",
    "houdini": "Houdini",
    "nuke": "Nuke",
    "blender": "Blender",
    "3dsmax": "3ds Max",
    "katana": "Katana",
    "photoshop": "Photoshop",
    "substance": "Substance",
}

_EXTENSIONS = {
    ".ma": "maya",
    ".mb": "maya",
    ".hip": "houdini",
    ".hipnc": "houdini",
    ".hiplc": "houdini",
    ".nk": "nuke",
    ".nknc": "nuke",
    ".blend": "blender",
}


def display_name(dcc: str | None) -> str:
    """``"Maya"`` for ``"maya"``; an unknown name is title-cased."""
    name = (dcc or "").strip()
    return DISPLAY_NAMES.get(name.lower(), name[:1].upper() + name[1:])


def dcc_for_file(path: str) -> str | None:
    return _EXTENSIONS.get(os.path.splitext(path)[1].lower())


def normalise_dcc(dcc: str | None, scene_path: str | None = None) -> str | None:
    """A work's ``dcc`` as one of the known names (TM4 wrote "Maya", "houdini_fx")."""
    name = (dcc or "").strip().lower()
    for known in KNOWN_DCCS:
        if name.startswith(known):
            return known
    from_file = dcc_for_file(scene_path) if scene_path else None
    return from_file or (name or None)


@dataclass(frozen=True)
class DccExecutable:
    dcc: str
    path: str
    source: str


def _fixed_drives() -> list[str]:
    if sys.platform != "win32":
        return []
    return [f"{letter}:" for letter in string.ascii_uppercase if os.path.isdir(f"{letter}:\\")]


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
    ):
        self.configured = {k.lower(): v for k, v in (configured or {}).items()}
        self.platform = platform or sys.platform
        self._env = env or os.environ.get
        self._drives = list(drives) if drives is not None else _fixed_drives()
        self._exists = exists or os.path.isfile
        self._glob = globber or glob.glob

    @property
    def windows(self) -> bool:
        return self.platform == "win32"

    def resolve(self, dcc: str, preferred_version: str | None = None) -> DccExecutable | None:
        dcc = dcc.lower()
        configured = self.configured.get(dcc)
        if configured and self._exists(configured):
            return DccExecutable(dcc, configured, "settings")
        from_env = self._env(f"TIK_{dcc.upper()}_EXE")
        if from_env and self._exists(from_env):
            return DccExecutable(dcc, from_env, "environment")
        installed = self.installed(dcc)
        if installed:
            picked = pick_version(installed, preferred_version)
            return DccExecutable(dcc, picked, "install folder") if picked else None
        for name in _path_names(dcc):
            found = self._on_path(name)
            if found:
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
            }.get(dcc, [])
        return {
            "maya": ["/usr/autodesk/maya*/bin/maya"],
            "houdini": ["/opt/hfs*/bin/houdinifx", "/opt/hfs*/bin/houdini"],
            "nuke": ["/usr/local/Nuke*/Nuke*", "/opt/Nuke*/Nuke*"],
            "blender": ["/opt/blender*/blender", "/usr/bin/blender", "/snap/bin/blender"],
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
        return found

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


def _path_names(dcc: str) -> list[str]:
    return {"houdini": ["houdinifx", "houdini"], "nuke": ["Nuke", "nuke"]}.get(dcc, [dcc])


def _version_key(path: str) -> list[int]:
    return [int(n) for n in re.findall(r"\d+", path)]


def pick_version(candidates: list[str], preferred_version: str | None) -> str | None:
    """The candidate matching ``preferred_version``, else the newest of its major version,
    else None. Without a preferred version, the newest by the numbers in its path."""
    pool = list(candidates)
    wanted = (preferred_version or "").strip()
    if wanted:
        matching = [c for c in candidates if wanted.lower() in c.lower()]
        major = re.match(r"\d+", wanted)
        if not matching and major:
            matching = [c for c in candidates if _version_key(c)[:1] == [int(major.group())]]
        if not matching:
            return None
        pool = matching
    return sorted(pool, key=lambda c: (_version_key(c), c), reverse=True)[0] if pool else None


def open_arguments(dcc: str, scene: str) -> list[str]:
    return ["-file", scene] if dcc == "maya" else [scene]


def open_in_dcc(exe: DccExecutable, scene: str, project_root: str) -> subprocess.Popen:
    """Start ``exe`` on ``scene`` with ``TIK_PROJECT_ROOT`` set."""
    env = dict(os.environ, TIK_PROJECT_ROOT=project_root)
    folder = os.path.dirname(scene)
    return subprocess.Popen(
        [exe.path, *open_arguments(exe.dcc, scene)],
        env=env,
        cwd=folder if os.path.isdir(folder) else None,
    )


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
