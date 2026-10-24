"""What Blender's Tik Manager menu runs (``tik_bridge.hub_attach``).

"Tik Manager" opens the hub attached to this Blender (on Windows owned by Blender's main
window, so it stays in front of it); TM4's "New Version" and "Publish Scene" open only the
hub's Increment Version dialog or Publish window when the open file is a work version.

The hub's requests arrive on the sidecar's server thread, and ``bpy`` may only be used on
Blender's main thread. Blender has no "run this on the main thread" call, so a timer
(``bpy.app.timers``) drains a queue of requests on the main thread; the server thread
waits for each answer. Background Blender (``blender -b``) has no event loop: there a
request runs where it arrives.

Python 3.9 syntax.
"""

from __future__ import annotations

import queue
import threading
from typing import Any, Callable, Optional, Tuple

from tik_bridge.handlers.blender import BlenderHandler
from tik_bridge.hub_attach import HubAttach

__all__ = [
    "ATTACH",
    "call_in_main",
    "host",
    "notify",
    "scene_replaced",
    "pump",
    "report",
    "run_action",
    "show_hub",
]

#: How often the timer looks for hub requests, in seconds.
PUMP_INTERVAL = 0.05

_REQUESTS: "queue.Queue[Tuple[Callable[[], Any], dict, threading.Event]]" = queue.Queue()
_LOG = {"messages": []}


def pump() -> float:
    """Run every waiting request on the main thread (the timer). Returns when to run
    again; the timer never stops while Blender runs."""
    while True:
        try:
            fn, box, done = _REQUESTS.get_nowait()
        except queue.Empty:
            return PUMP_INTERVAL
        try:
            box["value"] = fn()
        except BaseException as exc:  # handed back to the waiting thread
            box["error"] = exc
        finally:
            done.set()


def _start_pump() -> None:
    import bpy

    if not bpy.app.timers.is_registered(pump):
        bpy.app.timers.register(pump, first_interval=PUMP_INTERVAL, persistent=True)


def call_in_main(fn: Callable[[], Any]) -> Any:
    """Run ``fn`` on Blender's main thread and return its result (or raise its error)."""
    import bpy

    if bpy.app.background or threading.current_thread() is threading.main_thread():
        return fn()
    box: dict = {}
    done = threading.Event()
    _REQUESTS.put((fn, box, done))
    done.wait()
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _tell(message: str) -> None:
    """Blender shows operator reports; outside an operator the message goes to the
    console and is kept for the next report."""
    _LOG["messages"].append(("ERROR", message))
    print("Tik Manager: " + message)


def _flash(message: str) -> None:
    _LOG["messages"].append(("INFO", message))
    print("Tik Manager: " + message)


def _ask_notes(title: str, button: str) -> Optional[str]:
    return ""  # background Blender, or no hub: the operators' notes, if any, came in


def _has_ui() -> bool:
    import bpy

    return not bpy.app.background


class _Attach(HubAttach):
    def host(self):
        started = super().host()
        if started is not None:
            _start_pump()
        return started


ATTACH = _Attach(
    BlenderHandler,
    "Blender 2.93 or newer",
    call_in_main=call_in_main,
    tell=_tell,
    flash=_flash,
    ask_notes=_ask_notes,
    has_ui=_has_ui,
)


def host():
    return ATTACH.host()


def notify() -> None:
    ATTACH.notify()


def scene_replaced() -> None:
    """The open scene is another one (opened or new): drop the ingests held for the
    one before (``Session.scene_replaced``). The scene callbacks call this before
    :func:`notify`."""
    ATTACH.scene_replaced()


def show_hub():
    return ATTACH.show_hub()


def run_action(action: str, notes: Optional[str] = None):
    return ATTACH.run_action(action, notes)


def report(run: Callable[[], Any]) -> Tuple[str, str]:
    """Run a menu action and give Blender's report: ``(level, message)``, the last thing
    the attachment said, an error winning."""
    _LOG["messages"] = []
    try:
        run()
    except Exception as exc:  # shown to the artist, never a Blender traceback
        return "ERROR", str(exc) or type(exc).__name__
    said = _LOG["messages"]
    errors = [m for level, m in said if level == "ERROR"]
    if errors:
        return "ERROR", errors[-1]
    return ("INFO", said[-1][1]) if said else ("INFO", "")
