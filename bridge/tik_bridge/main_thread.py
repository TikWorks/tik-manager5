"""Run the hub's requests on a Qt DCC's main thread.

The hub's requests reach the DCC on the sidecar's server thread, and most DCC APIs may
only be used on the main thread. In a DCC that runs Qt (Substance Painter, Mari, Katana,
Gaffer), a queued signal carries each request to an object living on the main thread,
and the server thread waits for the answer. 3ds Max's launcher keeps its own copy.

Most of them run PySide; Katana runs PyQt, so ``QtMainThread(("pyqt", "pyside"))`` tries
PyQt first.

Python 3.9 syntax.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Optional, Tuple

__all__ = ["QtMainThread", "pyqt_core"]


class QtMainThread:
    """``install()`` on the main thread (a menu click), then ``call(fn)`` from anywhere.

    Before ``install()``, or when there is no Qt, ``call`` runs ``fn`` where it is.
    """

    def __init__(self, bindings: Tuple[str, ...] = ("pyside", "pyqt")):
        self.bindings = bindings
        self.invoker: Optional[Any] = None

    def install(self) -> None:
        if self.invoker is not None:
            return
        for binding in self.bindings:
            try:
                self.invoker = _make_invoker(binding)
                return
            except ImportError:
                continue  # no Qt: requests then run where they arrive

    def call(self, fn: Callable[[], Any]) -> Any:
        if threading.current_thread() is threading.main_thread() or self.invoker is None:
            return fn()
        box: dict = {}
        done = threading.Event()
        self.invoker.request.emit((fn, box, done))
        done.wait()
        if "error" in box:
            raise box["error"]
        return box.get("value")


def pyqt_core():
    """PyQt's ``QtCore``: PyQt6, else PyQt5."""
    try:
        from PyQt6 import QtCore
    except ImportError:
        from PyQt5 import QtCore
    return QtCore


def _make_invoker(binding: str = "pyside"):
    if binding == "pyqt":
        core = pyqt_core()
        signal = core.pyqtSignal
        queued = getattr(core.Qt, "ConnectionType", core.Qt).QueuedConnection
    else:
        from tik_bridge import qt

        qt.require()
        core, signal = qt.QtCore, qt.Signal
        queued = qt.qt_enum("ConnectionType", "QueuedConnection")

    class Invoker(core.QObject):
        request = signal(object)

        def __init__(self):
            super().__init__()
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
