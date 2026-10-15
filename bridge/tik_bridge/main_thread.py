"""Run the hub's requests on a Qt DCC's main thread.

The hub's requests reach the DCC on the sidecar's server thread, and most DCC APIs may
only be used on the main thread. In a DCC that runs Qt (Substance Painter, Mari, Katana,
Gaffer), a queued signal carries each request to an object living on the main thread,
and the server thread waits for the answer. 3ds Max's launcher keeps its own copy.

Python 3.9 syntax.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Optional

__all__ = ["QtMainThread"]


class QtMainThread:
    """``install()`` on the main thread (a menu click), then ``call(fn)`` from anywhere.

    Before ``install()``, or when there is no Qt, ``call`` runs ``fn`` where it is.
    """

    def __init__(self):
        self.invoker: Optional[Any] = None

    def install(self) -> None:
        if self.invoker is not None:
            return
        try:
            self.invoker = _make_invoker()
        except ImportError:
            pass  # no Qt: requests then run where they arrive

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


def _make_invoker():
    from tik_bridge import qt

    qt.require()

    class Invoker(qt.QtCore.QObject):
        request = qt.Signal(object)

        def __init__(self):
            super().__init__()
            self.request.connect(self._run, qt.qt_enum("ConnectionType", "QueuedConnection"))

        def _run(self, job) -> None:
            fn, box, done = job
            try:
                box["value"] = fn()
            except BaseException as exc:  # handed back to the waiting thread
                box["error"] = exc
            finally:
                done.set()

    return Invoker()
