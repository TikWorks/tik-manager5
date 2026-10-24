"""The Tik Manager extension Krita loads from ``pykrita/tik_manager5``: the "Tik Manager"
menu (also under Tools > Scripts, where shortcuts can be set) and the document events
that refresh an attached hub.

Python 3.9 syntax: this runs inside Krita.
"""

from __future__ import annotations

import functools

from tik_bridge.krita_setup import launch

__all__ = ["REPLACING", "SIGNALS", "register"]

#: The notifier signals that change what an attached hub shows.
SIGNALS = ("imageCreated", "imageSaved", "imageClosed", "viewCreated")
#: The ones after which the open document is another one (a new or opened document, or
#: one closed); a save, or another view of a document, keeps it.
REPLACING = ("imageCreated", "imageClosed")


def _scene_replaced(*_args) -> None:
    """The ingests held for the document before never came into this one (TM5-175).
    A document the handler opens and closes itself (an Import's source) replaces none."""
    from tik_bridge.handlers import krita as krita_handler

    if krita_handler.opening_own_document():
        return
    launch.scene_replaced()
    launch.notify()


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
            for signal in SIGNALS:
                slot = _scene_replaced if signal in REPLACING else launch.notify
                getattr(notifier, signal).connect(slot)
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
