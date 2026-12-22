"""The validators, extractors and ingestors Tik Manager ships for each DCC.

Laid out like any plugin folder (``tik_manager5.plugins.folders``)::

    plugins/
        maya/
            _maya.py          helpers the Maya plugins share (skipped by the loader)
            validation/       TM5 validators (plugin API v1, not TM4 classes)
            extract/
            ingest/

They load first (scope ``builtin``), so the studio, project and user folders override
any of them by name. A DCC's folder loads only inside that DCC: its plugins import the
DCC's Python module when they run.

Python 3.9 syntax: this runs inside DCCs.
"""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import List

from tik_bridge import tm4_helpers

__all__ = ["BUILTIN_FOLDER", "DCC_MODULES", "builtin_folders"]

#: This folder.
BUILTIN_FOLDER = Path(__file__).resolve().parent

#: The module a DCC's built-in plugins need: they load only when it imports.
DCC_MODULES = {
    "maya": "maya.cmds",
    "houdini": "hou",
    "nuke": "nuke",
    "blender": "bpy",
    "3dsmax": "pymxs",
    "krita": "krita",
    "substance": "substance_painter",
    "mari": "mari",
    "katana": "Katana",
    "gaffer": "Gaffer",
    "cinema4d": "c4d",
    "zbrush": "zbrush.commands",
    # Photoshop runs no Python: its plugins run in Tik Manager's Photoshop host.
    "photoshop": "tik_bridge.photoshop_link",
    # Affinity runs no Python and takes no plugins: its plugins run in Tik Manager's own.
    "affinity": "tik_bridge.handlers.affinity",
    "trigger3": "tik.trigger",
    # Shape Author is a Tik tool, installed with Trigger (``tik dcc install trigger3``).
    "shape_author": "tik.trigger",
}


def shipped_for(folder: str, name: str) -> List[str]:
    """The DCCs whose built-in plugins hold ``<dcc>/<folder>/<name>.py`` (``folder``
    ``extract``, ``validate`` or ``ingest``), by name: where a plugin a category lists
    belongs (Trigger's ``rig`` extractor, say, is none of Maya's)."""
    file_name = f"{name}.py"
    return sorted(
        dcc for dcc in DCC_MODULES if (BUILTIN_FOLDER / dcc / folder / file_name).is_file()
    )


def builtin_folders(dcc: str) -> List:
    """``[PluginFolder("builtin", ...)]`` when ``dcc`` ships plugins and runs here, else [].

    Every plugin load inside a DCC starts here, so this is also where the studio's Tik
    Manager 4 plugins are given TM4's helpers for this DCC (``tik_bridge.tm4_helpers``)."""
    from tik_manager5.plugins.folders import PluginFolder

    module = DCC_MODULES.get(str(dcc or "").lower())
    if module is None or not (BUILTIN_FOLDER / dcc.lower()).is_dir():
        return []
    try:
        importlib.import_module(module)
    except ImportError:
        return []
    tm4_helpers.provide(dcc)
    return [PluginFolder("builtin", BUILTIN_FOLDER)]
