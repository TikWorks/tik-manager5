"""The Tik Manager plugin inside Cinema 4D: a command per menu action, the Tik Manager
menu in the main menu bar, the hub attachment once Cinema 4D has started (when a hub
launched it), and a message hook that runs the hub's requests on the main thread and
tells an attached hub when the open document changes. ``tik_manager5.pyp``
calls :func:`register` and forwards ``PluginMessage``.

The plugin ids are Tik Manager's own (``1066300`` to ``1066304``).

Python 3.9 syntax: this runs inside Cinema 4D.
"""

from __future__ import annotations

from typing import Dict, Optional

from tik_bridge.cinema4d_setup import launch

__all__ = ["COMMAND_IDS", "build_menu", "plugin_message", "register"]

#: Command plugin id of each menu action.
COMMAND_IDS: Dict[str, int] = {
    "hub": 1066302,
    "new_version": 1066303,
    "publish": 1066304,
    # The input stamps' container id (``handlers.cinema4d.STAMP_ID``): Tik Manager's own too,
    # and no plugin has it. A made-up number could be another plugin's.
    "send_to_review": 1066300,
}
#: What the message hook last saw open, to tell the hub only when it changed.
_SEEN: Dict[str, Optional[str]] = {"scene": None}


def _command_class(name: str):
    import c4d

    class TikCommand(c4d.plugins.CommandData):
        def Execute(self, doc):  # noqa: N802 - Cinema 4D's name
            try:
                launch.menu_action(name)
            except Exception as exc:  # never let a click take Cinema 4D down
                print("Tik Manager: %s failed: %s" % (name, exc))
            return True

    return TikCommand


def _message_class():
    import c4d

    class TikMessages(c4d.plugins.MessageData):
        def CoreMessage(self, id, bc):  # noqa: N802,A002 - Cinema 4D's names
            if id == launch.MAIN_THREAD_EVENT:
                launch.MAIN.drain()
            elif id == c4d.EVMSG_CHANGE:
                watch()
            return True

    return TikMessages


def watch() -> None:
    """Tell an attached hub when the active document is another file than before. The
    ingests held for the document before never came into this one, so they are dropped
    first (an untitled document saved under a name already holds none under its new one)."""
    try:
        scene = launch.Cinema4dHandler().current_scene()
    except RuntimeError:
        scene = None
    if scene != _SEEN["scene"]:
        _SEEN["scene"] = scene
        launch.scene_replaced()
        launch.notify()


def register() -> bool:
    import c4d

    for name, label, _action in launch.MENU_ACTIONS:
        c4d.plugins.RegisterCommandPlugin(
            id=COMMAND_IDS[name],
            str=label,
            info=0,
            icon=None,
            help=label,
            dat=_command_class(name)(),
        )
    return bool(
        c4d.plugins.RegisterMessagePlugin(
            id=launch.MAIN_THREAD_EVENT, str="Tik Manager", info=0, dat=_message_class()()
        )
    )


def build_menu() -> None:
    """Add the Tik Manager menu to the main menu bar."""
    import c4d

    main = c4d.gui.GetMenuResource("M_EDITOR")
    menu = c4d.BaseContainer()
    menu.InsData(c4d.MENURESOURCE_SUBTITLE, "Tik Manager")
    for name, _label, _action in launch.MENU_ACTIONS:
        menu.InsData(c4d.MENURESOURCE_COMMAND, "PLUGIN_CMD_%d" % COMMAND_IDS[name])
    main.InsData(c4d.MENURESOURCE_SUBMENU, menu)


def plugin_message(id: int, data) -> bool:  # noqa: A002 - Cinema 4D's name
    import c4d

    if id == c4d.C4DPL_BUILDMENU:
        build_menu()
        return True
    if id == c4d.C4DPL_PROGRAM_STARTED:
        # Serve the hub that launched this Cinema 4D (TM5-174), as every DCC does.
        launch.ATTACH.attach_on_start()
        return True
    return False
