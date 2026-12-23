"""The Tik Manager macros and menu in 3ds Max.

TM4 shipped ``setup_3dsmax.ms`` with hand-written macros and left adding them to a
toolbar to the artist. Here the macros are generated from :data:`ACTIONS` and the menu is
built through 3ds Max's own API: ``menuMan`` up to 3ds Max 2024, and the menu manager
that 2025 introduced (a ``#cuiRegisterMenus`` callback). The macros can still be put on
any toolbar, quad menu or hotkey from Customize User Interface, category "Tik Manager 5".

Python 3.9 syntax.
"""

from __future__ import annotations

from typing import List, Tuple

__all__ = ["ACTIONS", "CATEGORY", "MENU_TITLE", "install", "macro_text", "register_menus"]

CATEGORY = "Tik Manager 5"
MENU_TITLE = "Tik Manager"
#: ``(macro name, button text, tooltip, launch.menu_action argument)``.
ACTIONS: List[Tuple[str, str, str, str]] = [
    ("tik_manager5_hub", "Tik Manager", "Open the Tik Manager hub", "show_hub"),
    ("tik_manager5_new_version", "New Version", "Save the next work version", "new_version"),
    ("tik_manager5_publish", "Publish Scene", "Publish the open work version", "publish"),
    (
        "tik_manager5_send_to_review",
        "Send to Review",
        "Send the open work version for review",
        "send_to_review",
    ),
]
#: The 3ds Max 2025+ menu ids (fixed, so a restart finds the same menu).
MENU_ID = "4f1c2a6e-7d3b-4c58-9a1e-2b6f0d3c5a71"
ITEM_IDS = [
    "4f1c2a6e-7d3b-4c58-9a1e-2b6f0d3c5a72",
    "4f1c2a6e-7d3b-4c58-9a1e-2b6f0d3c5a73",
    "4f1c2a6e-7d3b-4c58-9a1e-2b6f0d3c5a74",
    "4f1c2a6e-7d3b-4c58-9a1e-2b6f0d3c5a75",
]
#: The action table macroscripts live in.
MACRO_TABLE = 647394
CALLBACK_ID = "tik_manager5_menus"


def macro_text(name: str, label: str, tooltip: str, action: str) -> str:
    return "\n".join(
        [
            'macroScript %s category:"%s" buttonText:"%s" tooltip:"%s"'
            % (
                name,
                CATEGORY,
                label,
                tooltip,
            ),
            "(",
            '    python.Execute "from tik_bridge.max_setup import launch; '
            "launch.menu_action('%s')\"" % action,
            ")",
        ]
    )


def install() -> None:
    """Define the macros and add the menu, for the running 3ds Max."""
    from pymxs import runtime as rt

    from tik_bridge.handlers.max import max_year

    for entry in ACTIONS:
        rt.execute(macro_text(*entry))
    if max_year() >= 2025:
        rt.callbacks.removeScripts(id=rt.Name(CALLBACK_ID))
        rt.callbacks.addScript(
            rt.Name("cuiRegisterMenus"),
            'python.Execute "from tik_bridge.max_setup import menu; menu.register_menus()"',
            id=rt.Name(CALLBACK_ID),
        )
    else:
        _legacy_menu(rt)


def register_menus() -> None:
    """The ``#cuiRegisterMenus`` callback (3ds Max 2025+): add the menu to the main bar."""
    from pymxs import runtime as rt

    manager = rt.callbacks.notificationParam()
    menu = manager.mainMenuBar.CreateSubMenu(MENU_ID, MENU_TITLE)
    for index, (name, _label, _tip, _action) in enumerate(ACTIONS):
        menu.CreateAction(ITEM_IDS[index], MACRO_TABLE, "%s`%s" % (name, CATEGORY))


def _legacy_menu(rt) -> None:
    """3ds Max 2024 and older: ``menuMan``. A menu left by an earlier start is replaced."""
    manager = rt.menuMan
    main = manager.getMainMenuBar()
    for index in range(int(main.numItems()), 0, -1):
        if str(main.getItem(index).getTitle()) == MENU_TITLE:
            main.removeItemByPosition(index)
    old = manager.findMenu(MENU_TITLE)
    if old is not None:
        manager.unRegisterMenu(old)
    menu = manager.createMenu(MENU_TITLE)
    for name, _label, _tip, _action in ACTIONS:
        menu.addItem(manager.createActionItem(name, CATEGORY), -1)
    main.addItem(manager.createSubMenuItem(MENU_TITLE, menu), -1)
    manager.updateMenuBar()
