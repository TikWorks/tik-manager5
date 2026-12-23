"""What 3ds Max's Tik Manager menu runs (``tik_bridge.hub_attach``).

"Tik Manager" opens the hub attached to this 3ds Max, owned by its main window (it stays
in front of 3ds Max); TM4's "New Version" and "Publish Scene" open only the hub's
New Version dialog or Publish window for the open scene, in front of it
(``tik-hub --dialog``).

``pymxs`` may only be used on 3ds Max's main thread, and the hub's requests arrive on
the sidecar's server thread. 3ds Max runs Qt, so a queued Qt signal carries each request
to an object living on the main thread; the server thread waits for the answer.

Python 3.9 syntax.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Optional

from tik_bridge.handlers.max import MaxHandler
from tik_bridge.hub_attach import HubAttach

__all__ = ["ATTACH", "call_in_main", "menu_action", "notify", "scene_replaced"]

_STATE = {"invoker": None}


def _make_invoker():
    """A QObject on the main thread that runs what its signal brings."""
    from tik_bridge import qt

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


def call_in_main(fn: Callable[[], Any]) -> Any:
    """Run ``fn`` on 3ds Max's main thread and return its result (or raise its error)."""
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
    from pymxs import runtime as rt

    rt.messageBox(message, title="Tik Manager")


def _flash(message: str) -> None:
    from pymxs import runtime as rt

    rt.displayTempPrompt("Tik Manager: " + message, 5000)


def _ask_notes(title: str, button: str) -> Optional[str]:
    """Notes from a dialog owned by 3ds Max's window; None when cancelled."""
    from tik_bridge import qt

    if not qt.available():
        return ""
    text, ok = qt.QtWidgets.QInputDialog.getText(MaxHandler().main_window(), title, "Notes:")
    return str(text) if ok else None


class _Attach(HubAttach):
    def host(self):
        if _STATE["invoker"] is None:
            try:
                _STATE["invoker"] = _make_invoker()  # on the main thread: the menu's click
            except ImportError:
                pass  # no Qt: requests then run where they arrive
        return super().host()


ATTACH = _Attach(
    MaxHandler,
    "3ds Max 2024 or newer",
    call_in_main=call_in_main,
    tell=_tell,
    flash=_flash,
    ask_notes=_ask_notes,
)


def notify() -> None:
    ATTACH.notify()


def scene_replaced() -> None:
    """The open scene is another one (opened or new): drop the ingests held for the
    one before (``Session.scene_replaced``). The scene callbacks call this before
    :func:`notify`."""
    ATTACH.scene_replaced()


#: The menu's actions (``menu.ACTIONS``) -> what they run.
MENU_ACTIONS = {
    "show_hub": "open_hub",
    "new_version": "increment_version",
    "publish": "publish",
    "send_to_review": "send_to_review",
}


def menu_action(name: str):
    """What a Tik Manager macro runs."""
    return ATTACH.run_action(MENU_ACTIONS[name])
