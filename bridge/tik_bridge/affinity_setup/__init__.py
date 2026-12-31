"""Affinity setup (new in TM5, TM5-98).

Affinity takes no plugins, so nothing is installed into it. :func:`install` (run by
``tik dcc install affinity``) writes, into Tik Manager's Affinity folder
(``%LOCALAPPDATA%\\Tik\\affinity``, ``~/Library/Application Support/Tik/affinity``):

- the "Tik Manager Affinity" launcher, which starts the Affinity host
  (``tik_bridge.affinity_setup.host``) and opens the hub attached to it:
  ``Tik Manager Affinity.vbs`` on Windows (no console window), ``Tik Manager
  Affinity.app`` on macOS, ``tik_affinity.sh`` elsewhere;
- ``tik.json``, which marks the folder as Tik Manager's and names the launcher.

The artists' working copies are kept in the same folder (``working/``).

Python 3.9 syntax.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from typing import List, Optional, Sequence

from tik_bridge.maya_setup import _engine_arg, bridge_dir

__all__ = ["CONFIG", "install", "launcher_command", "uninstall"]

CONFIG = "tik.json"
WINDOWS_LAUNCHER = "Tik Manager Affinity.vbs"
MAC_LAUNCHER = "Tik Manager Affinity.app"
SH_LAUNCHER = "tik_affinity.sh"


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


def _sh_quote(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


def _vbs_text(command: Sequence[str]) -> str:
    """A VBScript that starts ``command`` with no window (WScript ``Run``, style 0)."""
    quoted = " ".join('""%s""' % part.replace('"', "'") for part in command)
    return "\r\n".join(
        [
            "' Tik Manager 5: starts the Affinity host. Written by tik dcc install.",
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


def launcher_command(python: str, paths: Sequence[str]) -> List[str]:
    """``python -c ...``: put the bridge (and engine) on ``sys.path``, run the host."""
    listed = ", ".join(_py_literal(p) for p in paths)
    code = (
        "import sys; sys.path[:0] = [%s]; "
        "from tik_bridge.affinity_setup import host; sys.exit(host.main(sys.argv[1:]))" % listed
    )
    return [python, "-c", code]


def _write_script(path: str, command: Sequence[str]) -> str:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write('#!/bin/sh\nexec %s "$@"\n' % " ".join(_sh_quote(p) for p in command))
    os.chmod(path, 0o755)
    return path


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
            "<key>CFBundleExecutable</key><string>tik_affinity</string>\n"
            "<key>CFBundleIdentifier</key><string>com.tikworks.tikmanager5.affinity</string>\n"
            "<key>CFBundleName</key><string>Tik Manager Affinity</string>\n"
            "<key>CFBundlePackageType</key><string>APPL</string>\n"
            "</dict></plist>\n"
        )
    _write_script(os.path.join(macos, "tik_affinity"), command)
    return app


def install(
    folder: str,
    bridge_path: Optional[str] = None,
    engine_path: Optional[str] = None,
    python: Optional[str] = None,
    platform: Optional[str] = None,
) -> List[str]:
    """Write the launcher and ``tik.json`` into ``folder``; return the paths written."""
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
    elif platform == "darwin":
        launcher = _write_mac_app(folder, command)
    else:
        launcher = _write_script(os.path.join(folder, SH_LAUNCHER), command)
    config = os.path.join(folder, CONFIG)
    with open(config, "w", encoding="utf-8") as handle:
        json.dump({"launcher": launcher}, handle, indent=2)
    return [launcher, config]


def uninstall(folder: str) -> List[str]:
    """Remove what :func:`install` wrote; the working copies stay (they may hold work)."""
    removed = []
    if not os.path.isfile(os.path.join(folder, CONFIG)):
        return removed
    for name in (CONFIG, WINDOWS_LAUNCHER, MAC_LAUNCHER, SH_LAUNCHER):
        path = os.path.join(folder, name)
        if os.path.isdir(path):
            shutil.rmtree(path)
            removed.append(path)
        elif os.path.isfile(path):
            os.remove(path)
            removed.append(path)
    return removed
