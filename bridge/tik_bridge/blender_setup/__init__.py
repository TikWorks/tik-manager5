"""Blender setup, ported from TM4's ``dcc/blender/setup``.

TM4 copied ``tik_4_init.py`` (an add-on with ``bl_info``) into each Blender
user's ``scripts/startup`` folder with the Tik path written into it. Its
operators opened TM4's Qt main window: ``register()`` created a
``QApplication`` inside Blender and the window was shown unparented, because
Blender has no Qt main window. That needed PySide in Blender's Python (TM4
shipped it for Windows under ``external/site-packages``; on Linux and macOS
artists pip-installed PySide2 themselves).

TM5 keeps the add-on and drops the Qt requirement: the hub is its own program,
attached to Blender (``launch.py``), so Blender's Python needs no PySide.
``tik_manager5_addon.py`` adds a "Tik Manager" menu to the top bar and a panel to
the 3D View sidebar (a "Tik" tab: where the open file sits, and TM4's three tools).

``install_addon()`` writes the add-on into Blender's user add-ons folder with
the bridge and engine paths filled in; enable "Tik Manager 5" in Preferences >
Add-ons afterwards. ``install_enabler()`` (used by ``tik dcc install``, which
runs without Blender) also writes a tiny ``scripts/startup`` module that enables
the add-on on every start, so nothing has to be ticked. From Blender's Python
console::

    import sys; sys.path.append("/path/to/tik-manager5/bridge")
    from tik_bridge import blender_setup; blender_setup.install_addon()

Python 3.9 syntax. Nothing here imports ``bpy`` at module level.
"""

from __future__ import annotations

import os
from typing import List, Optional

from tik_bridge.maya_setup import _engine_arg, bridge_dir, remove_written

__all__ = [
    "ADDON_FILE",
    "ADDON_SOURCE",
    "ENABLER_FILE",
    "addon_text",
    "enabler_text",
    "install_addon",
    "install_enabler",
    "uninstall",
    "user_addons_dir",
]

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON_SOURCE = os.path.join(HERE, "tik_manager5_addon.py")
#: The file name the add-on is installed as. Not ``tik_manager5``: Blender imports the add-on
#: by this name, and that name is the engine's package.
ADDON_FILE = "tik_manager5_menu.py"
#: What installs before 5.0.0a3 wrote; :func:`install_addon` removes it.
OLD_ADDON_FILE = "tik_manager5.py"
#: How the add-on's first line starts, old file name or new.
MARKER = '"""Tik Manager 5 for Blender'
#: The ``scripts/startup`` module that enables the add-on on every start.
ENABLER_FILE = "tik_manager5_enable.py"
ADDON_MODULE = ADDON_FILE[: -len(".py")]
OLD_ADDON_MODULE = OLD_ADDON_FILE[: -len(".py")]
#: The line ``addon_text`` replaces with the real paths.
PATHS_LINE = "TIK_PATHS = []  # filled in by tik_bridge.blender_setup.install_addon"


def addon_text(bridge_path: str, engine_path: Optional[str] = None) -> str:
    """The add-on source with ``TIK_PATHS`` set to the bridge (and engine) folders."""
    with open(ADDON_SOURCE, encoding="utf-8") as handle:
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


def install_addon(
    addons_dir: Optional[str] = None,
    bridge_path: Optional[str] = None,
    engine_path: Optional[str] = None,
) -> str:
    """Write ``tik_manager5_menu.py`` into ``addons_dir``; return its path.

    ``bridge_path`` defaults to this bridge, ``engine_path`` to the engine beside it
    (``""`` for none).
    """
    addons_dir = addons_dir or user_addons_dir()
    if not os.path.isdir(addons_dir):
        os.makedirs(addons_dir)
    path = os.path.join(addons_dir, ADDON_FILE)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(addon_text(bridge_path or bridge_dir(), _engine_arg(engine_path)))
    remove_written(os.path.join(addons_dir, OLD_ADDON_FILE), MARKER)
    return path


def enabler_text() -> str:
    """A startup module that enables the add-on (Blender calls its ``register`` on start)."""
    return "\n".join(
        [
            '"""Written by tik dcc install: enables the Tik Manager 5 add-on on every start."""',
            "",
            "",
            "def _enable():",
            "    import addon_utils",
            "    import bpy",
            "",
            "    try:",
            "        # the name it had before 5.0.0a3, still ticked in the preferences",
            "        addons = bpy.context.preferences.addons",
            "        if %r in addons:" % OLD_ADDON_MODULE,
            "            addons.remove(addons[%r])" % OLD_ADDON_MODULE,
            "        addon_utils.enable(%r, default_set=True)" % ADDON_MODULE,
            "    except Exception as error:  # never break Blender's start-up",
            "        print('Tik Manager 5 add-on could not be enabled: %s' % error)",
            "    return None",
            "",
            "",
            "def register():",
            "    import bpy",
            "",
            "    # persistent: Blender started on a file drops other timers when it loads it",
            "    bpy.app.timers.register(_enable, first_interval=0.1, persistent=True)",
            "",
            "",
            "def unregister():",
            "    pass",
            "",
        ]
    )


def install_enabler(startup_dir: str) -> str:
    """Write ``tik_manager5_enable.py`` into ``startup_dir``; return its path."""
    if not os.path.isdir(startup_dir):
        os.makedirs(startup_dir)
    path = os.path.join(startup_dir, ENABLER_FILE)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(enabler_text())
    return path


def uninstall(addons_dir: str, startup_dir: Optional[str] = None) -> List[str]:
    """Remove the add-on (and the enabler); return the files removed."""
    removed = []
    old = os.path.join(addons_dir, OLD_ADDON_FILE)
    if remove_written(old, MARKER):
        removed.append(old)
    candidates = [os.path.join(addons_dir, ADDON_FILE)]
    if startup_dir:
        candidates.append(os.path.join(startup_dir, ENABLER_FILE))
    for path in candidates:
        if os.path.isfile(path):
            os.remove(path)
            removed.append(path)
    return removed
