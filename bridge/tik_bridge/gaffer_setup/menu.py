"""The Tik Manager menu in every Gaffer script window (TM4's three actions and Send
to Review) and the signals that refresh an attached hub.
``~/gaffer/startup/gui/tik_manager5.py`` calls :func:`install` with Gaffer's ``application``.

Python 3.9 syntax: this runs inside Gaffer.
"""

from __future__ import annotations

import functools

from tik_bridge.gaffer_setup import launch
from tik_bridge.handlers.gaffer import set_current_script

__all__ = ["install", "run", "watch"]


def run(name: str, application, menu) -> None:
    """A menu item: the script of the window it was clicked in becomes the current one."""
    import GafferUI

    try:
        window = menu.ancestor(GafferUI.ScriptWindow)
        set_current_script(window.scriptNode() if window is not None else None, application)
        launch.menu_action(name)
    except Exception as exc:  # never let a click take Gaffer down
        print("Tik Manager: %s failed: %s" % (name, exc))


def _scene_replaced() -> None:
    """The ingests held for the script before never came into this one (TM5-175). A
    script saved under a new name holds none under its new name either."""
    launch.scene_replaced()
    launch.notify()


def watch(script) -> None:
    """Notify the hub when ``script`` is saved under a new name or loaded."""

    def plug_set(plug):
        if plug.getName() == "fileName":
            _scene_replaced()

    script.plugSetSignal().connect(plug_set, scoped=False)


def _script_added(child) -> None:
    """A new script window: watch it; it is a new, untitled script."""
    watch(child)
    _scene_replaced()


def install(application) -> None:
    import GafferUI

    set_current_script(None, application)
    definition = GafferUI.ScriptWindow.menuDefinition(application)
    for name, label, _run in launch.MENU_ACTIONS:
        definition.append(
            "/Tik Manager/" + label, {"command": functools.partial(run, name, application)}
        )
    scripts = application.root()["scripts"]
    for script in scripts.children():
        watch(script)
    scripts.childAddedSignal().connect(lambda _parent, child: _script_added(child), scoped=False)
    # Launched from the hub (TM5-174): serve it, so it attaches to this Gaffer on its own.
    launch.ATTACH.attach_on_start()
