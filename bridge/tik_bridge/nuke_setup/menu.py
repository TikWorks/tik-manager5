"""The Tik Manager menu in Nuke, from TM4's ``menu.py`` block.

TM4 added a "TikManager4" menu to the Nodes toolbar with Main UI, New Version
and Publish. This adds the panel's five actions to a "Tik Manager" menu in the
main menu bar and in the Nodes toolbar. Idempotent: ``addCommand`` replaces an
item of the same name.

Python 3.9 syntax.
"""

from __future__ import annotations

__all__ = ["MENU_LABEL", "ITEMS", "install"]

MENU_LABEL = "Tik Manager"

_LAUNCH = "from tik_bridge.nuke_setup import launch\n"

#: (label, python command)
ITEMS = (
    ("Panel", _LAUNCH + "launch.show_panel()"),
    ("Save", _LAUNCH + "launch.run_action('save')"),
    ("Increment Version", _LAUNCH + "launch.run_action('increment_version')"),
    ("Publish Scene", _LAUNCH + "launch.run_action('publish')"),
    ("Hub", _LAUNCH + "launch.run_action('open_hub')"),
)


def install() -> list:
    """Add the menu to the main menu bar and the Nodes toolbar; return the menus."""
    import nuke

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
