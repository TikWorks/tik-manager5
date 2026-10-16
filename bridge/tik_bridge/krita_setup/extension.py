"""The Tik Manager extension Krita loads from ``pykrita/tik_manager5``: the "Tik Manager"
menu (also under Tools > Scripts, where shortcuts can be set) and the document events
that refresh an attached hub.

Python 3.9 syntax: this runs inside Krita.
"""

from __future__ import annotations

import functools

from tik_bridge.krita_setup import launch

__all__ = ["register"]


def _extension_class():
    from krita import Extension

    class TikManagerExtension(Extension):
        def __init__(self, parent):
            super().__init__(parent)
            self.menus = []

        def setup(self) -> None:
            from krita import Krita

            notifier = Krita.instance().notifier()
            notifier.setActive(True)
            for signal in ("imageCreated", "imageSaved", "imageClosed", "viewCreated"):
                getattr(notifier, signal).connect(launch.notify)
            # Launched from the hub (TM5-174): serve it, so it attaches to this Krita on its own.
            launch.ATTACH.attach_on_start()

        def createActions(self, window) -> None:  # noqa: N802 - Krita's name
            actions = []
            for name, label, _run in launch.MENU_ACTIONS:
                action = window.createAction("tik_manager5_" + name, label, "tools/scripts")
                action.triggered.connect(functools.partial(_run_menu, name))
                actions.append(action)
            qwindow = window.qwindow()
            bar = qwindow.menuBar() if qwindow is not None else None
            if bar is not None:
                menu = bar.addMenu("Tik Manager")
                for action in actions:
                    menu.addAction(action)
                self.menus.append(menu)

    return TikManagerExtension


def _run_menu(name: str, *_args) -> None:
    try:
        launch.menu_action(name)
    except Exception as exc:  # never let a click take Krita down
        print("Tik Manager: %s failed: %s" % (name, exc))


def register() -> None:
    """Add the extension to Krita (the ``pykrita`` package calls this on start)."""
    from krita import Krita

    Krita.instance().addExtension(_extension_class()(Krita.instance()))
