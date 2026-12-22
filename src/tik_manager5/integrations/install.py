"""Install (and remove) the Tik Manager integration in each DCC's user folders.

The files are the bridge's own (``tik_bridge.<dcc>_setup``), written without the DCC
running:

- Maya: ``tik_bridge.mod`` in ``$MAYA_APP_DIR/modules`` (``Documents\\maya``,
  ``~/Library/Preferences/Autodesk/maya``, ``~/maya``); every Maya version reads it.
- Houdini: ``packages/tik_bridge.json`` in each version's user folder (``houdini20.5``).
- Nuke: marked blocks in ``~/.nuke/init.py`` and ``menu.py``; the rest of the files
  (TM4's block included) is left alone.
- Blender: the ``tik_manager5_menu`` add-on in each version's ``scripts/addons`` plus a small
  ``scripts/startup`` module that enables it, so nothing has to be ticked.
- 3ds Max (Windows): ``scripts/startup/tik_manager5.ms`` and the
  ``scripts/tik_manager5_startup.py`` it runs, in each version's user folder
  (``%LOCALAPPDATA%\\Autodesk\\3dsMax\\2025 - 64bit\\ENU``).
- Krita: the ``tik_manager5_menu`` Python plugin in ``pykrita`` (``%APPDATA%\\krita``,
  ``~/.local/share/krita``, ``~/Library/Application Support/krita``), switched on in
  ``kritarc`` so nothing has to be ticked in the Python Plugin Manager.
- Substance 3D Painter: ``tik_manager5_menu.py`` in its ``python/startup`` folder
  (``Documents/Adobe/Adobe Substance 3D Painter``, or the first folder of
  ``SUBSTANCE_PAINTER_PLUGINS_PATH``), which adds the Tik Manager menu.
- Mari: ``tik_manager5_menu.py`` in its Scripts folder
  (``Documents\\Mari\\Scripts``, ``~/Mari/Scripts``), which adds the Tik Manager menu.
- Katana: a marked block in ``~/.katana/init.py`` and the ``Shelves/tik_manager5`` shelf;
  the rest of ``init.py`` (TM4's block included) is left alone.
- Gaffer: ``gui/tik_manager5.py`` in the user's startup folder (``~/gaffer/startup``),
  which every Gaffer version reads.
- Cinema 4D: the ``tik_manager5`` plugin (``tik_manager5.pyp``) in the ``plugins`` folder
  of each version's preferences (``%APPDATA%\\Maxon\\Maxon Cinema 4D 2025_<id>``,
  ``~/Library/Preferences/Maxon/...``); Cinema 4D makes that folder on its first start.
- ZBrush (2026 and newer: 2025 and older have no Python): ``tik_manager5.py`` in each
  ZBrush asset folder's ``ZStartup\\ZPlugs64``
  (``%APPDATA%\\Maxon\\Maxon ZBrush 2026_<id>``), which ZBrush keeps on
  ``ZBRUSH_PLUGIN_PATH`` itself, and in Tik Manager's ZBrush folder
  (``%LOCALAPPDATA%\\Tik\\zbrush``), which the hub adds when it starts ZBrush (the asset
  folder appears only once ZBrush has run).
- Affinity: the "Tik Manager Affinity" launcher in Tik Manager's Affinity folder
  (``%LOCALAPPDATA%\\Tik\\affinity``): Affinity runs no Python and takes no plugins, so
  Tik Manager drives it from outside (``tik_bridge.affinity_setup``).
- Trigger: the ``tik_manager`` provider and ``tik_publish`` action plugins under
  ``plugins`` in Tik Manager's Trigger folder (``%LOCALAPPDATA%\\Tik\\trigger3``), and a
  ``tik_trigger3.mod`` in Maya's user modules folder that puts that folder on
  ``TRIGGER_PLUGIN_PATH``. Trigger runs inside Maya, so nothing is
  detected: it is installed only when named (``tik dcc install trigger3``).
- Photoshop: the Tik Manager 5 panel (UXP), its ``.ccx`` and the launcher of the host it
  talks to, in Tik Manager's Photoshop folder (``%LOCALAPPDATA%\\Tik\\photoshop``);
  the ``.ccx`` is then added to Photoshop with Adobe's plugin installer when Creative
  Cloud has it (every Photoshop version shares the one panel).

Running it again rewrites the same files. Removing takes out only what it wrote.

Blender, Krita, Substance Painter and (possibly) Mari import the installed file by its own
name, so it must never be called ``tik_manager5``: it would hide the engine's package from
the DCC. Installs before 5.0.0a3 did that; installing and removing both clear those files.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

import tik_manager5
from tik_manager5.integrations.detect import DCCS, DISPLAY, MIN_ZBRUSH, DccInstall, Host

__all__ = [
    "Action",
    "Target",
    "engine_path_for_dccs",
    "find_bridge",
    "install",
    "is_installed",
    "targets",
    "uninstall",
]

_VERSION_DIR = re.compile(r"^\d+\.\d+$")
_HOUDINI_PREF = re.compile(r"^houdini(\d+\.\d+)$")
_MAX_PREF = re.compile(r"^(\d{4}) - 64bit$")
_ZBRUSH_ASSETS = re.compile(r"^(?:Maxon )?ZBrush (\d{4})\S*_[0-9A-Fa-f]{6,}$", re.IGNORECASE)
_C4D_PREF = re.compile(r"^(?:Maxon )?Cinema 4D (\S+?)_[0-9A-Fa-f]{6,}$", re.IGNORECASE)
#: The bridge module of each DCC's setup (``3dsmax`` is not a Python name).
_SETUP_MODULES = {"3dsmax": "max_setup"}
#: Whether a Photoshop install also runs Adobe's plugin installer (tests turn it off).
PHOTOSHOP_REGISTER: dict = {"enabled": True}
#: What the file (or Krita's plugin folder) is called in the DCCs that import it by name,
#: and what installs before 5.0.0a3 called it.
_MENU_NAMES = ("tik_manager5_menu", "tik_manager5")


@dataclass
class Action:
    """What happened in one DCC user folder."""

    dcc: str
    label: str
    status: str  # "installed" | "removed" | "not installed" | "skipped" | "failed"
    paths: list[str] = field(default_factory=list)
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.status != "failed"

    def to_json(self) -> dict:
        return {
            "dcc": self.dcc,
            "label": self.label,
            "status": self.status,
            "paths": self.paths,
            "note": self.note,
        }


@dataclass(frozen=True)
class Target:
    """One user folder of one DCC (per version for Houdini and Blender)."""

    dcc: str
    label: str
    folder: Path


# Locating the bridge and the engine -------------------------------------------


def find_bridge(env: dict[str, str] | None = None) -> Path:
    """The folder holding the ``tik_bridge`` package.

    ``TIK_BRIDGE_PATH`` first, then ``bridge`` beside the engine's ``src`` (a source
    checkout and the installers use that layout), then an importable ``tik_bridge``.
    """
    env = dict(os.environ) if env is None else env
    candidates: list[Path] = []
    for entry in (env.get("TIK_BRIDGE_PATH") or "").split(os.pathsep):
        if entry:
            candidates.append(Path(entry))
    tik_dir = Path(tik_manager5.__file__).resolve().parent
    candidates += [tik_dir.parent.parent / "bridge", tik_dir.parent]
    spec = importlib.util.find_spec("tik_bridge")
    if spec is not None and spec.origin:
        candidates.append(Path(spec.origin).resolve().parent.parent)
    for candidate in candidates:
        if (candidate / "tik_bridge" / "maya_setup" / "__init__.py").is_file():
            return candidate.resolve()
    raise LookupError(
        "the DCC bridge (tik_bridge) was not found; set TIK_BRIDGE_PATH to the folder "
        "that holds it (the 'bridge' folder of Tik Manager 5)"
    )


def engine_path_for_dccs() -> str:
    """The folder DCCs add to ``sys.path`` to import the engine, or ``""``.

    That is the folder holding the ``tik_manager5`` package (``src`` in a checkout or an install).
    A ``site-packages`` folder is not offered: it would put that Python's packages in the
    DCC's Python.
    """
    folder = Path(tik_manager5.__file__).resolve().parent.parent
    if folder.name.lower() in ("site-packages", "dist-packages"):
        return ""
    return str(folder)


#: Beside the user's settings file; the bridge reads it (``tik_bridge.session``).
HUB_PYTHON_FILE = "hub_python.txt"


def record_hub_python(python: str | None = None) -> str | None:
    """Remember ``python`` (default: this one) as the Python that runs the hub, for DCCs
    that bring no PySide6 of their own (Houdini, Nuke). Only a Python 3.11+ with PySide6
    is recorded; returns its path, or None when it could not run the hub."""
    import importlib.util

    from tik_manager5.engine.settings import user_settings_path

    python = python or sys.executable
    if python == sys.executable:
        try:
            runs = sys.version_info >= (3, 11) and importlib.util.find_spec("PySide6")
        except (ImportError, ValueError):
            runs = False
        if not runs or not python:
            return None
    path = user_settings_path().parent / HUB_PYTHON_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(python) + "\n", encoding="utf-8")
    except OSError:
        return None
    return str(python)


def _setup_module(bridge: Path, dcc: str) -> ModuleType:
    if str(bridge) not in sys.path:
        sys.path.insert(0, str(bridge))
    return importlib.import_module("tik_bridge." + _SETUP_MODULES.get(dcc, f"{dcc}_setup"))


# User folders -------------------------------------------------------------------


def maya_app_dir(host: Host) -> Path:
    if host.env.get("MAYA_APP_DIR"):
        return Path(host.env["MAYA_APP_DIR"])
    if host.system == "windows":
        return host.windows_documents / "maya"
    if host.system == "macos":
        return host.home / "Library" / "Preferences" / "Autodesk" / "maya"
    return host.home / "maya"


def houdini_pref_dir(host: Host, version: str) -> Path:
    override = host.env.get("HOUDINI_USER_PREF_DIR")
    if override:
        return Path(override.replace("__HVER__", version))
    if host.system == "windows":
        return host.windows_documents / f"houdini{version}"
    if host.system == "macos":
        return host.home / "Library" / "Preferences" / "houdini" / version
    return host.home / f"houdini{version}"


def _existing_houdini_versions(host: Host) -> set[str]:
    if host.system == "macos":
        base = host.home / "Library" / "Preferences" / "houdini"
        return {p.name for p in _dirs(base, _VERSION_DIR)}
    base = host.windows_documents if host.system == "windows" else host.home
    return {_HOUDINI_PREF.match(p.name).group(1) for p in _dirs(base, _HOUDINI_PREF)}


def blender_config_dir(host: Host) -> Path:
    if host.system == "windows":
        appdata = host.env.get("APPDATA")
        base = Path(appdata) if appdata else host.home / "AppData" / "Roaming"
        return base / "Blender Foundation" / "Blender"
    if host.system == "macos":
        return host.home / "Library" / "Application Support" / "Blender"
    xdg = host.env.get("XDG_CONFIG_HOME")
    return (Path(xdg) if xdg else host.home / ".config") / "blender"


def blender_scripts_dir(host: Host, version: str) -> Path:
    override = host.env.get("BLENDER_USER_SCRIPTS")
    if override:
        return Path(override)
    return blender_config_dir(host) / version / "scripts"


def nuke_dir(host: Host) -> Path:
    return host.home / ".nuke"


def max_user_dir(host: Host) -> Path:
    """``%LOCALAPPDATA%\\Autodesk\\3dsMax``: one ``<year> - 64bit`` folder per version."""
    local = host.env.get("LOCALAPPDATA")
    base = Path(local) if local else host.home / "AppData" / "Local"
    return base / "Autodesk" / "3dsMax"


def max_scripts_dirs(host: Host, version: str) -> list[Path]:
    """The ``scripts`` folders of a 3ds Max version: one per language folder it has
    (``ENU``, ``DEU``...), ``ENU`` when it has none yet."""
    folder = max_user_dir(host) / f"{version} - 64bit"
    languages = [p for p in _dirs(folder) if len(p.name) == 3 and p.name.isalpha()]
    return [p / "scripts" for p in languages] or [folder / "ENU" / "scripts"]


def krita_dir(host: Host) -> Path:
    """Krita's resource folder, which holds ``pykrita``."""
    if host.system == "windows":
        appdata = host.env.get("APPDATA")
        return (Path(appdata) if appdata else host.home / "AppData" / "Roaming") / "krita"
    if host.system == "macos":
        return host.home / "Library" / "Application Support" / "krita"
    xdg = host.env.get("XDG_DATA_HOME")
    return (Path(xdg) if xdg else host.home / ".local" / "share") / "krita"


def kritarc_path(host: Host) -> Path:
    """Krita's settings file, where Python plugins are switched on."""
    if host.system == "windows":
        local = host.env.get("LOCALAPPDATA")
        return (Path(local) if local else host.home / "AppData" / "Local") / "kritarc"
    if host.system == "macos":
        return host.home / "Library" / "Preferences" / "kritarc"
    xdg = host.env.get("XDG_CONFIG_HOME")
    return (Path(xdg) if xdg else host.home / ".config") / "kritarc"


def substance_dir(host: Host) -> Path:
    """Substance 3D Painter's user Python folder (it holds ``startup``)."""
    override = host.env.get("SUBSTANCE_PAINTER_PLUGINS_PATH", "")
    first = next((p for p in override.split(os.pathsep) if p.strip()), "")
    if first:
        return Path(first)
    documents = host.windows_documents if host.system == "windows" else host.home / "Documents"
    return documents / "Adobe" / "Adobe Substance 3D Painter" / "python"


def mari_scripts_dir(host: Host) -> Path:
    """Mari's user Scripts folder, which Mari runs on start."""
    if host.system == "windows":
        return host.windows_documents / "Mari" / "Scripts"
    return host.home / "Mari" / "Scripts"


def katana_dir(host: Host) -> Path:
    """Katana's user folder (``~/.katana``), which holds ``init.py`` and ``Shelves``."""
    return host.home / ".katana"


def gaffer_startup_dir(host: Host) -> Path:
    """Gaffer's user startup folder (``~/gaffer/startup``), read by every version."""
    return host.home / "gaffer" / "startup"


def tik_app_dir(host: Host, app: str) -> Path:
    """Tik Manager's own folder for an app (``%LOCALAPPDATA%\\Tik\\<app>``)."""
    if host.system == "windows":
        local = host.env.get("LOCALAPPDATA")
        base = Path(local) if local else host.home / "AppData" / "Local"
        return base / "Tik" / app
    if host.system == "macos":
        return host.home / "Library" / "Application Support" / "Tik" / app
    return host.home / ".local" / "share" / "tik" / app


def photoshop_dir(host: Host) -> Path:
    """Tik Manager's Photoshop folder: the panel, its ``.ccx`` and the host launcher."""
    return tik_app_dir(host, "photoshop")


def zbrush_dir(host: Host) -> Path:
    """Tik Manager's ZBrush folder: the start-up script ZBrush runs from
    ``ZBRUSH_PLUGIN_PATH``."""
    return tik_app_dir(host, "zbrush")


def zbrush_asset_dirs(host: Host) -> list[tuple[str, Path]]:
    """(year, plugin folder) of every ZBrush asset folder (``Maxon ZBrush 2026_1A2B3C4D``)
    of a release with Python: its ``ZStartup/ZPlugs64``, which ZBrush puts on
    ``ZBRUSH_PLUGIN_PATH`` itself and runs the Python files of when it starts (not the
    asset folder itself). So Tik Manager loads in a ZBrush the artist starts themselves,
    not only from the hub."""
    found = []
    for path in _dirs(cinema4d_prefs_dir(host)):
        match = _ZBRUSH_ASSETS.match(path.name)
        if match and int(match.group(1)) >= MIN_ZBRUSH:
            found.append((match.group(1), path / "ZStartup" / "ZPlugs64"))
    return found


def affinity_dir(host: Host) -> Path:
    """Tik Manager's Affinity folder: the launcher and the artists' working copies."""
    return tik_app_dir(host, "affinity")


def trigger3_dir(host: Host) -> Path:
    """Tik Manager's Trigger folder: ``plugins`` holds the provider and the Tik Publish
    action, the folder to put on ``TRIGGER_PLUGIN_PATH``."""
    return tik_app_dir(host, "trigger3")


def cinema4d_prefs_dir(host: Host) -> Path:
    """Maxon's user folder: one preferences folder per Cinema 4D version and one asset
    folder per ZBrush version."""
    if host.system == "windows":
        appdata = host.env.get("APPDATA")
        return (Path(appdata) if appdata else host.home / "AppData" / "Roaming") / "Maxon"
    if host.system == "macos":
        return host.home / "Library" / "Preferences" / "Maxon"
    return host.home / ".config" / "Maxon"


def cinema4d_plugin_dirs(host: Host) -> list[Path]:
    """``plugins`` of every Cinema 4D preferences folder (``Maxon Cinema 4D 2025_1A2B3C4D``)."""
    return [p / "plugins" for p in _dirs(cinema4d_prefs_dir(host), _C4D_PREF)]


def _dirs(base: Path, pattern: re.Pattern[str] | None = None) -> list[Path]:
    """The folders in ``base``, sorted; with ``pattern``, only those whose name matches it.
    The name is matched before the stat: a home folder on a NAS can hold hundreds of entries."""
    try:
        return sorted(
            p for p in base.iterdir() if (pattern is None or pattern.match(p.name)) and p.is_dir()
        )
    except OSError:
        return []


def targets(host: Host, dcc: str, installs: Sequence[DccInstall]) -> list[Target]:
    """The user folders to write into for ``dcc``: one per detected version, plus folders of
    versions that are not installed any more but left settings behind."""
    mine = [i for i in installs if i.dcc == dcc]
    name = DISPLAY[dcc]
    if dcc == "maya":
        return [Target(dcc, name, maya_app_dir(host) / "modules")]
    if dcc == "nuke":
        return [Target(dcc, name, nuke_dir(host))]
    if dcc == "krita":
        folder = krita_dir(host)
        return [Target(dcc, name, folder / "pykrita")] if mine or folder.is_dir() else []
    if dcc == "photoshop":
        folder = photoshop_dir(host)
        return [Target(dcc, name, folder)] if mine or folder.is_dir() else []
    if dcc == "cinema4d":
        return [
            Target(dcc, f"{name} {_C4D_PREF.match(f.parent.name).group(1)}", f)
            for f in cinema4d_plugin_dirs(host)
        ]
    if dcc == "trigger3":
        # Trigger runs inside Maya, so there is nothing to detect: install when asked.
        return [Target(dcc, name, trigger3_dir(host))]
    if dcc == "zbrush":
        folder = zbrush_dir(host)
        own = [Target(dcc, name, folder)] if mine or folder.is_dir() else []
        return own + [Target(dcc, f"{name} {y}", p) for y, p in zbrush_asset_dirs(host)]
    if dcc == "affinity":
        folder = tik_app_dir(host, dcc)
        return [Target(dcc, name, folder)] if mine or folder.is_dir() else []
    if dcc == "gaffer":
        folder = gaffer_startup_dir(host)
        return [Target(dcc, name, folder)] if mine or folder.parent.is_dir() else []
    if dcc == "katana":
        folder = katana_dir(host)
        return [Target(dcc, name, folder)] if mine or folder.is_dir() else []
    if dcc == "mari":
        folder = mari_scripts_dir(host)
        return [Target(dcc, name, folder)] if mine or folder.parent.is_dir() else []
    if dcc == "substance":
        folder = substance_dir(host)
        return [Target(dcc, name, folder / "startup")] if mine or folder.is_dir() else []
    if dcc == "3dsmax":
        if host.system != "windows":
            return []
        versions = {i.pref_version for i in mine if i.pref_version}
        versions |= {_MAX_PREF.match(p.name).group(1) for p in _dirs(max_user_dir(host), _MAX_PREF)}
        return [
            Target(dcc, f"{name} {v}" + ("" if f.parent.name == "ENU" else f" {f.parent.name}"), f)
            for v in sorted(versions)
            for f in max_scripts_dirs(host, v)
        ]
    if dcc == "houdini":
        versions = {i.pref_version for i in mine if i.pref_version} | _existing_houdini_versions(
            host
        )
        if host.env.get("HOUDINI_USER_PREF_DIR") and "__HVER__" not in host.env.get(
            "HOUDINI_USER_PREF_DIR", ""
        ):
            versions = {"any"} if versions else set()
        return [
            Target(dcc, f"{name} {v}", houdini_pref_dir(host, v) / "packages")
            for v in sorted(versions)
        ]
    versions = {i.pref_version for i in mine if i.pref_version}
    versions |= {p.name for p in _dirs(blender_config_dir(host), _VERSION_DIR)}
    if host.env.get("BLENDER_USER_SCRIPTS"):
        versions = {"any"} if versions else set()
    return [Target(dcc, f"{name} {v}", blender_scripts_dir(host, v)) for v in sorted(versions)]


# Install and remove -------------------------------------------------------------


def install(
    host: Host,
    dccs: Iterable[str],
    installs: Sequence[DccInstall],
    bridge: Path,
    engine_path: str,
) -> list[Action]:
    """Write the integration for each of ``dccs`` into its user folders."""
    actions: list[Action] = []
    for dcc in dccs:
        _check(dcc)
        found = targets(host, dcc, installs)
        old = _without_python(dcc, installs)
        if old:
            actions.append(Action(dcc, DISPLAY[dcc], "skipped", note=old))
            continue
        if not found:
            note = "no version found to install into"
            if dcc == "cinema4d" and any(i.dcc == dcc for i in installs):
                # Cinema 4D makes its preferences folder (where plugins go) on its first start.
                note = "start Cinema 4D once so it makes its preferences folder, then install again"
            actions.append(Action(dcc, DISPLAY[dcc], "skipped", note=note))
            continue
        for target in found:
            actions.append(_install_one(host, target, bridge, engine_path))
    return actions


def _without_python(dcc: str, installs: Sequence[DccInstall]) -> str:
    """Why ``dcc`` cannot run Tik Manager when every version found is too old for it, or
    an empty string. Only ZBrush: its releases before 2026 have no Python at all."""
    mine = [i for i in installs if i.dcc == dcc]
    if dcc != "zbrush" or not mine or any(i.supported for i in mine):
        return ""
    found = ", ".join(i.label for i in mine)
    verb = "has" if len(mine) == 1 else "have"
    return f"{found} {verb} no Python: Tik Manager needs ZBrush {MIN_ZBRUSH} or newer"


def _drop_zbrush_asset_root_copy(setup: ModuleType, folder: Path) -> list[str]:
    """Remove the copy an earlier install left in the asset folder itself, where ZBrush
    never looks (it runs ``ZStartup/ZPlugs64``)."""
    if folder.parts[-2:] != ("ZStartup", "ZPlugs64"):
        return []
    return list(setup.uninstall(str(folder.parent.parent)))


def _install_one(host: Host, target: Target, bridge: Path, engine_path: str) -> Action:
    folder = str(target.folder)
    try:
        setup = _setup_module(bridge, target.dcc)
        if target.dcc == "maya":
            paths = [setup.install_module(folder, str(bridge), engine_path)]
        elif target.dcc == "houdini":
            paths = [setup.install_package(folder, str(bridge), engine_path)]
        elif target.dcc == "nuke":
            paths = list(setup.install(folder, str(bridge), engine_path))
        elif target.dcc == "3dsmax":
            paths = list(setup.install(folder, str(bridge), engine_path))
        elif target.dcc == "krita":
            paths = setup.install(folder, str(bridge), engine_path, str(kritarc_path(host)))
        elif target.dcc in (
            "substance",
            "mari",
            "katana",
            "gaffer",
            "cinema4d",
            "zbrush",
            "trigger3",
        ):
            paths = setup.install(folder, str(bridge), engine_path)
            if target.dcc == "zbrush":
                _drop_zbrush_asset_root_copy(setup, target.folder)
            if target.dcc == "trigger3":
                modules = str(maya_app_dir(host) / "modules")
                paths = [*paths, setup.install_maya_module(modules, folder)]
        elif target.dcc == "affinity":
            paths = list(setup.install(folder, str(bridge), engine_path))
        elif target.dcc == "photoshop":
            paths = list(setup.install(folder, str(bridge), engine_path))
            if PHOTOSHOP_REGISTER.get("enabled"):
                note = setup.register(paths[1])
                return Action(target.dcc, target.label, "installed", paths, note=note)
        else:
            if host.system == "windows":
                # A folder that Blender from the Microsoft Store makes in AppData is hidden
                # from other programs; one already there is shared. The hub finds Blender's
                # sidecar in this one (tik_manager5.sidecar.discovery).
                tik_app_dir(host, "run").mkdir(parents=True, exist_ok=True)
            paths = [
                setup.install_addon(str(target.folder / "addons"), str(bridge), engine_path),
                setup.install_enabler(str(target.folder / "startup")),
            ]
    except (OSError, RuntimeError, ImportError, UnicodeError) as exc:
        return Action(target.dcc, target.label, "failed", note=str(exc))
    return Action(target.dcc, target.label, "installed", [str(p) for p in paths])


def uninstall(
    host: Host, dccs: Iterable[str], installs: Sequence[DccInstall], bridge: Path | None
) -> list[Action]:
    """Remove what ``install`` wrote, from every user folder it could have written to.

    Removes the files of Maya, Houdini, 3ds Max, Blender, Krita, Substance, Mari, Gaffer
    and Photoshop itself; the other DCCs' setup modules know what they wrote, so without a
    bridge Nuke, Katana, Cinema 4D, ZBrush, Affinity and Trigger are skipped.
    """
    actions: list[Action] = []
    for dcc in dccs:
        _check(dcc)
        for target in targets(host, dcc, installs):
            actions.append(_uninstall_one(host, target, bridge))
    return actions


def _uninstall_one(host: Host, target: Target, bridge: Path | None) -> Action:
    folder = target.folder
    try:
        if target.dcc == "maya":
            # Inline so it needs no bridge; matches maya_setup.module_file_text's first line.
            mod = folder / "tik_bridge.mod"
            removed = []
            if mod.is_file() and mod.read_text(errors="replace").startswith("+ tik_bridge "):
                mod.unlink()
                removed.append(str(mod))
        elif target.dcc == "houdini":
            # Inline so it needs no bridge; matches houdini_setup.PACKAGE_NAME + ".json".
            package = folder / "tik_bridge.json"
            removed = []
            if package.is_file():
                package.unlink()
                removed.append(str(package))
        elif target.dcc == "3dsmax":
            removed = []
            for path in (
                folder / "startup" / "tik_manager5.ms",
                folder / "tik_manager5_startup.py",
            ):
                if path.is_file():
                    path.unlink()
                    removed.append(str(path))
        elif target.dcc == "krita":
            removed = []
            for name in _MENU_NAMES:
                if not _is_ours(folder / name / "__init__.py"):
                    continue
                desktop = folder / f"{name}.desktop"
                if desktop.is_file():
                    desktop.unlink()
                    removed.append(str(desktop))
                _remove_tree(folder / name)
                removed.append(str(folder / name))
            kritarc = kritarc_path(host)
            if removed and kritarc.is_file():
                keys = tuple(f"enable_{name}=" for name in _MENU_NAMES)
                lines = kritarc.read_text(encoding="utf-8").splitlines()
                kept = [line for line in lines if not line.startswith(keys)]
                kritarc.write_text("\n".join(kept) + "\n", encoding="utf-8")
        elif target.dcc in ("substance", "mari", "gaffer"):
            removed = []
            if target.dcc == "gaffer":
                paths = [folder / "gui" / "tik_manager5.py"]
            else:
                paths = [folder / f"{name}.py" for name in _MENU_NAMES]
            for path in paths:
                if _is_ours(path):
                    path.unlink()
                    removed.append(str(path))
        elif target.dcc == "photoshop":
            removed = []
            for name in ("plugin", "tik_manager5.ccx", "tik_photoshop.vbs"):
                path = folder / name
                if path.is_dir():
                    _remove_tree(path)
                    removed.append(str(path))
                elif path.is_file():
                    path.unlink()
                    removed.append(str(path))
            app = folder / "Tik Manager Photoshop.app"
            if app.is_dir():
                _remove_tree(app)
                removed.append(str(app))
            if removed and bridge is not None and PHOTOSHOP_REGISTER.get("enabled"):
                note = _setup_module(bridge, "photoshop").unregister()
                return Action(target.dcc, target.label, "removed", removed, note=note)
        elif target.dcc in ("cinema4d", "zbrush", "affinity", "trigger3"):
            if bridge is None:
                return Action(target.dcc, target.label, "skipped", note="no bridge to read")
            setup = _setup_module(bridge, target.dcc)
            removed = list(setup.uninstall(str(folder)))
            if target.dcc == "zbrush":
                removed += _drop_zbrush_asset_root_copy(setup, folder)
            if target.dcc == "trigger3":
                removed += setup.uninstall_maya_module(str(maya_app_dir(host) / "modules"))
        elif target.dcc == "katana":
            if bridge is None:
                return Action(target.dcc, target.label, "skipped", note="no bridge to read")
            removed = list(_setup_module(bridge, "katana").uninstall(str(folder)))
        elif target.dcc == "nuke":
            if bridge is None:
                return Action(target.dcc, target.label, "skipped", note="no bridge to read")
            removed = list(_setup_module(bridge, "nuke").uninstall(str(folder)))
        else:
            removed = []
            for path in [folder / "addons" / f"{name}.py" for name in _MENU_NAMES]:
                if _is_ours(path):
                    path.unlink()
                    removed.append(str(path))
            enabler = folder / "startup" / "tik_manager5_enable.py"
            if enabler.is_file():
                enabler.unlink()
                removed.append(str(enabler))
    except (OSError, ImportError, UnicodeError) as exc:
        return Action(target.dcc, target.label, "failed", note=str(exc))
    return Action(target.dcc, target.label, "removed" if removed else "not installed", removed)


def _is_ours(path: Path) -> bool:
    """Whether ``path`` is a menu file ``tik dcc install`` wrote (its first line says so)."""
    if not path.is_file():
        return False
    first = path.read_text(encoding="utf-8", errors="replace").partition("\n")[0]
    return first.startswith(("# Tik Manager 5 for ", '"""Tik Manager 5 for '))


def _has_menu_file(folder: Path, suffix: str = ".py") -> bool:
    """Whether ``folder`` holds the menu file, under its old name too: such an install still
    has to be refreshed, or taken out when the artist unticks the DCC in the installer."""
    return any(_is_ours(folder / f"{name}{suffix}") for name in _MENU_NAMES)


def _remove_tree(path: Path) -> None:
    import shutil

    shutil.rmtree(path)


def _check(dcc: str) -> None:
    if dcc not in DCCS:
        raise ValueError(f"unknown DCC {dcc!r}; expected one of {', '.join(DCCS)}")


def is_installed(host: Host, install: DccInstall) -> bool:
    """Whether the integration files are in place for this DCC install."""
    if install.dcc == "maya":
        return (maya_app_dir(host) / "modules" / "tik_bridge.mod").is_file()
    if install.dcc == "nuke":
        init = nuke_dir(host) / "init.py"
        return init.is_file() and "# Tik Manager 5 [Start]" in init.read_text(errors="replace")
    if install.dcc == "photoshop":
        return (photoshop_dir(host) / "plugin" / "tik.json").is_file()
    if install.dcc == "gaffer":
        return (gaffer_startup_dir(host) / "gui" / "tik_manager5.py").is_file()
    if install.dcc == "cinema4d":
        return any(
            (f / "tik_manager5" / "tik_manager5.pyp").is_file() for f in cinema4d_plugin_dirs(host)
        )
    if install.dcc == "zbrush":
        folders = [zbrush_dir(host)] + [p for _y, p in zbrush_asset_dirs(host)]
        return install.supported is not False and any(
            (f / "tik_manager5.py").is_file() for f in folders
        )
    if install.dcc == "affinity":
        return (affinity_dir(host) / "tik.json").is_file()
    if install.dcc == "trigger3":
        return (trigger3_dir(host) / "plugins" / "tik_manager" / "tik_manager.py").is_file()
    if install.dcc == "katana":
        return (katana_dir(host) / "Shelves" / "tik_manager5").is_dir()
    if install.dcc == "mari":
        return _has_menu_file(mari_scripts_dir(host))
    if install.dcc == "substance":
        return _has_menu_file(substance_dir(host) / "startup")
    if install.dcc == "krita":
        return _has_menu_file(krita_dir(host) / "pykrita", "/__init__.py")
    if not install.pref_version:
        return False
    if install.dcc == "3dsmax":
        return any(
            (f / "startup" / "tik_manager5.ms").is_file()
            for f in max_scripts_dirs(host, install.pref_version)
        )
    if install.dcc == "houdini":
        return (
            houdini_pref_dir(host, install.pref_version) / "packages" / "tik_bridge.json"
        ).is_file()
    scripts = blender_scripts_dir(host, install.pref_version)
    return _has_menu_file(scripts / "addons")
