"""Find Maya, Houdini, Nuke, Blender, 3ds Max, Krita, Photoshop, Substance 3D Painter,
Mari, Katana, Gaffer, Cinema 4D, ZBrush and Affinity on this computer.

Where it looks, in order (duplicates of one executable are reported once):

1. ``TIK_<DCC>_EXE`` (the same variables the hub reads);
2. the usual install folders:

   - Windows, in ``Program Files`` on every local drive (``D:\\Program Files`` too):
     ``Autodesk\\Maya*``, ``Side Effects Software\\Houdini*``,
     ``Nuke*``, ``Blender Foundation\\Blender*``, ``Autodesk\\3ds Max *``,
     ``Adobe\\Adobe Photoshop *``, ``Krita*``, ``Adobe\\Adobe Substance 3D Painter*``,
     ``Mari*``, ``Katana*``, ``gaffer-*``, ``Maxon Cinema 4D *``, ``Maxon ZBrush *``
     (``Pixologic\\ZBrush *``), ``Affinity\\*``, plus the install folders the registry
     lists (Autodesk, SideFX and Adobe keys, and the uninstall entries), and Blender from
     the Microsoft Store; 3ds Max runs on Windows only;
   - macOS: ``/Applications/Autodesk/maya*``, ``/Applications/Houdini/Houdini*``,
     ``/Applications/Nuke*``, ``/Applications/Blender*.app``,
     ``/Applications/Adobe Photoshop *``, ``/Applications/krita.app``,
     ``/Applications/Adobe Substance 3D Painter*``, ``/Applications/Maxon Cinema 4D *``,
     ``/Applications/Maxon ZBrush *``, ``/Applications/Affinity*.app`` (and
     ``~/Applications``);
   - Linux: ``/usr/autodesk/maya*``, ``/opt/autodesk/maya*``, ``/opt/hfs*``,
     ``/usr/local/Nuke*``, ``/opt/Nuke*``, ``/opt/blender*``, the Blender snap,
     ``/opt/krita*``, ``/opt/Adobe/Adobe_Substance_3D_Painter*``, ``/opt/Mari*``,
     ``/usr/local/Mari*``, ``/opt/Katana*``,
     ``/opt/gaffer-*``;

3. ``PATH``.

The Python each DCC embeds is read from its files (``python311.dll``,
``libpython3.11.so``, ``python3.11/``, ``Python.framework/Versions/3.11``) and, when the
files do not say, taken from the vendor's published version for that release.
Photoshop embeds no Python: its Tik Manager panel (UXP) talks to Tik Manager's own
Python, so what matters is that the release runs the panel (Photoshop 2023 or newer).
Affinity runs no Python and no plugins: Tik Manager drives it from its own Python, so
every Affinity release is supported. ZBrush runs Python from ZBrush 2026.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any

from tik_manager5.core import dccs

__all__ = [
    "DCCS",
    "DISPLAY",
    "MIN_PYTHON",
    "MIN_ZBRUSH",
    "DccInstall",
    "Host",
    "detect",
    "detect_dcc",
    "store_installs",
    "windows_fixed_drives",
]

DCCS = dccs.dcc_ids()
DISPLAY = {spec.id: spec.display for spec in dccs.DCC_SPECS}
#: The oldest DCC Python the bridge and engine run in (docs/maintaining/testing-on-windows.md).
MIN_PYTHON = (3, 9)
#: The oldest Photoshop that runs the Tik Manager panel (UXP manifest v5, 24.4).
MIN_PHOTOSHOP = 2023
#: The first ZBrush with Python.
MIN_ZBRUSH = 2026

# Ancestor folder names that carry the DCC version.
_VERSION_DIR = {
    "maya": re.compile(r"^maya(\d{4})", re.IGNORECASE),
    "houdini": re.compile(r"^(?:houdini\s?|hfs)(\d+\.\d+(?:\.\d+)?)", re.IGNORECASE),
    "nuke": re.compile(r"^nuke(\d+\.\d+(?:v\d+)?)", re.IGNORECASE),
    "blender": re.compile(r"^blender[- ]?(\d+\.\d+)", re.IGNORECASE),
    "3dsmax": re.compile(r"^3ds\s?max\s?(\d{4})", re.IGNORECASE),
    "photoshop": re.compile(r"^adobe photoshop (?:cc )?(\d{4})", re.IGNORECASE),
    "krita": re.compile(r"^krita[- ]?(\d+\.\d+(?:\.\d+)?)", re.IGNORECASE),
    "substance": re.compile(r"^adobe substance 3d painter[- ]?(\d+(?:\.\d+)*)", re.IGNORECASE),
    "mari": re.compile(r"^mari\s?(\d+\.\d+(?:v\d+)?)", re.IGNORECASE),
    "katana": re.compile(r"^katana\s?(\d+\.\d+(?:v\d+)?)", re.IGNORECASE),
    "gaffer": re.compile(r"^gaffer-(\d+\.\d+(?:\.\d+)*)", re.IGNORECASE),
    "cinema4d": re.compile(r"^(?:maxon )?cinema 4d (\d{4}(?:\.\d+)*|[rs]\d+)", re.IGNORECASE),
    "zbrush": re.compile(r"^(?:maxon )?zbrush ?(\d{4}(?:\.\d+)*)", re.IGNORECASE),
    "affinity": re.compile(
        r"^(?:affinity )?(?:photo|designer|publisher) ?(\d+)(?:\.app)?$", re.IGNORECASE
    ),
    # Trigger3 runs inside Maya and has no executable of its own to find.
    "trigger3": re.compile(r"^trigger ?(\d+(?:\.\d+)*)$", re.IGNORECASE),
}
_BLENDER_DATA_DIR = re.compile(r"^\d+\.\d+$")
_NUKE_EXE = re.compile(r"^nuke\d+\.\d+(v\d+)?(\.exe)?$", re.IGNORECASE)

# What each release ships, for when the files do not say (vendor release notes).
_MAYA_PYTHON = {"2022": "3.7", "2023": "3.9", "2024": "3.10", "2025": "3.11", "2026": "3.11"}
_HOUDINI_PYTHON = {"19.0": "3.7", "19.5": "3.9", "20.0": "3.10", "20.5": "3.11", "21.0": "3.11"}
_NUKE_PYTHON = {"13": "3.7", "14": "3.9", "15": "3.10", "16": "3.11"}
_KRITA_PYTHON = {"5.1": "3.8", "5.2": "3.10"}
_MARI_PYTHON = {"5.0": "3.7", "6.0": "3.9", "7.0": "3.10"}
_GAFFER_PYTHON = {"1.3": "3.10", "1.4": "3.10", "1.5": "3.11"}
_CINEMA4D_PYTHON = {
    "R23": "3.7",
    "R24": "3.9",
    "R25": "3.9",
    "S26": "3.9",
    "2023": "3.9",
    "2024": "3.11",
    "2025": "3.11",
    "2026": "3.11",
}
#: ZBrush runs Python from 2026 on (2026.0 bundles 3.11); 2025 and earlier have none.
_ZBRUSH_PYTHON = {"2026": "3.11"}
_KATANA_PYTHON = {"5.0": "3.7", "6.0": "3.9", "6.5": "3.9", "7.0": "3.10", "8.0": "3.11"}
_MAX_PYTHON = {"2022": "3.7", "2023": "3.9", "2024": "3.10", "2025": "3.11", "2026": "3.11"}
_BLENDER_PYTHON = {
    "2.93": "3.9",
    **{f"3.{n}": "3.10" for n in range(7)},
    "4.0": "3.10",
    **{f"4.{n}": "3.11" for n in range(1, 6)},
    "5.0": "3.11",
}

_PYTHON_NAMES = (
    re.compile(r"^python3(\d{1,2})\.dll$", re.IGNORECASE),  # python311.dll
    re.compile(r"^libpython3\.(\d{1,2})"),  # libpython3.11.so.1.0, libpython3.11.dylib
    re.compile(r"^python3\.(\d{1,2})$"),  # lib/python3.11
    re.compile(r"^python3(\d{1,2})$", re.IGNORECASE),  # Houdini's python311 folder
    re.compile(r"^3\.(\d{1,2})$"),  # Python.framework/Versions/3.11
)


@dataclass(frozen=True)
class Host:
    """The computer being looked at. ``Host.current()`` is this one; tests build fakes.

    ``root`` stands for ``/`` in macOS and Linux paths; ``program_files`` and ``documents``
    are the Windows folders; ``registry(dcc)`` lists install folders the Windows registry
    names for a DCC; ``store(dcc)`` lists its Microsoft Store packages as ``(executable to
    start, folder the DCC is in)``.
    """

    system: str  # "windows" | "macos" | "linux"
    home: Path
    env: Mapping[str, str] = field(default_factory=dict)
    root: Path = Path("/")
    program_files: tuple[Path, ...] = ()
    documents: Path | None = None
    path_dirs: tuple[Path, ...] = ()
    registry: Callable[[str], list[Path]] | None = None
    store: Callable[[str], list[tuple[Path, Path]]] | None = None

    def at(self, posix_path: str) -> Path:
        """``/opt/hfs*`` under this host's root."""
        return self.root.joinpath(*PurePosixPath(posix_path).parts[1:])

    @property
    def windows_documents(self) -> Path:
        return self.documents or self.home / "Documents"

    @classmethod
    def current(cls) -> Host:
        env = dict(os.environ)
        home = Path.home()
        path_dirs = tuple(Path(p) for p in env.get("PATH", "").split(os.pathsep) if p)
        if sys.platform == "win32":
            program_files: list[Path] = []
            for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
                value = env.get(key)
                if value and Path(value) not in program_files:
                    program_files.append(Path(value))
            if not program_files:
                program_files.append(Path("C:/Program Files"))
            for folder in drive_program_files(Path(f"{d}:/") for d in windows_fixed_drives()):
                if folder not in program_files:
                    program_files.append(folder)
            return cls(
                system="windows",
                home=home,
                env=env,
                program_files=tuple(program_files),
                documents=_windows_documents(),
                path_dirs=path_dirs,
                registry=_windows_registry,
                store=_windows_store,
            )
        system = "macos" if sys.platform == "darwin" else "linux"
        return cls(system=system, home=home, env=env, path_dirs=path_dirs)


@dataclass(frozen=True)
class DccInstall:
    """One installed DCC."""

    dcc: str
    version: str
    executable: Path
    install_dir: Path
    python: str | None = None
    #: "files" (read from the install) or "release" (what that release ships)
    python_from: str = ""
    #: "environment", "install folder", "registry", "Microsoft Store" or "PATH"
    source: str = ""

    @property
    def label(self) -> str:
        return f"{DISPLAY[self.dcc]} {self.version}".strip()

    @property
    def pref_version(self) -> str:
        """The version the DCC names its user folders by (Houdini ``20.5``, Blender ``4.2``)."""
        if self.dcc in ("houdini", "blender"):
            return ".".join(self.version.split(".")[:2])
        return self.version

    @property
    def supported(self) -> bool | None:
        """Whether its Python runs the bridge (Photoshop: whether it runs the panel); None
        when unknown."""
        if self.dcc == "photoshop":
            return int(self.version) >= MIN_PHOTOSHOP if self.version.isdigit() else None
        if self.dcc == "affinity":
            return True  # driven from Tik Manager's own Python
        if self.dcc == "zbrush":
            year = self.version[:4]
            return int(year) >= MIN_ZBRUSH if year.isdigit() else None
        if not self.python:
            return None
        major, _, minor = self.python.partition(".")
        try:
            return (int(major), int(minor)) >= MIN_PYTHON
        except ValueError:
            return None

    def to_json(self) -> dict:
        return {
            "dcc": self.dcc,
            "version": self.version,
            "executable": str(self.executable),
            "install_dir": str(self.install_dir),
            "python": self.python,
            "python_from": self.python_from,
            "supported": self.supported,
            "source": self.source,
        }


# Detection ------------------------------------------------------------------


def detect(host: Host | None = None, dccs: Iterable[str] = DCCS) -> list[DccInstall]:
    """Every install of ``dccs`` found on ``host``, newest version first per DCC."""
    host = host or Host.current()
    if host.system == "windows" and host.registry is _windows_registry:
        # The Uninstall tree is the same for every DCC: walk it once for this call.
        entries = _uninstall_entries()
        host = replace(host, registry=lambda dcc: _windows_registry(dcc, entries))
    found: list[DccInstall] = []
    for dcc in dccs:
        found.extend(detect_dcc(host, dcc))
    return found


def detect_dcc(host: Host, dcc: str) -> list[DccInstall]:
    if dcc not in DCCS:
        raise ValueError(f"unknown DCC {dcc!r}; expected one of {', '.join(DCCS)}")
    seen: set[str] = set()
    out: list[DccInstall] = []

    def add(exe: Path, source: str, start: Path | None = None) -> None:
        """``start``: what to run instead of ``exe`` (a Store app's alias)."""
        if not exe.is_file():
            return
        key = _key(exe)
        if key in seen:
            return
        install = _describe(host, dcc, exe, source)
        if install is None:
            return
        if start is not None:
            install = replace(install, executable=start)
        seen.add(key)
        # One entry per install folder (Houdini ships houdini and houdinifx side by side).
        if any(_key(o.install_dir) == _key(install.install_dir) for o in out):
            return
        out.append(install)

    env_exe = host.env.get(f"TIK_{dcc.upper()}_EXE")
    if env_exe:
        add(Path(env_exe), "environment")
    for exe in _install_folder_candidates(host, dcc):
        add(exe, "install folder")
    if host.system == "windows" and host.registry is not None:
        for folder in host.registry(dcc):
            for exe in _executables_in(host, dcc, Path(folder)):
                add(exe, "registry")
    if host.system == "windows" and host.store is not None:
        for alias, folder in host.store(dcc):
            for exe in _executables_in(host, dcc, folder):
                add(exe, "Microsoft Store", start=alias)
    for exe in _on_path(host, dcc):
        add(exe, "PATH")
    out.sort(key=lambda i: _natural(i.version), reverse=True)
    return out


def store_installs(dcc: str) -> list[DccInstall]:
    """``dcc`` from the Microsoft Store on this computer, newest first; [] elsewhere than
    on Windows. ``executable`` is the alias that starts it."""
    if sys.platform != "win32":
        return []
    return detect_dcc(Host(system="windows", home=Path.home(), store=_windows_store), dcc)


def _key(path: Path) -> str:
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    return os.path.normcase(str(resolved))


def _natural(version: str) -> tuple:
    return tuple(int(p) if p.isdigit() else -1 for p in re.split(r"[.v]", version) if p)


def _glob(base: Path, pattern: str) -> list[Path]:
    if not base.is_dir():
        return []
    try:
        return sorted(base.glob(pattern))
    except OSError:
        return []


def _install_folder_candidates(host: Host, dcc: str) -> list[Path]:
    out: list[Path] = []
    if host.system == "windows":
        patterns = {
            "maya": ["Autodesk/Maya*/bin/maya.exe"],
            "houdini": [
                "Side Effects Software/Houdini*/bin/houdinifx.exe",
                "Side Effects Software/Houdini*/bin/houdini.exe",
            ],
            "nuke": ["Nuke*/Nuke*.exe"],
            "blender": ["Blender Foundation/Blender*/blender.exe"],
            "3dsmax": ["Autodesk/3ds Max */3dsmax.exe"],
            "photoshop": ["Adobe/Adobe Photoshop */Photoshop.exe"],
            "krita": ["Krita*/bin/krita.exe"],
            "substance": ["Adobe/Adobe Substance 3D Painter*/Adobe Substance 3D Painter.exe"],
            "mari": ["Mari*/Bundle/bin/Mari*.exe"],
            "katana": ["Katana*/bin/katanaBin.exe"],
            "gaffer": ["gaffer-*/bin/gaffer.cmd"],
            "cinema4d": ["Maxon Cinema 4D */Cinema 4D.exe"],
            "zbrush": ["Maxon ZBrush */ZBrush.exe", "Pixologic/ZBrush */ZBrush.exe"],
            "affinity": [
                "Affinity/Affinity/Affinity.exe",
                "Affinity/Photo */Photo.exe",
                "Affinity/Designer */Designer.exe",
                "Affinity/Publisher */Publisher.exe",
            ],
            "trigger3": [],
        }[dcc]
        for base in host.program_files:
            for pattern in patterns:
                out.extend(_glob(base, pattern))
    elif host.system == "macos":
        apps = [host.at("/Applications"), host.home / "Applications"]
        patterns = {
            "maya": ["Autodesk/maya*/Maya.app/Contents/bin/maya"],
            "houdini": [
                "Houdini/Houdini*/Frameworks/Houdini.framework/Versions/Current/Resources/bin/houdinifx",
                "Houdini/Houdini*/Frameworks/Houdini.framework/Versions/Current/Resources/bin/houdini",
            ],
            "nuke": ["Nuke*/Nuke*.app/Contents/MacOS/Nuke*"],
            "blender": ["Blender*.app/Contents/MacOS/Blender"],
            "3dsmax": [],
            "photoshop": [
                "Adobe Photoshop */Adobe Photoshop *.app/Contents/MacOS/Adobe Photoshop *"
            ],
            "krita": ["krita.app/Contents/MacOS/krita"],
            "substance": [
                "Adobe Substance 3D Painter*/Adobe Substance 3D Painter.app"
                "/Contents/MacOS/Adobe Substance 3D Painter"
            ],
            "mari": ["Mari*/Mari*.app/Contents/MacOS/Mari*"],
            "katana": [],
            "gaffer": ["gaffer-*/bin/gaffer"],
            "cinema4d": ["Maxon Cinema 4D */Cinema 4D.app/Contents/MacOS/Cinema 4D"],
            "zbrush": ["Maxon ZBrush */ZBrush.app/Contents/MacOS/ZBrush"],
            "affinity": [
                "Affinity.app/Contents/MacOS/Affinity",
                "Affinity Photo *.app/Contents/MacOS/Affinity Photo *",
                "Affinity Designer *.app/Contents/MacOS/Affinity Designer *",
                "Affinity Publisher *.app/Contents/MacOS/Affinity Publisher *",
            ],
            "trigger3": [],
        }[dcc]
        for base in apps:
            for pattern in patterns:
                out.extend(_glob(base, pattern))
    else:
        patterns = {
            "maya": ["/usr/autodesk/maya*/bin/maya", "/opt/autodesk/maya*/bin/maya"],
            "houdini": ["/opt/hfs*/bin/houdinifx", "/opt/hfs*/bin/houdini"],
            "nuke": ["/usr/local/Nuke*/Nuke*", "/opt/Nuke*/Nuke*"],
            "blender": ["/opt/blender*/blender", "/snap/blender/current/blender"],
            "3dsmax": [],
            "photoshop": [],
            "krita": ["/opt/krita*/bin/krita"],
            "substance": ["/opt/Adobe/Adobe_Substance_3D_Painter*/Adobe Substance 3D Painter"],
            "mari": ["/opt/Mari*/mari", "/usr/local/Mari*/mari"],
            "katana": ["/opt/Katana*/katana", "/usr/local/Katana*/katana"],
            "gaffer": ["/opt/gaffer-*/bin/gaffer", "/usr/local/gaffer-*/bin/gaffer"],
            # Cinema 4D runs only as a command line renderer on Linux; ZBrush and Affinity
            # have no Linux release.
            "cinema4d": [],
            "zbrush": [],
            "affinity": [],
            "trigger3": [],
        }[dcc]
        for pattern in patterns:
            out.extend(_glob(host.root, pattern.lstrip("/")))
    if dcc == "nuke":
        out = [p for p in out if _NUKE_EXE.match(p.name)]
    return out


def _executables_in(host: Host, dcc: str, folder: Path) -> list[Path]:
    """Executables inside an install folder the registry named."""
    names = {
        "maya": ["bin/maya.exe"],
        "houdini": ["bin/houdinifx.exe", "bin/houdini.exe"],
        "nuke": [],
        "blender": ["blender.exe"],
        "3dsmax": ["3dsmax.exe"],
        "photoshop": ["Photoshop.exe"],
        "krita": ["bin/krita.exe"],
        "substance": ["Adobe Substance 3D Painter.exe"],
        "mari": [],
        "katana": ["bin/katanaBin.exe"],
        "gaffer": ["bin/gaffer.cmd"],
        "cinema4d": ["Cinema 4D.exe"],
        "zbrush": ["ZBrush.exe"],
        "affinity": ["Affinity.exe", "Photo.exe", "Designer.exe", "Publisher.exe"],
        "trigger3": [],
    }[dcc]
    out = [folder / n for n in names]
    if dcc == "nuke":
        out = [p for p in _glob(folder, "Nuke*.exe") if _NUKE_EXE.match(p.name)]
    return out


def _on_path(host: Host, dcc: str) -> list[Path]:
    names = {
        "maya": ["maya"],
        "houdini": ["houdinifx", "houdini"],
        "nuke": ["Nuke", "nuke"],
        "blender": ["blender"],
        "3dsmax": ["3dsmax"] if host.system == "windows" else [],
        "photoshop": [],
        "krita": ["krita"],
        "substance": [],
        "mari": ["mari"],
        "katana": ["katana"],
        "gaffer": ["gaffer"],
        "cinema4d": [],
        "zbrush": [],
        "affinity": [],
        "trigger3": [],
    }[dcc]
    suffixes = [".exe"] if host.system == "windows" else [""]
    out = []
    for folder in host.path_dirs:
        for name in names:
            for suffix in suffixes:
                candidate = folder / (name + suffix)
                if candidate.is_file():
                    out.append(candidate)
    return out


def _describe(host: Host, dcc: str, exe: Path, source: str) -> DccInstall | None:
    real = Path(os.path.realpath(exe))
    install_dir, version = _install_dir_and_version(host, dcc, real)
    python, python_from = _python_for(dcc, real, install_dir, version)
    return DccInstall(
        dcc=dcc,
        version=version,
        executable=exe,
        install_dir=install_dir,
        python=python,
        python_from=python_from,
        source=source,
    )


def _install_dir_and_version(host: Host, dcc: str, exe: Path) -> tuple[Path, str]:
    if dcc == "blender":
        data = _blender_data_dir(host, exe)
        if data is not None:
            install = exe.parent
            if host.system == "macos" and exe.parent.name == "MacOS":
                install = exe.parents[2]
            return install, data.name
    pattern = _VERSION_DIR[dcc]
    for ancestor in exe.parents:
        match = pattern.match(ancestor.name)
        if match:
            return ancestor, match.group(1)
    if dcc == "affinity" and exe.name.split(".")[0] == "Affinity":
        # Affinity 3 is one app named just "Affinity" (Photo, Designer and Publisher were
        # three apps up to version 2).
        app = exe.parents[2] if host.system == "macos" else exe.parent
        return app, "3"
    fallback = exe.parent.parent if exe.parent.name.lower() == "bin" else exe.parent
    return fallback, ""


def _blender_data_dir(host: Host, exe: Path) -> Path | None:
    """Blender's ``<major>.<minor>`` folder next to the executable (or the distro's)."""
    candidates = [exe.parent, exe.parent.parent / "Resources"]
    if host.system == "linux":
        candidates.append(host.at("/usr/share/blender"))
    for folder in candidates:
        dirs = [d for d in _listdir(folder) if _BLENDER_DATA_DIR.match(d.name) and d.is_dir()]
        if dirs:
            return max(dirs, key=lambda d: _natural(d.name))
    return None


def _listdir(folder: Path) -> list[Path]:
    try:
        return list(folder.iterdir())
    except OSError:
        return []


def _python_probe_dirs(dcc: str, exe: Path, install_dir: Path, version: str) -> list[Path]:
    framework = "Frameworks/Python.framework/Versions"
    if dcc == "maya":
        return [
            install_dir / "bin",
            install_dir / "lib",
            install_dir / "Maya.app/Contents" / framework,
        ]
    if dcc == "houdini":
        return [
            install_dir / "bin",
            install_dir,
            install_dir / "python/lib",
            install_dir / framework,
        ]
    if dcc == "nuke":
        return [exe.parent, exe.parent / "lib", exe.parent.parent / framework]
    if dcc == "3dsmax":
        return [install_dir, install_dir / "Python"]
    if dcc in ("photoshop", "affinity", "cinema4d", "zbrush", "trigger3"):
        return []  # Affinity has no Python; Cinema 4D's and ZBrush's come from the table
    if dcc == "gaffer":
        return [install_dir / "bin", install_dir / "lib"]
    if dcc == "katana":
        return [install_dir / "bin", install_dir / "bin" / "python", install_dir / "lib"]
    if dcc == "mari":
        return [install_dir / "Bundle" / "bin", install_dir / "Bundle" / "lib", exe.parent]
    if dcc == "substance":
        return [
            exe.parent,
            exe.parent / "resources" / "pythonsdk",
            exe.parent.parent / framework,
        ]
    if dcc == "krita":
        return [install_dir / "bin", install_dir / "lib", exe.parent.parent / framework]
    data = [
        exe.parent / version,
        exe.parent.parent / "Resources" / version,
    ]
    return [d / sub for d in data for sub in ("python/bin", "python/lib")]


def _python_for(dcc: str, exe: Path, install_dir: Path, version: str) -> tuple[str | None, str]:
    found: list[tuple[int, int]] = []
    for folder in _python_probe_dirs(dcc, exe, install_dir, version):
        for entry in _listdir(folder):
            for pattern in _PYTHON_NAMES:
                match = pattern.match(entry.name)
                if match:
                    found.append((3, int(match.group(1))))
                    break
    if found:
        major, minor = max(found)
        return f"{major}.{minor}", "files"
    table = {
        "maya": (_MAYA_PYTHON, version),
        "houdini": (_HOUDINI_PYTHON, ".".join(version.split(".")[:2])),
        "nuke": (_NUKE_PYTHON, version.split(".")[0]),
        "blender": (_BLENDER_PYTHON, ".".join(version.split(".")[:2])),
        "3dsmax": (_MAX_PYTHON, version),
        "photoshop": ({}, version),
        "krita": (_KRITA_PYTHON, ".".join(version.split(".")[:2])),
        "substance": ({}, version),
        "mari": (_MARI_PYTHON, version.split("v")[0]),
        "katana": (_KATANA_PYTHON, version.split("v")[0]),
        "gaffer": (_GAFFER_PYTHON, ".".join(version.split(".")[:2])),
        "cinema4d": (_CINEMA4D_PYTHON, version.split(".")[0].upper()),
        "zbrush": (_ZBRUSH_PYTHON, version.split(".")[0]),
        "affinity": ({}, version),
        "trigger3": ({}, version),
    }[dcc]
    known = table[0].get(table[1])
    return (known, "release") if known else (None, "")


# Windows --------------------------------------------------------------------

_UNINSTALL_NAMES = {
    "maya": re.compile(r"^Autodesk Maya \d{4}", re.IGNORECASE),
    "houdini": re.compile(r"^Houdini", re.IGNORECASE),
    "nuke": re.compile(r"^Nuke\s?\d", re.IGNORECASE),
    "blender": re.compile(r"^Blender", re.IGNORECASE),
    "3dsmax": re.compile(r"^Autodesk 3ds Max \d{4}", re.IGNORECASE),
    "photoshop": re.compile(r"^Adobe Photoshop (?:CC )?\d{4}", re.IGNORECASE),
    "krita": re.compile(r"^Krita", re.IGNORECASE),
    "substance": re.compile(r"^Adobe Substance 3D Painter", re.IGNORECASE),
    "mari": re.compile(r"^Mari\s?\d", re.IGNORECASE),
    "katana": re.compile(r"^Katana\s?\d", re.IGNORECASE),
    "gaffer": re.compile(r"^Gaffer", re.IGNORECASE),
    "cinema4d": re.compile(r"^(?:Maxon )?Cinema 4D", re.IGNORECASE),
    "zbrush": re.compile(r"^(?:Maxon |Pixologic )?ZBrush", re.IGNORECASE),
    "affinity": re.compile(r"^Affinity", re.IGNORECASE),
    "trigger3": re.compile(r"^Tik Trigger", re.IGNORECASE),
}


def _reg_subkeys(winreg, root, path):  # pragma: no cover - Windows only
    try:
        with winreg.OpenKey(root, path) as key:
            index = 0
            while True:
                try:
                    yield winreg.EnumKey(key, index)
                except OSError:
                    return
                index += 1
    except OSError:
        return


def _reg_value(winreg, root, path, name):  # pragma: no cover - Windows only
    try:
        with winreg.OpenKey(root, path) as key:
            return str(winreg.QueryValueEx(key, name)[0])
    except OSError:
        return None


_UNINSTALL_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"


def _uninstall_entries() -> list[tuple[Any, str, str]]:  # pragma: no cover - Windows only
    """``(hive, key path, DisplayName)`` of every Uninstall entry, HKLM before HKCU: read
    once per ``detect`` and matched against each DCC's name there."""
    try:
        import winreg
    except ImportError:
        return []
    entries: list[tuple[Any, str, str]] = []
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for sub in _reg_subkeys(winreg, root, _UNINSTALL_KEY):
            path = rf"{_UNINSTALL_KEY}\{sub}"
            entries.append((root, path, _reg_value(winreg, root, path, "DisplayName") or ""))
    return entries


def _windows_registry(
    dcc: str, uninstall: list[tuple[Any, str, str]] | None = None
) -> list[Path]:  # pragma: no cover - Windows only
    """Install folders the registry names for ``dcc``. ``uninstall`` is the Uninstall
    entries already read (``_uninstall_entries``); left out, they are read now."""
    try:
        import winreg
    except ImportError:
        return []
    hklm = winreg.HKEY_LOCAL_MACHINE

    def subkeys(root, path):
        return _reg_subkeys(winreg, root, path)

    def value(root, path, name):
        return _reg_value(winreg, root, path, name)

    folders: list[Path] = []
    if dcc == "maya":
        for sub in subkeys(hklm, r"SOFTWARE\Autodesk\Maya"):
            found = value(
                hklm, rf"SOFTWARE\Autodesk\Maya\{sub}\Setup\InstallPath", "MAYA_INSTALL_LOCATION"
            )
            if found:
                folders.append(Path(found))
    elif dcc == "3dsmax":
        for sub in subkeys(hklm, r"SOFTWARE\Autodesk\3dsMax"):
            found = value(hklm, rf"SOFTWARE\Autodesk\3dsMax\{sub}", "Installdir")
            if found:
                folders.append(Path(found))
    elif dcc == "photoshop":
        for sub in subkeys(hklm, r"SOFTWARE\Adobe\Photoshop"):
            found = value(hklm, rf"SOFTWARE\Adobe\Photoshop\{sub}", "ApplicationPath")
            if found:
                folders.append(Path(found))
    elif dcc == "houdini":
        for sub in subkeys(hklm, r"SOFTWARE\Side Effects Software"):
            if sub.lower().startswith("houdini"):
                found = value(hklm, rf"SOFTWARE\Side Effects Software\{sub}", "InstallPath")
                if found:
                    folders.append(Path(found))
    entries = uninstall if uninstall is not None else _uninstall_entries()
    for root, path, name in entries:
        if _UNINSTALL_NAMES[dcc].match(name):
            location = value(root, path, "InstallLocation")
            if location:
                folders.append(Path(location))
    return folders


#: The Microsoft Store packages of a DCC: the package name, the folder the DCC is in inside
#: the package, and the alias that starts it.
_STORE_PACKAGES = {
    "blender": (
        re.compile(r"^BlenderFoundation\.Blender", re.IGNORECASE),
        "Blender",
        "blender-launcher.exe",
    ),
}
_PACKAGES_KEY = (
    r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion"
    r"\AppModel\Repository\Packages"
)


def _windows_store(dcc: str) -> list[tuple[Path, Path]]:
    """``dcc``'s Microsoft Store packages, as ``(alias, folder)``. The registry names them:
    ``Program Files\\WindowsApps`` itself cannot be listed. Windows refuses to run the
    executable inside a package, so the DCC is started through its alias."""
    if dcc not in _STORE_PACKAGES:
        return []
    try:
        import winreg
    except ImportError:
        return []
    package_name, subfolder, alias = _STORE_PACKAGES[dcc]
    local = os.environ.get("LOCALAPPDATA")
    aliases = (Path(local) if local else Path.home() / "AppData" / "Local") / "Microsoft"
    out: list[tuple[Path, Path]] = []
    user = winreg.HKEY_CURRENT_USER
    for full_name in _reg_subkeys(winreg, user, _PACKAGES_KEY):
        if not package_name.match(full_name):
            continue
        root = _reg_value(winreg, user, rf"{_PACKAGES_KEY}\{full_name}", "PackageRootFolder")
        if root:
            # <name>_<version>_<arch>_<resource>_<publisher>; its aliases: <name>_<publisher>
            parts = full_name.split("_")
            family = f"{parts[0]}_{parts[-1]}"
            out.append((aliases / "WindowsApps" / family / alias, Path(root) / subfolder))
    return out


def drive_program_files(drives: Iterable[Path]) -> list[Path]:
    """The ``Program Files`` folders on ``drives``: DCCs installed on a second drive
    (``D:\\Program Files\\gaffer-1.5.15.0-windows``) with no registry entry are found."""
    out: list[Path] = []
    for drive in drives:
        for name in ("Program Files", "Program Files (x86)"):
            if (drive / name).is_dir():
                out.append(drive / name)
    return out


def windows_fixed_drives() -> list[str]:  # pragma: no cover - Windows only
    """This computer's local fixed drive letters. Network, removable and optical drives
    are left out: looking at a disconnected one can stall for seconds."""
    try:
        import ctypes

        kernel = ctypes.windll.kernel32  # type: ignore[attr-defined]
        mask = int(kernel.GetLogicalDrives())
    except Exception:
        return []
    fixed = 3  # DRIVE_FIXED
    return [
        letter
        for i, letter in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
        if mask >> i & 1 and kernel.GetDriveTypeW(f"{letter}:\\") == fixed
    ]


def _windows_documents() -> Path | None:  # pragma: no cover - Windows only
    """The shell's Documents folder (it may be redirected, e.g. to OneDrive)."""
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            raw = str(winreg.QueryValueEx(key, "Personal")[0])
        return Path(os.path.expandvars(raw))
    except (ImportError, OSError):
        return None
