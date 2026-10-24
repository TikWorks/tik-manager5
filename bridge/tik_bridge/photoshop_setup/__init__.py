"""Photoshop setup: the Tik Manager 5 panel (UXP) and the host it starts.

TM4 shipped a CEP panel that the artist copied into Adobe's extensions folder, edited by
hand (two absolute paths, in two files) and unlocked with a ``PlayerDebugMode`` registry
file; its buttons ran frozen executables that drove Photoshop through COM, on Windows
only. :func:`install` (run by ``tik dcc install photoshop``) writes, into Tik Manager's
own Photoshop folder:

- ``plugin/``: the UXP panel (``uxp/`` beside this file) plus ``tik.json``, which tells
  it where the host's link file is and how to start the host;
- ``tik_manager5.ccx``: the same panel packed for Adobe's installer;
- the launcher the panel opens to start the host: ``tik_photoshop.vbs`` on Windows (no
  console window), ``Tik Manager Photoshop.app`` on macOS.

:func:`register` then installs the ``.ccx`` with Adobe's Unified Plugin Installer Agent
when Creative Cloud has it; otherwise the artist double-clicks the ``.ccx``.

Python 3.9 syntax.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import zipfile
from typing import Callable, List, Optional, Sequence, Tuple

from tik_bridge.maya_setup import _engine_arg, bridge_dir

__all__ = [
    "CCX_FILE",
    "PLUGIN_ID",
    "PLUGIN_NAME",
    "UXP_DIR",
    "default_folder",
    "find_upia",
    "install",
    "launcher_command",
    "register",
    "unregister",
]

HERE = os.path.dirname(os.path.abspath(__file__))
#: The panel's source files.
UXP_DIR = os.path.join(HERE, "uxp")
PLUGIN_ID = "com.tikworks.tikmanager5"
PLUGIN_NAME = "Tik Manager 5"
CCX_FILE = "tik_manager5.ccx"
WINDOWS_LAUNCHER = "tik_photoshop.vbs"
MAC_LAUNCHER = "Tik Manager Photoshop.app"

#: Where Creative Cloud keeps Adobe's plugin installer.
UPIA_PATHS = {
    "win32": [
        r"C:\Program Files\Common Files\Adobe\Adobe Desktop Common\RemoteComponents\UPI"
        r"\UnifiedPluginInstallerAgent\UnifiedPluginInstallerAgent.exe"
    ],
    "darwin": [
        "/Library/Application Support/Adobe/Adobe Desktop Common/RemoteComponents/UPI/"
        "UnifiedPluginInstallerAgent/UnifiedPluginInstallerAgent.app/Contents/MacOS/"
        "UnifiedPluginInstallerAgent"
    ],
}


def default_folder() -> str:
    """Tik Manager's Photoshop folder: ``%LOCALAPPDATA%\\Tik\\photoshop``,
    ``~/Library/Application Support/Tik/photoshop``, ``~/.local/share/tik/photoshop``."""
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/AppData/Local")
        return os.path.join(base, "Tik", "photoshop")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/Tik/photoshop")
    return os.path.expanduser("~/.local/share/tik/photoshop")


def _host_python(python: Optional[str], windows: bool) -> str:
    """The Python the host runs with: ``pythonw.exe`` beside a Windows ``python.exe``."""
    python = python or sys.executable
    if windows:
        quiet = os.path.join(os.path.dirname(python), "pythonw.exe")
        if os.path.basename(python).lower() == "python.exe" and os.path.isfile(quiet):
            return quiet
    return python


def _py_literal(path: str) -> str:
    """``path`` as a single quoted Python literal with ``/`` separators. It never holds a
    double quote, which the Windows launcher could not keep (``O'Brien`` stays valid)."""
    return "'%s'" % str(path).replace("\\", "/").replace("'", "\\'")


def launcher_command(python: str, paths: Sequence[str]) -> List[str]:
    """``python -c ...``: put the bridge (and engine) on ``sys.path``, run the host."""
    listed = ", ".join(_py_literal(p) for p in paths)
    code = (
        "import sys; sys.path[:0] = [%s]; "
        "from tik_bridge.photoshop_setup import host; sys.exit(host.main())" % listed
    )
    return [python, "-c", code]


def _vbs_text(command: Sequence[str]) -> str:
    """A VBScript that starts ``command`` with no window (WScript ``Run``, style 0)."""
    quoted = " ".join('""%s""' % part.replace('"', "'") for part in command)
    return "\r\n".join(
        [
            "' Tik Manager 5: starts the Photoshop host. Written by tik dcc install.",
            'CreateObject("WScript.Shell").Run "%s", 0, False' % quoted,
            "",
        ]
    )


def _write_vbs(path: str, command: Sequence[str]) -> None:
    """Write :func:`_vbs_text` to ``path`` as UTF-16 with a BOM. Windows Script Host reads
    a ``.vbs`` in the ANSI code page or as UTF-16, never as UTF-8, so a non-ASCII Python or
    bridge path (a user folder with an accent) would otherwise start nothing."""
    with open(path, "w", encoding="utf-16", newline="") as handle:
        handle.write(_vbs_text(command))


def _write_mac_app(folder: str, command: Sequence[str]) -> str:
    app = os.path.join(folder, MAC_LAUNCHER)
    macos = os.path.join(app, "Contents", "MacOS")
    os.makedirs(macos, exist_ok=True)
    with open(os.path.join(app, "Contents", "Info.plist"), "w", encoding="utf-8") as handle:
        handle.write(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0"><dict>\n'
            "<key>CFBundleExecutable</key><string>tik_photoshop</string>\n"
            "<key>CFBundleIdentifier</key><string>com.tikworks.tikmanager5.photoshop</string>\n"
            "<key>CFBundleName</key><string>Tik Manager Photoshop</string>\n"
            "<key>CFBundlePackageType</key><string>APPL</string>\n"
            "<key>LSUIElement</key><true/>\n"
            "</dict></plist>\n"
        )
    script = os.path.join(macos, "tik_photoshop")
    with open(script, "w", encoding="utf-8") as handle:
        handle.write("#!/bin/sh\nexec %s\n" % " ".join(_sh_quote(p) for p in command))
    os.chmod(script, 0o755)
    return app


def _sh_quote(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


def install(
    folder: Optional[str] = None,
    bridge_path: Optional[str] = None,
    engine_path: Optional[str] = None,
    link_file: Optional[str] = None,
    python: Optional[str] = None,
    platform: Optional[str] = None,
) -> List[str]:
    """Write the panel, its ``.ccx`` and the host launcher into ``folder`` (default:
    :func:`default_folder`); return the paths written."""
    from tik_bridge import photoshop_link

    folder = folder or default_folder()
    platform = platform or sys.platform
    windows = platform.startswith("win")
    os.makedirs(folder, exist_ok=True)
    paths = [bridge_path or bridge_dir()]
    engine = _engine_arg(engine_path)
    if engine:
        paths.append(engine)
    command = launcher_command(_host_python(python, windows), paths)
    if windows:
        launcher = os.path.join(folder, WINDOWS_LAUNCHER)
        _write_vbs(launcher, command)
    else:
        launcher = _write_mac_app(folder, command)
    link = link_file or photoshop_link.link_path()
    plugin = os.path.join(folder, "plugin")
    if os.path.isdir(plugin):
        shutil.rmtree(plugin)
    shutil.copytree(UXP_DIR, plugin)
    config = {
        "link": link,
        "launcher": launcher,
        "log": os.path.join(os.path.dirname(link), "host.log"),
    }
    with open(os.path.join(plugin, "tik.json"), "w", encoding="utf-8") as handle:
        json.dump(config, handle, indent=2)
    ccx = os.path.join(folder, CCX_FILE)
    with zipfile.ZipFile(ccx, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(os.listdir(plugin)):
            archive.write(os.path.join(plugin, name), name)
    return [plugin, ccx, launcher]


def find_upia(platform: Optional[str] = None) -> Optional[str]:
    """Adobe's Unified Plugin Installer Agent, or None when Creative Cloud has none here."""
    for path in UPIA_PATHS.get(platform or sys.platform, []):
        if os.path.isfile(path):
            return path
    return None


Runner = Callable[[List[str]], Tuple[int, str]]


def _run(args: List[str]) -> Tuple[int, str]:  # pragma: no cover - runs Adobe's tool
    kwargs = {}
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    done = subprocess.run(args, capture_output=True, text=True, timeout=300, **kwargs)
    return done.returncode, (done.stdout + done.stderr).strip()


def _upia(verb: str, target: str, upia: Optional[str], runner: Optional[Runner]):
    upia = upia or find_upia()
    if upia is None:
        return None
    flag = ("/" if sys.platform.startswith("win") else "--") + verb
    try:
        return (runner or _run)([upia, flag, target])
    except (OSError, subprocess.SubprocessError) as exc:
        # UPIA hangs while Creative Cloud updates or is signed out (TimeoutExpired); a
        # failure here must not stop the install of the DCCs after Photoshop
        return 1, str(exc) or exc.__class__.__name__


def register(ccx: str, upia: Optional[str] = None, runner: Optional[Runner] = None) -> str:
    """Install the panel into Photoshop with Adobe's installer; what to tell the artist."""
    done = _upia("install", ccx, upia, runner)
    if done is None:
        return "Double-click %s to add the panel to Photoshop (Creative Cloud installs it)." % ccx
    code, output = done
    if code != 0:
        return "Adobe's installer could not add the panel (%s); double-click %s instead." % (
            output.splitlines()[-1] if output else "exit code %d" % code,
            ccx,
        )
    return "Panel added: Plugins > %s in Photoshop." % PLUGIN_NAME


def unregister(upia: Optional[str] = None, runner: Optional[Runner] = None) -> str:
    done = _upia("remove", PLUGIN_NAME, upia, runner)
    if done is None:
        return "Remove the panel in Creative Cloud (Stock & Marketplace > Plugins)."
    return (
        "Panel removed from Photoshop." if done[0] == 0 else "Remove the panel in Creative Cloud."
    )
