"""Blender setup, ported from TM4's ``dcc/blender/setup``.

TM4 copied ``tik_4_init.py`` (an add-on with ``bl_info``) into each Blender
user's ``scripts/startup`` folder with the Tik path written into it. Its
operators opened TM4's Qt main window: ``register()`` created a
``QApplication`` inside Blender and the window was shown unparented, because
Blender has no Qt main window. That needed PySide in Blender's Python (TM4
shipped it for Windows under ``external/site-packages``; on Linux and macOS
artists pip-installed PySide2 themselves).

TM5 keeps the add-on and drops the Qt requirement: ``tik_manager5_addon.py``
draws the panel natively in the 3D View sidebar (a "Tik" tab: context label,
notes, the five actions) and adds a "Tik Manager" menu to the top bar. Its
"Qt Panel" item still opens the Qt ``TikPanel`` the TM4 way, as a standalone
top-level window pumped by a Blender timer, when PySide is importable.

``install_addon()`` writes the add-on into Blender's user add-ons folder with
the bridge and engine paths filled in; enable "Tik Manager 5" in Preferences >
Add-ons afterwards. From Blender's Python console::

    import sys; sys.path.append("/path/to/tik-manager5/bridge")
    from tik_bridge import blender_setup; blender_setup.install_addon()

Python 3.9 syntax. Nothing here imports ``bpy`` at module level.
"""

from __future__ import annotations

import os
from typing import Optional

from tik_bridge.maya_setup import bridge_dir, engine_src_dir

__all__ = ["ADDON_FILE", "ADDON_SOURCE", "addon_text", "install_addon", "user_addons_dir"]

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON_SOURCE = os.path.join(HERE, "tik_manager5_addon.py")
#: The file name the add-on is installed as.
ADDON_FILE = "tik_manager5.py"
#: The line ``addon_text`` replaces with the real paths.
PATHS_LINE = "TIK_PATHS = []  # filled in by tik_bridge.blender_setup.install_addon"


def addon_text(bridge_path: str, engine_path: Optional[str] = None) -> str:
    """The add-on source with ``TIK_PATHS`` set to the bridge (and engine) folders."""
    with open(ADDON_SOURCE) as handle:
        source = handle.read()
    if PATHS_LINE not in source:
        raise RuntimeError("%s has no TIK_PATHS placeholder line" % ADDON_SOURCE)
    paths = [bridge_path] + ([engine_path] if engine_path else [])
    listed = ", ".join(repr(str(p).replace("\\", "/")) for p in paths)
    return source.replace(PATHS_LINE, "TIK_PATHS = [%s]" % listed, 1)


def user_addons_dir() -> str:
    """Blender's user add-ons folder, asked from Blender (it must be running)."""
    import bpy

    return bpy.utils.user_resource("SCRIPTS", path="addons", create=True)


def install_addon(addons_dir: Optional[str] = None) -> str:
    """Write ``tik_manager5.py`` into ``addons_dir``; return its path."""
    addons_dir = addons_dir or user_addons_dir()
    if not os.path.isdir(addons_dir):
        os.makedirs(addons_dir)
    path = os.path.join(addons_dir, ADDON_FILE)
    with open(path, "w") as handle:
        handle.write(addon_text(bridge_dir(), engine_src_dir()))
    return path
