"""Trigger3 setup: Tik Manager as Trigger's version control provider, and the Tik Publish
action (TM4's ``dcc/trigger3/plugins``, TM5-168).

TM4 had the artist put ``tikworks`` on ``PYTHONPATH`` and TM4's plugin folder on
``TRIGGER_PLUGIN_PATH`` by hand. :func:`install` (run by ``tik dcc install trigger3``)
writes the two Trigger plugins into Tik Manager's Trigger folder
(``%LOCALAPPDATA%\\Tik\\trigger3\\plugins``), with the bridge (and engine) paths filled
in:

- ``tik_manager/tik_manager.py``: the ``tik_manager`` version control provider
  (``tik_bridge.trigger3_setup.provider``): the File > Tik Manager menu, the Tik Manager
  button on every file field (a version picker) and New Version;
- ``tik_publish/tik_publish.py``: the ``tik_publish`` action
  (``tik_bridge.trigger3_setup.publish``).

Trigger loads plugins from the folders ``TRIGGER_PLUGIN_PATH`` names (or
``tik.trigger.add_plugin_path``); :func:`plugin_folder` is the folder to add.

Python 3.9 syntax. Nothing here imports ``tik.trigger``.
"""

from __future__ import annotations

import os
import shutil
from typing import List, Optional

from tik_bridge.maya_setup import _engine_arg, bridge_dir

__all__ = ["PLUGIN_PATH_ENV", "install", "plugin_folder", "plugin_text", "uninstall"]

#: The variable that names the folders Trigger loads plugins from.
PLUGIN_PATH_ENV = "TRIGGER_PLUGIN_PATH"
MARKER = "# Tik Manager 5 for Trigger: written by tik dcc install."
#: Plugin name -> the bridge module whose ``register()`` it runs.
PLUGINS = {
    "tik_manager": "tik_bridge.trigger3_setup.provider",
    "tik_publish": "tik_bridge.trigger3_setup.publish",
}


def plugin_folder(folder: str) -> str:
    """The folder to put on ``TRIGGER_PLUGIN_PATH``."""
    return os.path.join(folder, "plugins")


def plugin_text(module: str, bridge_path: str, engine_path: Optional[str] = None) -> str:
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
            "",
            "from %s import register" % module,
            "",
            "register()",
            "",
        ]
    )


def install(
    folder: str, bridge_path: Optional[str] = None, engine_path: Optional[str] = None
) -> List[str]:
    """Write both plugins under ``folder/plugins``; return the paths written."""
    written = []
    for name, module in PLUGINS.items():
        target = os.path.join(plugin_folder(folder), name)
        os.makedirs(target, exist_ok=True)
        path = os.path.join(target, name + ".py")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(plugin_text(module, bridge_path or bridge_dir(), _engine_arg(engine_path)))
        written.append(path)
    return written


def uninstall(folder: str) -> List[str]:
    """Remove the plugins :func:`install` wrote (never one of that name it did not write)."""
    removed = []
    for name in PLUGINS:
        target = os.path.join(plugin_folder(folder), name)
        path = os.path.join(target, name + ".py")
        try:
            with open(path, encoding="utf-8") as handle:
                mine = handle.readline().strip() == MARKER
        except OSError:
            continue
        if mine:
            shutil.rmtree(target)
            removed.append(target)
    return removed
