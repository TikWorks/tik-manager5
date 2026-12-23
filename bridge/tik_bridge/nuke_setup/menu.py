"""The Tik Manager menu in Nuke, from TM4's ``menu.py`` block.

TM4 added a "TikManager4" menu to the Nodes toolbar with Main UI, New Version
and Publish. This adds the same three (Tik Manager opens the hub attached to this
Nuke) and Send to Review to a "Tik Manager" menu in the main menu bar and in the Nodes toolbar, and
registers the script callbacks (``startup.run``). Idempotent: ``addCommand``
replaces an item of the same name.

Python 3.9 syntax.
"""

from __future__ import annotations

from tik_bridge import actions as _actions

__all__ = ["MENU_LABEL", "ITEMS", "install"]

MENU_LABEL = "Tik Manager"

#: (label, python command, shortcut), in TM4's order: ``tik_bridge.actions``.
ITEMS = tuple(
    (a.label, _actions.command("tik_bridge.nuke_setup", a), _actions.nuke_shortcut(a.hotkey))
    for a in _actions.SHELF_ACTIONS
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
        for label, python, shortcut in ITEMS:
            # The hotkeys live on the main menu bar's items only, so they register once.
            if top == "Nuke" and shortcut:
                menu.addCommand(label, python, shortcut)
            else:
                menu.addCommand(label, python)
        menus.append(menu)
    return menus
