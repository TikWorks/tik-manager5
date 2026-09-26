"""The Tik Manager menu and shelf in Maya, from TM4's ``tik_manager_setup.py``.

TM4 loaded a MEL shelf file with icons; this builds the shelf with
``cmds.shelfButton`` so it needs no extra files, and uses text labels over
Maya's stock Python icon. Both installers are idempotent.

Python 3.9 syntax.
"""

from __future__ import annotations

__all__ = ["MENU_NAME", "SHELF_NAME", "ITEMS", "install", "install_menu", "install_shelf"]

MENU_NAME = "TikManager5"
MENU_LABEL = "Tik Manager"
SHELF_NAME = "TikManager5"

_LAUNCH = "from tik_bridge.maya_setup import launch\n"

#: (label, short shelf label, python command)
ITEMS = (
    ("Panel", "Tik", _LAUNCH + "launch.show_panel()"),
    ("Save", "Save", _LAUNCH + "launch.run_action('save')"),
    ("Increment Version", "IncV", _LAUNCH + "launch.run_action('increment_version')"),
    ("Publish Scene", "Pub", _LAUNCH + "launch.run_action('publish')"),
    ("Hub", "Hub", _LAUNCH + "launch.run_action('open_hub')"),
)


def install() -> None:
    install_menu()
    install_shelf()


def install_menu(reset: bool = False) -> str:
    from maya import cmds, mel

    main_window = mel.eval("$tmpVar=$gMainWindow")
    if cmds.menu(MENU_NAME, exists=True):
        if not reset:
            return MENU_NAME
        cmds.deleteUI(MENU_NAME, menu=True)
    menu = cmds.menu(MENU_NAME, label=MENU_LABEL, parent=main_window, tearOff=True)
    for label, _short, command in ITEMS:
        cmds.menuItem(label=label, command=command, sourceType="python", parent=menu)
    cmds.menuItem(divider=True, parent=menu)
    cmds.menuItem(
        label="Re-create Shelf",
        command="from tik_bridge.maya_setup import menu\nmenu.install_shelf(reset=True)",
        sourceType="python",
        parent=menu,
    )
    return menu


def install_shelf(reset: bool = False) -> str:
    from maya import cmds, mel

    top = mel.eval("$tmpVar=$gShelfTopLevel")
    if cmds.shelfLayout(SHELF_NAME, exists=True):
        if not reset:
            return SHELF_NAME
        cmds.deleteUI(SHELF_NAME, layout=True)
    shelf = cmds.shelfLayout(SHELF_NAME, parent=top)
    for label, short, command in ITEMS:
        cmds.shelfButton(
            parent=shelf,
            label=label,
            annotation="Tik Manager: " + label,
            image="pythonFamily.png",
            imageOverlayLabel=short,
            command=command,
            sourceType="python",
        )
    return shelf
