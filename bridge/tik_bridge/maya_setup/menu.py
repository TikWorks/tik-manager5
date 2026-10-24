"""The Tik Manager menu and shelf in Maya, in the shape of TM4's ``tik_manager_setup.py``.

Three shelf buttons, as TM4 had: Tik Manager (the hub, attached to this Maya), New Version
and Publish Scene. The menu has the same three, then Re-create Shelf. TM4 loaded a MEL
shelf file; this builds the shelf with ``cmds.shelfButton`` and the icons in ``icons/``.
Both installers are idempotent, and a shelf or menu left by an earlier build (different
buttons) is rebuilt.

Python 3.9 syntax.
"""

from __future__ import annotations

import os

from tik_bridge import actions as _actions

__all__ = [
    "MENU_NAME",
    "SHELF_NAME",
    "ITEMS",
    "icon_path",
    "install",
    "install_hotkeys",
    "install_menu",
    "install_shelf",
]

MENU_NAME = "TikManager5"
MENU_LABEL = "Tik Manager"
SHELF_NAME = "TikManager5"

#: (label, icon file in icons/, python command), in TM4's order: ``tik_bridge.actions``.
ITEMS = tuple(
    (a.label, a.icon, _actions.command("tik_bridge.maya_setup", a)) for a in _actions.SHELF_ACTIONS
)
#: The runTimeCommand each action gets, to bind in the Hotkey Editor (TM5-155).
RUNTIME_PREFIX = "TikManager5_"

_RECREATE = "from tik_bridge.maya_setup import menu\nmenu.install_shelf(reset=True)"


def icon_path(name: str) -> str:
    """An icon from ``icons/``, with forward slashes for Maya."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(here, "icons", name).replace("\\", "/")


def install() -> None:
    install_menu()
    install_shelf()
    install_hotkeys()


def install_hotkeys() -> list:
    """A runTimeCommand per action (``TikManager5_hub``...), so every artist can bind
    them in the Hotkey Editor; and its default hotkey (Ctrl+Alt+Shift+T, V, P) where the
    current hotkey set can be edited and the key is free. Maya's own default set is
    locked, so there the commands are only offered. Returns the hotkeys assigned."""
    from maya import cmds

    if cmds.about(batch=True):
        return []
    assigned = []
    current = cmds.hotkeySet(query=True, current=True)
    editable = current != "Maya_Default"  # Maya's own set is locked
    for index, action in enumerate(_actions.SHELF_ACTIONS):
        label, _icon, python = ITEMS[index]
        name = RUNTIME_PREFIX + action.key
        if cmds.runTimeCommand(name, query=True, exists=True):
            cmds.runTimeCommand(name, edit=True, delete=True)
        cmds.runTimeCommand(
            name,
            annotation=action.tooltip,
            category="Custom Scripts.Tik Manager",
            command=python,
            commandLanguage="python",
            label=label,
        )
        named = name + "NameCommand"
        cmds.nameCommand(named, annotation=label, sourceType="mel", command=name)
        keys = _actions.maya_hotkey(action.hotkey)
        if not editable or keys is None:
            continue
        # hotkeyCheck has no Shift flag (an upper-case key means Shift) and answers
        # with the bound nameCommand's annotation, which for ours is the label.
        key = keys["keyShortcut"]
        taken = cmds.hotkeyCheck(
            keyString=key.upper() if keys["shiftModifier"] else key,
            ctl=keys["ctrlModifier"],
            alt=keys["altModifier"],
        )
        if taken and taken not in (label, named):
            continue
        cmds.hotkey(name=named, **keys)
        assigned.append(action.hotkey)
    return assigned


def install_menu(reset: bool = False) -> str:
    from maya import cmds, mel

    main_window = mel.eval("$tmpVar=$gMainWindow")
    if cmds.menu(MENU_NAME, exists=True):
        labels = [
            cmds.menuItem(item, query=True, label=True)
            for item in cmds.menu(MENU_NAME, query=True, itemArray=True) or []
            if not cmds.menuItem(item, query=True, divider=True)
        ]
        if not reset and labels == [label for label, _, _ in ITEMS] + ["Re-create Shelf"]:
            return MENU_NAME
        cmds.deleteUI(MENU_NAME, menu=True)
    menu = cmds.menu(MENU_NAME, label=MENU_LABEL, parent=main_window, tearOff=True)
    for label, _icon, command in ITEMS:
        cmds.menuItem(label=label, command=command, sourceType="python", parent=menu)
    cmds.menuItem(divider=True, parent=menu)
    cmds.menuItem(label="Re-create Shelf", command=_RECREATE, sourceType="python", parent=menu)
    return menu


def install_shelf(reset: bool = False) -> str:
    from maya import cmds, mel

    if cmds.about(batch=True):
        return ""
    top = mel.eval("$tmpVar=$gShelfTopLevel")
    if cmds.shelfLayout(SHELF_NAME, exists=True):
        buttons = cmds.shelfLayout(SHELF_NAME, query=True, childArray=True) or []
        current = [
            (
                cmds.shelfButton(b, query=True, annotation=True),
                cmds.shelfButton(b, query=True, image=True),
            )
            for b in buttons
            if cmds.shelfButton(b, exists=True)
        ]
        wanted = [(label, icon_path(image)) for label, image, _ in ITEMS]
        if not reset and current == wanted:
            return SHELF_NAME
        cmds.deleteUI(SHELF_NAME, layout=True)
    shelf = cmds.shelfLayout(SHELF_NAME, parent=top)
    for label, image, command in ITEMS:
        cmds.shelfButton(
            parent=shelf,
            annotation=label,
            label=label,
            image=icon_path(image),
            image1=icon_path(image),
            command=command,
            sourceType="python",
        )
    return shelf
