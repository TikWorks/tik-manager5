"""The Tik Manager menu in Nuke, from TM4's ``menu.py`` block.

TM4 added a "TikManager4" menu to the Nodes toolbar with Main UI, New Version
and Publish. This adds the same three (Tik Manager opens the hub attached to this
Nuke) to a "Tik Manager" menu in the main menu bar and in the Nodes toolbar, and
registers the script callbacks (``startup.run``). Idempotent: ``addCommand``
replaces an item of the same name.

Python 3.9 syntax.
"""

from __future__ import annotations

__all__ = ["MENU_LABEL", "ITEMS", "install"]

MENU_LABEL = "Tik Manager"

_LAUNCH = "from tik_bridge.nuke_setup import launch\n"

#: (label, python command), in TM4's order.
ITEMS = (
    ("Tik Manager", _LAUNCH + "launch.show_hub()"),
    ("New Version", _LAUNCH + "launch.run_action('increment_version')"),
    ("Publish Scene", _LAUNCH + "launch.run_action('publish')"),
)


def install() -> list:
    """Add the menu to the main menu bar and the Nodes toolbar, register the script
    callbacks; return the menus."""
    import nuke

    from tik_bridge.nuke_setup import startup

    startup.run()
    menus = []
    for top in ("Nuke", "Nodes"):
        parent = nuke.menu(top)
        if parent is None:  # Nodes is missing in terminal sessions
            continue
        menu = parent.addMenu(MENU_LABEL)
        for label, command in ITEMS:
            menu.addCommand(label, command)
        menus.append(menu)
    return menus
