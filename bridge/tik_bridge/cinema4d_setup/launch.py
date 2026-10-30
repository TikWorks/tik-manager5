"""What Cinema 4D's Tik Manager menu runs (``tik_bridge.hub_attach``).

"Tik Manager" opens the hub attached to this Cinema 4D; "New Version" and "Publish
Scene" open only the hub's Increment Version dialog or Publish window for the open
document, in front of it (``tik-hub --dialog``).

Cinema 4D has no Qt, and its documents may only be changed on the main thread. The hub's
requests arrive on the sidecar's server thread, so :class:`C4dMainThread` queues them and
wakes the main thread with ``SpecialEventAdd``; the plugin's message hook runs the queue
there (``tik_bridge.cinema4d_setup.plugin``).

Python 3.9 syntax.
"""

from __future__ import annotations

import queue
import threading
from typing import Any, Callable, Optional

from tik_bridge.actions import SHELF_ACTIONS
from tik_bridge.handlers.cinema4d import Cinema4dHandler
from tik_bridge.hub_attach import HubAttach

__all__ = [
    "ATTACH",
    "MAIN",
    "MAIN_THREAD_EVENT",
    "C4dMainThread",
    "menu_action",
    "notify",
    "scene_replaced",
]

#: The ``SpecialEventAdd`` id that wakes the main thread (the message plugin's id).
MAIN_THREAD_EVENT = 1066301


def _is_main_thread() -> bool:
    try:
        import c4d

        return bool(c4d.threading.GeIsMainThread())
    except (ImportError, AttributeError):
        return threading.current_thread() is threading.main_thread()


class C4dMainThread:
    """``call(fn)`` from any thread runs ``fn`` on Cinema 4D's main thread and returns
    its value; ``drain()`` (on the main thread) runs what is queued."""

    def __init__(self):
        self.jobs: "queue.Queue" = queue.Queue()

    def call(self, fn: Callable[[], Any]) -> Any:
        if _is_main_thread():
            return fn()
        import c4d

        box: dict = {}
        done = threading.Event()
        self.jobs.put((fn, box, done))
        c4d.SpecialEventAdd(MAIN_THREAD_EVENT)
        done.wait()
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def drain(self) -> int:
        ran = 0
        while True:
            try:
                fn, box, done = self.jobs.get_nowait()
            except queue.Empty:
                return ran
            try:
                box["value"] = fn()
            except BaseException as exc:  # handed back to the waiting thread
                box["error"] = exc
            finally:
                done.set()
                ran += 1


MAIN = C4dMainThread()


def _tell(message: str) -> None:
    import c4d

    c4d.gui.MessageDialog(message)


def _flash(message: str) -> None:
    import c4d

    c4d.StatusSetText("Tik Manager: " + message)


def _ask_notes(title: str, button: str) -> Optional[str]:
    """Notes from Cinema 4D's input dialog; None when cancelled."""
    import c4d

    text = c4d.gui.InputDialog(title + " - notes", "")
    return None if text is None else str(text)


ATTACH = HubAttach(
    Cinema4dHandler,
    "Cinema 4D 2023 or newer",
    call_in_main=MAIN.call,
    tell=_tell,
    flash=_flash,
    ask_notes=_ask_notes,
)

#: The menu's actions: (name, label, what HubAttach runs), from the one actions table.
MENU_ACTIONS = tuple((a.key, a.label, a.action) for a in SHELF_ACTIONS)


def notify(*_args) -> None:
    """The open document was saved, opened or switched."""
    ATTACH.notify()


def scene_replaced(*_args) -> None:
    """The open scene is another one (opened or new): drop the ingests held for the
    one before (``Session.scene_replaced``). The scene callbacks call this before
    :func:`notify`."""
    ATTACH.scene_replaced()


def menu_action(name: str):
    action = {n: run for n, _label, run in MENU_ACTIONS}[name]
    return ATTACH.run_action(action)
