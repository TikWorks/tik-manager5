"""What ``~/.katana/init.py``'s Tik Manager block runs: the scene callbacks that refresh an
attached hub when a project is loaded, saved or started.

Python 3.9 syntax: this runs inside Katana.
"""

from __future__ import annotations

from tik_bridge.katana_setup import launch

__all__ = ["CALLBACKS", "install"]

#: ``Callbacks.Type`` members that change what an attached hub shows.
CALLBACKS = ("onSceneLoad", "onSceneSave", "onNewScene")


def install() -> None:
    from Katana import Callbacks

    for name in CALLBACKS:
        kind = getattr(Callbacks.Type, name, None)
        if kind is not None:
            Callbacks.addCallback(kind, launch.notify)
