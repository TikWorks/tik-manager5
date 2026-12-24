"""Running slow calls off the UI thread and handing their results back to it.

``Background.run(fn, done, failed)`` runs ``fn()`` on a worker thread and calls ``done(result)``
or ``failed(exc)`` on the UI thread. Scene actions (a Maya save or publish) and long polls
go through here so the window never freezes while a DCC works.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from PySide6.QtCore import QEventLoop, QObject, Signal, Slot

__all__ = ["POLL_MS", "Background", "Closing", "Poller", "wait_for"]

#: How long one ``events.poll`` / ``dcc.wait`` long poll is held open, in milliseconds.
POLL_MS = 20000


class Closing(RuntimeError):
    """The hub closed while an answer was waited for: there is nobody left to tell."""


class _Bridge(QObject):
    deliver = Signal(object)

    def __init__(self):
        super().__init__()
        self.deliver.connect(self._run, type=_queued())

    @Slot(object)
    def _run(self, callback):
        callback()


def _queued():
    from PySide6.QtCore import Qt

    return Qt.ConnectionType.QueuedConnection


class Background:
    def __init__(self, workers: int = 4):
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="tik-hub")
        self._bridge = _Bridge()
        self._pending = 0
        self._lock = threading.Lock()
        self._closed = False

    def busy(self) -> bool:
        """True while a job runs or its result has not reached the UI thread yet."""
        return self._pending > 0

    @property
    def closed(self) -> bool:
        return self._closed

    def _finish(self, callback: Callable[[], None] | None) -> Callable[[], None]:
        def finish():
            try:
                if callback is not None:
                    callback()
            except RuntimeError as exc:
                # The window or dialog that asked was closed and deleted meanwhile: its
                # answer has nowhere to go.
                if "already deleted" not in str(exc):
                    raise
            finally:
                with self._lock:
                    self._pending -= 1

        return finish

    def on_ui(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` on the UI thread (from any thread)."""
        self._bridge.deliver.emit(callback)

    def run(
        self,
        fn: Callable[[], Any],
        done: Callable[[Any], None] | None = None,
        failed: Callable[[BaseException], None] | None = None,
    ) -> None:
        def work():
            try:
                result = fn()
            except BaseException as exc:  # handed to the UI, never lost on a thread
                self.on_ui(self._finish(None if failed is None else (lambda e=exc: failed(e))))
                return
            self.on_ui(self._finish(None if done is None else (lambda r=result: done(r))))

        with self._lock:
            if self._closed:  # the window closed: a late job (a timer's) has no one to answer
                return
            self._pending += 1
        self._pool.submit(work)

    def wait(self, fn: Callable[[], Any]) -> Any:
        """``fn()`` on a worker thread, its result here: for the few answers the UI thread
        cannot go on without. Meanwhile the window keeps answering the system (not the
        artist's clicks), so a DCC that owns the window and waits on it is never hung by
        the hub waiting on that DCC. Raises what ``fn`` raised; ``Closing`` once closed."""
        with self._lock:
            if self._closed:
                raise Closing("the window is closing")
            future = self._pool.submit(fn)
        loop = QEventLoop()
        # Also called when a shutdown cancels it, so the loop always ends.
        future.add_done_callback(lambda _f: self.on_ui(loop.quit))
        loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
        if future.cancelled() or not future.done():
            raise Closing("the window is closing")
        return future.result()

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
        self._pool.shutdown(wait=False, cancel_futures=True)


def wait_for(background: Background | None, fn: Callable[[], Any]) -> Any:
    """``background.wait(fn)``; without a ``background`` (a window opened on its own) ``fn()``
    right here. ``fn`` must not read widgets: they belong to the UI thread."""
    return fn() if background is None else background.wait(fn)


class Poller:
    """Calls ``step()`` again and again on its own thread until stopped.

    ``step`` is a blocking long poll (``events.poll`` with ``wait_ms``, ``dcc.wait``); it
    returns something for ``deliver`` (called on the UI thread) or None for nothing new.
    A failing step backs off for ``retry_s`` seconds.
    """

    def __init__(
        self,
        background: Background,
        step: Callable[[], Any],
        deliver: Callable[[Any], None],
        retry_s: float = 5.0,
    ):
        self._background = background
        self._step = step
        self._deliver = deliver
        self._retry_s = retry_s
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="tik-hub-poll", daemon=True)

    def start(self) -> Poller:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                result = self._step()
            except Exception:
                self._stop.wait(self._retry_s)
                continue
            if result is not None and not self._stop.is_set():
                self._background.on_ui(lambda r=result: self._deliver(r))
