"""Cinema 4D setup (new in TM5, TM5-98).

:func:`install` (run by ``tik dcc install cinema4d``) writes the ``tik_manager5`` plugin
into the ``plugins`` folder of a Cinema 4D version's preferences
(``%APPDATA%\\Maxon\\Maxon Cinema 4D 2025_<id>\\plugins``), with the bridge (and engine)
paths filled in. Cinema 4D loads it on start: the Tik Manager menu appears in the main
menu bar (``tik_bridge.cinema4d_setup.plugin``). Nothing goes into Cinema 4D's install
folder, so it needs no admin rights and survives updates.

Python 3.9 syntax. Nothing here imports ``c4d``.
"""

from __future__ import annotations

import os
import shutil
from typing import List, Optional

from tik_bridge.maya_setup import _engine_arg, bridge_dir

__all__ = ["FOLDER_NAME", "PLUGIN_FILE", "install", "is_tik_plugin", "plugin_text", "uninstall"]

FOLDER_NAME = "tik_manager5"
PLUGIN_FILE = "tik_manager5.pyp"
MARKER = "# Tik Manager 5 for Cinema 4D: written by tik dcc install."


def plugin_text(bridge_path: str, engine_path: Optional[str] = None) -> str:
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
            "    from tik_bridge.cinema4d_setup import plugin as _tik_plugin",
            "except Exception as _tik_error:  # never break Cinema 4D's start",
            "    _tik_plugin = None",
            "    print('Tik Manager 5 could not start: %s' % _tik_error)",
            "",
            "",
            "def PluginMessage(id, data):  # noqa: N802 - Cinema 4D's name",
            "    if _tik_plugin is None:",
            "        return False",
            "    return _tik_plugin.plugin_message(id, data)",
            "",
            "",
            "if __name__ == '__main__' and _tik_plugin is not None:",
            "    _tik_plugin.register()",
            "",
        ]
    )


def is_tik_plugin(path: str) -> bool:
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.readline().strip() == MARKER
    except OSError:
        return False


def install(
    plugins_dir: str, bridge_path: Optional[str] = None, engine_path: Optional[str] = None
) -> List[str]:
    """Write ``tik_manager5/tik_manager5.pyp`` into ``plugins_dir``; return the paths."""
    folder = os.path.join(plugins_dir, FOLDER_NAME)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, PLUGIN_FILE)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(plugin_text(bridge_path or bridge_dir(), _engine_arg(engine_path)))
    return [path]


def uninstall(plugins_dir: str) -> List[str]:
    """Remove what :func:`install` wrote (never a plugin of that name it did not write)."""
    folder = os.path.join(plugins_dir, FOLDER_NAME)
    path = os.path.join(folder, PLUGIN_FILE)
    if not is_tik_plugin(path):
        return []
    shutil.rmtree(folder)
    return [folder]
