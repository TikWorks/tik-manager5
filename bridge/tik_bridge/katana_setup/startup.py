"""What ``~/.katana/init.py``'s Tik Manager block runs: the scene callbacks that refresh an
attached hub when a project is loaded, saved or started.

Python 3.9 syntax: this runs inside Katana.
"""

from __future__ import annotations

from tik_bridge.katana_setup import launch

__all__ = ["CALLBACKS", "REPLACING", "install"]

#: ``Callbacks.Type`` members that change what an attached hub shows.
CALLBACKS = ("onSceneLoad", "onSceneSave", "onNewScene")
#: The ones after which the open project is another one; a save keeps the project.
REPLACING = ("onSceneLoad", "onNewScene")


def _scene_replaced(*_args, **_kwargs) -> None:
    """The ingests held for the project before never came into this one (TM5-175)."""
    launch.scene_replaced()
    launch.notify()


def install() -> None:
    from Katana import Callbacks

    # Launched from the hub (TM5-174): serve it, so it attaches to this Katana on its own.
    launch.ATTACH.attach_on_start()

    for name in CALLBACKS:
        kind = getattr(Callbacks.Type, name, None)
        if kind is not None:
            Callbacks.addCallback(kind, _scene_replaced if name in REPLACING else launch.notify)
