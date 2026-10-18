"""ZBrush setup (new in TM5, TM5-98).

:func:`install` (run by ``tik dcc install zbrush``) writes ``tik_manager5.py`` into a
folder, with the bridge (and engine) paths filled in: each ZBrush asset folder and Tik
Manager's ZBrush folder (``%LOCALAPPDATA%\\Tik\\zbrush``, ``~/Library/Application
Support/Tik/zbrush``). ZBrush 2026 and newer run the Python files of the folders
``ZBRUSH_PLUGIN_PATH`` names when they start; their asset folder is on it by default, and
the hub adds Tik Manager's folder whenever it starts ZBrush. The script adds the Tik Manager
subpalette to the ZPlugin menu (``tik_bridge.zbrush_setup.menu``).

Python 3.9 syntax. Nothing here imports ``zbrush``.
"""

from __future__ import annotations

import os
from typing import List, Optional

from tik_bridge.maya_setup import _engine_arg, bridge_dir

__all__ = [
    "PLUGIN_PATH_ENV",
    "SCRIPT_NAME",
    "install",
    "is_tik_script",
    "startup_text",
    "uninstall",
]

SCRIPT_NAME = "tik_manager5.py"
#: The variable that names the folders ZBrush runs Python plugins from.
PLUGIN_PATH_ENV = "ZBRUSH_PLUGIN_PATH"
MARKER = "# Tik Manager 5 for ZBrush: written by tik dcc install."


def startup_text(bridge_path: str, engine_path: Optional[str] = None) -> str:
    paths = [bridge_path] + ([engine_path] if engine_path else [])
    listed = ", ".join(repr(str(p).replace("\\", "/")) for p in paths)
    return "\n".join(
        [
            MARKER,
            "import sys",
            "",
            "for _tik_path in (%s,):" % listed,
            "    if _tik_path not in sys.path:",
            "        sys.path.append(_tik_path)",
            "try:",
            "    from tik_bridge.zbrush_setup import menu as _tik_menu",
            "",
            "    _tik_menu.install()",
            "except Exception as _tik_error:  # never break ZBrush's start",
            "    print('Tik Manager 5 could not start: %s' % _tik_error)",
            "",
        ]
    )


def is_tik_script(path: str) -> bool:
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.readline().strip() == MARKER
    except OSError:
        return False


def install(
    folder: str, bridge_path: Optional[str] = None, engine_path: Optional[str] = None
) -> List[str]:
    """Write ``tik_manager5.py`` into ``folder``; return the paths written."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, SCRIPT_NAME)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(startup_text(bridge_path or bridge_dir(), _engine_arg(engine_path)))
    return [path]


def uninstall(folder: str) -> List[str]:
    """Remove what :func:`install` wrote (never a file of the same name it did not write)."""
    path = os.path.join(folder, SCRIPT_NAME)
    if os.path.isfile(path) and is_tik_script(path):
        os.remove(path)
        return [path]
    return []
