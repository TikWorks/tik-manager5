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
:func:`install_maya_module` adds it for every Maya: a ``tik_trigger3.mod`` in Maya's user
modules folder that appends the folder to ``TRIGGER_PLUGIN_PATH``, so nobody edits
``Maya.env`` (one per Maya version, and its own settings, such as a renderer's, stay as
they are).

Python 3.9 syntax. Nothing here imports ``tik.trigger``.
"""

from __future__ import annotations

import os
import shutil
from typing import List, Optional

from tik_bridge.maya_setup import _engine_arg, bridge_dir

__all__ = [
    "install",
    "install_maya_module",
    "maya_module_text",
    "plugin_folder",
    "plugin_text",
    "uninstall",
    "uninstall_maya_module",
]

MARKER = "# Tik Manager 5 for Trigger: written by tik dcc install."
#: Plugin name -> the bridge module whose ``register()`` it runs.
PLUGINS = {
    "tik_manager": "tik_bridge.trigger3_setup.provider",
    "tik_publish": "tik_bridge.trigger3_setup.publish",
}
#: Shape Author's plugin (its working files and packs in Tik Manager), in its own
#: folder: Shape Author imports every ``<name>/<name>.py`` under
#: ``TIK_SHAPE_AUTHOR_PLUGIN_PATH``.
SHAPE_AUTHOR_PLUGINS = {"tik_manager": "tik_bridge.trigger3_setup.shape_author"}
#: The Maya module that puts the plugins on ``TRIGGER_PLUGIN_PATH``.
MAYA_MODULE = "tik_trigger3"
MAYA_MODULE_VERSION = "5.0.0"


def plugin_folder(folder: str) -> str:
    """The folder to put on ``TRIGGER_PLUGIN_PATH``."""
    return os.path.join(folder, "plugins")


def shape_author_folder(folder: str) -> str:
    """The folder to put on ``TIK_SHAPE_AUTHOR_PLUGIN_PATH``."""
    return os.path.join(folder, "shape_author_plugins")


def _written_plugins(folder: str):
    """``(plugin folder, name, module)`` of every plugin :func:`install` writes."""
    for name, module in PLUGINS.items():
        yield plugin_folder(folder), name, module
    for name, module in SHAPE_AUTHOR_PLUGINS.items():
        yield shape_author_folder(folder), name, module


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
    """Write Trigger's plugins under ``folder/plugins`` and Shape Author's under
    ``folder/shape_author_plugins``; return the paths written."""
    written = []
    for root, name, module in _written_plugins(folder):
        target = os.path.join(root, name)
        os.makedirs(target, exist_ok=True)
        path = os.path.join(target, name + ".py")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(plugin_text(module, bridge_path or bridge_dir(), _engine_arg(engine_path)))
        written.append(path)
    return written


def uninstall(folder: str) -> List[str]:
    """Remove the plugins :func:`install` wrote (never one of that name it did not write)."""
    removed = []
    for root, name, _module in _written_plugins(folder):
        target = os.path.join(root, name)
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


def maya_module_text(folder: str) -> str:
    """A Maya ``.mod`` rooted at ``folder`` that appends its plugins to
    ``TRIGGER_PLUGIN_PATH`` (absolute paths take ``+=``)."""
    lines = [
        "+ %s %s %s" % (MAYA_MODULE, MAYA_MODULE_VERSION, folder),
        "TRIGGER_PLUGIN_PATH+=%s" % plugin_folder(folder),
        "TIK_SHAPE_AUTHOR_PLUGIN_PATH+=%s" % shape_author_folder(folder),
    ]
    return "\n".join(line.replace("\\", "/") for line in lines) + "\n"


def install_maya_module(modules_dir: str, folder: str) -> str:
    """Write ``tik_trigger3.mod`` into ``modules_dir`` (Maya's user modules folder) for
    the plugins under ``folder``; return its path. Maya reads it on its next start."""
    os.makedirs(modules_dir, exist_ok=True)
    path = os.path.join(modules_dir, MAYA_MODULE + ".mod")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(maya_module_text(folder))
    return path


def uninstall_maya_module(modules_dir: str) -> List[str]:
    """Remove the ``tik_trigger3.mod`` :func:`install_maya_module` wrote (never another)."""
    path = os.path.join(modules_dir, MAYA_MODULE + ".mod")
    try:
        with open(path, encoding="utf-8") as handle:
            mine = handle.readline().startswith("+ %s " % MAYA_MODULE)
    except OSError:
        return []
    if not mine:
        return []
    os.remove(path)
    return [path]
