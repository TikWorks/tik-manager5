"""The Tik Manager subpalette in ZBrush's ZPlugin menu, with TM4's three actions.
``tik_manager5.py`` (in a ``ZBRUSH_PLUGIN_PATH`` folder) calls :func:`install` when ZBrush
starts.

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


def install() -> None:
    """Add the subpalette and its buttons. Running it again adds nothing: ZBrush may run the
    script from two folders (its asset folder, and Tik Manager's when the hub starts it)."""
    if not command("exists", PALETTE):
        command("add_subpalette", PALETTE, 0)  # 0: title and minimise button
    for name, label, _action in launch.MENU_ACTIONS:
        button = "%s:%s" % (PALETTE, label)
        if not command("exists", button):
            command("add_button", button, label, _callback(name))
