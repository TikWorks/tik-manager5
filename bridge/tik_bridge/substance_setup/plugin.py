"""The Tik Manager menu in Substance 3D Painter's menu bar, and the project events that
refresh an attached hub. ``python/startup/tik_manager5_menu.py`` calls :func:`start_plugin`
and :func:`close_plugin`.

TM4's ``close_plugin`` removed every top-level widget whose module started with
``tik_manager4``; this one removes just its own menu and unhooks its events.

Python 3.9 syntax: this runs inside Substance Painter.
"""

from __future__ import annotations

import functools

from tik_bridge.substance_setup import launch

__all__ = ["EVENTS", "REPLACING", "close_plugin", "start_plugin"]

#: The project events that change what an attached hub shows.
EVENTS = ("ProjectOpened", "ProjectCreated", "ProjectSaved", "ProjectAboutToClose")
#: The ones after which the open project is another one; a save keeps the project.
REPLACING = ("ProjectOpened", "ProjectCreated", "ProjectAboutToClose")

_STATE = {"menu": None, "events": []}


def _scene_replaced(*_args) -> None:
    """The ingests held for the project before never came into this one (TM5-175)."""
    launch.scene_replaced()
    launch.notify()


def _run_menu(name: str, *_args) -> None:
    try:
        launch.menu_action(name)
    except Exception as exc:  # never let a click take Substance Painter down
        print("Tik Manager: %s failed: %s" % (name, exc))


def start_plugin() -> None:
    import substance_painter

    window = substance_painter.ui.get_main_window()
    menu = window.menuBar().addMenu("Tik Manager")
    for name, label, _run in launch.MENU_ACTIONS:
        action = menu.addAction(label)
        action.triggered.connect(functools.partial(_run_menu, name))
    _STATE["menu"] = menu
    dispatcher = substance_painter.event.DISPATCHER
    for event_name in EVENTS:
        event = getattr(substance_painter.event, event_name, None)
        if event is not None:
            slot = _scene_replaced if event_name in REPLACING else launch.notify
            dispatcher.connect(event, slot)
            _STATE["events"].append((event, slot))
    # Launched from the hub (TM5-174): serve it, so it attaches to this Painter on its own.
    launch.ATTACH.attach_on_start()


def close_plugin() -> None:
    import substance_painter

    dispatcher = substance_painter.event.DISPATCHER
    for event, slot in _STATE["events"]:
        dispatcher.disconnect(event, slot)
    _STATE["events"] = []
    if _STATE["menu"] is not None:
        menu = _STATE["menu"]
        substance_painter.ui.get_main_window().menuBar().removeAction(menu.menuAction())
        menu.deleteLater()
        _STATE["menu"] = None
