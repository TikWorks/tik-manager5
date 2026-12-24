"""What Krita's Tik Manager menu runs (``tik_bridge.hub_attach``).

"Tik Manager" opens the hub attached to this Krita, owned by its main window; TM4's "New
Version" and "Publish Scene" open only the hub's New Version dialog or Publish
window for the open document, in front of it (``tik-hub --dialog``). No Tik Manager Qt
is loaded inside Krita (it runs PyQt, TM4 needed a PyQt6 compatibility layer): the hub
is its own program.

The hub's requests arrive on the sidecar's server thread and the ``krita`` API may only
be used on Krita's main thread, so a queued PyQt signal carries each request there.

Python 3.9 syntax.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Optional

from tik_bridge.handlers.krita import KritaHandler
from tik_bridge.hub_attach import HubAttach

__all__ = [
    "ATTACH",
    "MENU_ACTIONS",
    "call_in_main",
    "menu_action",
    "notify",
    "scene_replaced",
    "pyqt",
]

_STATE = {"invoker": None}


def pyqt():
    """``(QtCore, QtGui, QtWidgets)`` of the PyQt Krita runs: PyQt6 (Krita 6), PyQt5."""
    try:
        from PyQt6 import QtCore, QtGui, QtWidgets
    except ImportError:
        from PyQt5 import QtCore, QtGui, QtWidgets
    return QtCore, QtGui, QtWidgets


def _make_invoker():
    QtCore, _QtGui, _QtWidgets = pyqt()

    class Invoker(QtCore.QObject):
        request = QtCore.pyqtSignal(object)

        def __init__(self):
            super().__init__()
            queued = getattr(QtCore.Qt, "ConnectionType", QtCore.Qt).QueuedConnection
            self.request.connect(self._run, queued)

        def _run(self, job) -> None:
            fn, box, done = job
            try:
                box["value"] = fn()
            except BaseException as exc:  # handed back to the waiting thread
                box["error"] = exc
            finally:
                done.set()

    return Invoker()


def call_in_main(fn: Callable[[], Any]) -> Any:
    """Run ``fn`` on Krita's main thread and return its result (or raise its error)."""
    if threading.current_thread() is threading.main_thread() or _STATE["invoker"] is None:
        return fn()
    box: dict = {}
    done = threading.Event()
    _STATE["invoker"].request.emit((fn, box, done))
    done.wait()
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _tell(message: str) -> None:
    _QtCore, _QtGui, QtWidgets = pyqt()
    QtWidgets.QMessageBox.information(KritaHandler().main_window(), "Tik Manager", message)


def _flash(message: str) -> None:
    from krita import Krita

    window = Krita.instance().activeWindow()
    view = window.activeView() if window is not None else None
    if view is None:
        print("Tik Manager: " + message)
        return
    _QtCore, QtGui, _QtWidgets = pyqt()
    view.showFloatingMessage("Tik Manager: " + message, QtGui.QIcon(), 4000, 1)


def _ask_notes(title: str, button: str) -> Optional[str]:
    """Notes from a dialog owned by Krita's window; None when cancelled."""
    _QtCore, _QtGui, QtWidgets = pyqt()
    text, ok = QtWidgets.QInputDialog.getText(KritaHandler().main_window(), title, "Notes:")
    return str(text) if ok else None


class _Attach(HubAttach):
    def host(self):
        if _STATE["invoker"] is None:
            try:
                _STATE["invoker"] = _make_invoker()  # on the main thread: the menu's click
            except ImportError:
                pass
        return super().host()


ATTACH = _Attach(
    KritaHandler,
    "Krita 5.2 or newer",
    call_in_main=call_in_main,
    tell=_tell,
    flash=_flash,
    ask_notes=_ask_notes,
)

#: The menu's actions: (name, label, what HubAttach runs).
MENU_ACTIONS = (
    ("show_hub", "Tik Manager", "open_hub"),
    ("new_version", "New Version", "increment_version"),
    ("publish", "Publish Scene", "publish"),
    ("send_to_review", "Send to Review", "send_to_review"),
)


def notify(*_args) -> None:
    """Krita's notifier signals call this: the document changed."""
    ATTACH.notify()


def scene_replaced(*_args) -> None:
    """The open scene is another one (opened or new): drop the ingests held for the
    one before (``Session.scene_replaced``). The scene callbacks call this before
    :func:`notify`."""
    ATTACH.scene_replaced()


def menu_action(name: str):
    action = {n: run for n, _label, run in MENU_ACTIONS}[name]
    return ATTACH.run_action(action)
