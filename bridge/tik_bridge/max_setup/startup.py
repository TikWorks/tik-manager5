"""What runs when 3ds Max starts with Tik Manager (``tik_manager5_startup.py``).

* The macros and the "Tik Manager" menu (``menu.install``).
* An attached hub hears about every open, save, new and reset (``launch.notify``):
  TM4 had no scene callbacks, so its window went stale after File > Open.

Nothing here imports the engine: a 3ds Max whose Python cannot run it still starts.

Python 3.9 syntax.
"""

from __future__ import annotations

__all__ = ["CALLBACK_ID", "EVENTS", "on_scene_event", "run"]

CALLBACK_ID = "tik_manager5"
EVENTS = ("filePostOpen", "filePostSave", "systemPostNew", "systemPostReset")


def on_scene_event() -> None:
    try:
        from tik_bridge.max_setup import launch

        launch.notify()
    except Exception as exc:  # a scene event never breaks on Tik Manager
        print("Tik Manager: %s" % exc)


def run() -> None:
    """Add the menu and register the scene callbacks (once: earlier ones are replaced)."""
    from pymxs import runtime as rt

    from tik_bridge.max_setup import menu

    menu.install()
    # Launched from the hub (TM5-174): serve it, so it attaches to this 3ds Max on its own.
    from tik_bridge.max_setup import launch

    launch.ATTACH.attach_on_start()
    rt.callbacks.removeScripts(id=rt.Name(CALLBACK_ID))
    for event in EVENTS:
        rt.callbacks.addScript(
            rt.Name(event),
            'python.Execute "from tik_bridge.max_setup import startup; startup.on_scene_event()"',
            id=rt.Name(CALLBACK_ID),
        )
