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
    command("add_subpalette", PALETTE)
    for name, label, _action in launch.MENU_ACTIONS:
        command("add_button", "%s:%s" % (PALETTE, label), label, _callback(name))
