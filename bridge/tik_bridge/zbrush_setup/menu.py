"""The Tik Manager subpalette in ZBrush's ZPlugin menu, with TM4's three actions and
Send to Review. ``tik_manager5.py`` (in a ``ZBRUSH_PLUGIN_PATH`` folder) calls
:func:`install` when ZBrush starts.

Python 3.9 syntax: this runs inside ZBrush.
"""

from __future__ import annotations

from tik_bridge.handlers.zbrush import command
from tik_bridge.zbrush_setup import launch

__all__ = ["PALETTE", "install", "run"]

PALETTE = "ZPlugin:Tik Manager"


def run(name: str) -> None:
    try:
        launch.menu_action(name)
    except Exception as exc:  # never let a click take ZBrush down
        print("Tik Manager: %s failed: %s" % (name, exc))


def _callback(name: str):
    def clicked(*_args) -> None:
        run(name)

    return clicked


#: The button the hub wakes ZBrush with (``launch.serve_hub``).
SYNC_LABEL = "Hub Sync"


def _sync(*_args) -> None:
    try:
        launch.serve_hub()
    except Exception as exc:  # never let a click take ZBrush down
        print("Tik Manager: Hub Sync failed: %s" % exc)


_INSTALLED = {"done": False}


def install() -> None:
    """Add the subpalette and its buttons. Running it again adds nothing: ZBrush may run the
    script from two folders (its asset folder, and Tik Manager's when the hub starts it),
    both in its one Python, which imports this module once.

    The buttons are not checked with ``exists``: ZBrush answers yes for
    ``ZPlugin:Tik Manager:Tik Manager`` because the subpalette has that name, and the
    button that opens the hub was left out."""
    if _INSTALLED["done"]:
        return
    _INSTALLED["done"] = True
    if not command("exists", PALETTE):
        command("add_subpalette", PALETTE, 0)  # 0: title and minimise button
    for name, label, _action in launch.MENU_ACTIONS:
        command("add_button", "%s:%s" % (PALETTE, label), label, _callback(name))
    command(
        "add_button",
        "%s:%s" % (PALETTE, SYNC_LABEL),
        "Lets the hub reach ZBrush. The hub presses it (%s) for you." % launch.WAKE_HOTKEY,
        _sync,
        hotkey=launch.WAKE_HOTKEY,
    )
    # A ZBrush the hub launched serves that hub from the start (TM5-174).
    launch.ATTACH.attach_on_start()
