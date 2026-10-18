"""What ZBrush's Tik Manager subpalette runs (``tik_bridge.hub_attach``).

"Tik Manager" opens the hub attached to this ZBrush; "New Version" and "Publish Scene" ask
for notes in a ZBrush prompt and run without the hub when the open project is a work
version.

ZBrush has no Qt, no main-thread queue and no timer, and it gives Python no time at all
while it is idle: the sidecar's server thread only runs while a button's Python does
(ZBrush 2027.0.1). So the subpalette has a "Hub Sync" button with the hotkey
:data:`WAKE_HOTKEY`; the hub posts that hotkey to ZBrush's window for each request
(``tik_manager5.sidecar.wake``) and :func:`serve_hub` lets the server thread answer
until the requests stop. The requests run on the server thread one at a time;
``zbrush.commands`` work from it while the button runs.

Python 3.9 syntax.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Optional

from tik_bridge.actions import SHELF_ACTIONS
from tik_bridge.handlers.zbrush import ZBrushHandler, command
from tik_bridge.hub_attach import HubAttach

__all__ = [
    "ATTACH",
    "MENU_ACTIONS",
    "WAKE_HOTKEY",
    "call_in_main",
    "menu_action",
    "notify",
    "serve_hub",
]

#: The Hub Sync button's hotkey, which the hub posts to wake ZBrush (one modifier and one
#: lowercase character is all ZBrush takes).
WAKE_HOTKEY = "ALT+k"
#: How long :func:`serve_hub` keeps serving after the last request ended, for the next
#: one of a burst (opening a project is several), and the most it ever serves at once.
QUIET_SECONDS = 0.3
MOST_SECONDS = 600.0

_ONE_AT_A_TIME = threading.RLock()


def call_in_main(fn: Callable[[], Any]) -> Any:
    with _ONE_AT_A_TIME:
        return fn()


def _tell(message: str) -> None:
    try:
        command("message_ok", message, "Tik Manager")
    except (ImportError, AttributeError):
        print("Tik Manager: " + message)


#: How long a status note stays up. With no duration ZBrush keeps it until clicked and runs
#: no Python meanwhile, and it can sit hidden behind the hub.
NOTE_SECONDS = 2.0


def _flash(message: str) -> None:
    try:
        command("show_note", "Tik Manager: " + message, "", NOTE_SECONDS)
    except (ImportError, AttributeError):
        print("Tik Manager: " + message)


def _ask_notes(title: str, button: str) -> Optional[str]:
    """Notes from ZBrush's text prompt; None when cancelled."""
    try:
        text = command("ask_string", "", title + " - notes")
    except (ImportError, AttributeError):
        return ""
    return None if text is None else str(text)


ATTACH = HubAttach(
    ZBrushHandler,
    "ZBrush 2026 or newer",
    call_in_main=call_in_main,
    tell=_tell,
    flash=_flash,
    ask_notes=_ask_notes,
    wake_hotkey=WAKE_HOTKEY,
)


def serve_hub(quiet: float = QUIET_SECONDS, most: float = MOST_SECONDS, step: float = 0.02) -> None:
    """The Hub Sync button: let the sidecar answer the hub until no request has run for
    ``quiet`` seconds. ZBrush is busy meanwhile, as for any button."""
    host = ATTACH.started
    if host is None or not host.running:
        return
    start = last = time.monotonic()
    while True:
        time.sleep(step)  # the server thread runs while this one sleeps
        now = time.monotonic()
        if now - start >= most:
            return
        if host.busy():
            last = now
        elif now - last >= quiet:
            return


#: The subpalette's buttons: (name, label, what HubAttach runs), from the one actions table.
MENU_ACTIONS = tuple((a.key, a.label, a.action) for a in SHELF_ACTIONS)


def notify(*_args) -> None:
    ATTACH.notify()


def menu_action(name: str):
    action = {n: run for n, _label, run in MENU_ACTIONS}[name]
    result = ATTACH.run_action(action)
    notify()
    serve_hub()  # a following hub hears of it now, not at its next request
    return result
