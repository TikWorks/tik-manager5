"""What ZBrush's Tik Manager subpalette runs (``tik_bridge.hub_attach``).

"Tik Manager" opens the hub attached to this ZBrush; "New Version" and "Publish Scene"
open only the hub's Increment Version dialog or Publish window for the open project, in
front of it (``tik-hub --dialog``).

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

import os
import threading
import time
from typing import Any, Callable, Optional

from tik_bridge.actions import SHELF_ACTIONS
from tik_bridge.handlers.zbrush import ZBrushHandler, command, mark_dirty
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
#: one of a burst (opening a project is several), and the most it serves in one press.
#: The hub posts the hotkey again while a request waits, so a request longer than
#: ``MOST_SECONDS`` (a big publish) is served by the next press and ZBrush is never held
#: longer than that if a request hangs.
QUIET_SECONDS = 0.3
MOST_SECONDS = 2.0
#: How long a press waits for a first request: one the hub posted for has arrived by
#: then, and a press left over from an answered request costs no more.
FIRST_SECONDS = 0.1
#: After a button of the subpalette, long enough for a hub that holds a ``dcc.wait`` to
#: hear of it (the raise of "Tik Manager", a save from the menu).
TELL_HUB_SECONDS = 0.5
#: How long the Tik Manager button waits for the hub that seems attached to answer its
#: raise before opening a new one.
CONFIRM_SECONDS = 1.5
#: The serve log in the sidecar's runtime folder, kept under ``_LOG_BYTES``.
SERVE_LOG = "zbrush_serve.log"
_LOG_BYTES = 256 * 1024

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


def _hub_heard(host: Any, seq: int, most: float = CONFIRM_SECONDS, step: float = 0.02) -> bool:
    """Whether a live hub took the raise ``seq``. ZBrush ran no Python while it was idle,
    so the long polls of hubs that have closed since still look attached; a live hub
    answers by waiting again, which needs this button's time to arrive."""
    start = time.monotonic()
    while time.monotonic() - start < most:
        if host.heard(seq):
            return True
        time.sleep(step)  # the sidecar's threads run meanwhile
    return host.heard(seq)


ATTACH = HubAttach(
    ZBrushHandler,
    "ZBrush 2026 or newer",
    call_in_main=call_in_main,
    tell=_tell,
    flash=_flash,
    ask_notes=_ask_notes,
    wake_hotkey=WAKE_HOTKEY,
    confirm_raise=_hub_heard,
    find_window_late=True,
)


_SERVING = {"now": False}


def _log(host: Any, line: str) -> None:
    """One line in the serve log; never fails the button."""
    try:
        path = os.path.join(host.runtime_dir, SERVE_LOG)
        mode = "w" if os.path.isfile(path) and os.path.getsize(path) > _LOG_BYTES else "a"
        with open(path, mode, encoding="utf-8") as handle:
            handle.write("%s %s\n" % (time.strftime("%H:%M:%S"), line))
    except Exception:
        pass


def serve_hub(quiet: float = QUIET_SECONDS, most: float = MOST_SECONDS, step: float = 0.02) -> None:
    """The Hub Sync button: let the sidecar answer the hub until no request has run for
    ``quiet`` seconds, and never longer than ``most``. ZBrush is busy meanwhile, as for
    any button. When it ends quiet the artist has ZBrush again, so the open project counts
    as changed from then on."""
    host = ATTACH.started
    if host is None or not host.running or _SERVING["now"]:
        return
    _SERVING["now"] = True
    start = last = time.monotonic()
    served = False
    ending = "capped"
    try:
        while True:
            time.sleep(step)  # the server thread runs while this one sleeps
            now = time.monotonic()
            if now - start >= most:
                break
            if host.busy():
                last, served = now, True
            elif now - last >= (quiet if served else min(quiet, FIRST_SECONDS)):
                ending = "quiet"
                mark_dirty()
                break
    finally:
        _SERVING["now"] = False
        if served or ending == "capped":
            _log(host, "served %.2f s, %s" % (time.monotonic() - start, ending))


#: The subpalette's buttons: (name, label, what HubAttach runs), from the one actions table.
MENU_ACTIONS = tuple((a.key, a.label, a.action) for a in SHELF_ACTIONS)


def notify(*_args) -> None:
    ATTACH.notify()


def menu_action(name: str):
    action = {n: run for n, _label, run in MENU_ACTIONS}[name]
    result = ATTACH.run_action(action)
    notify()
    serve_hub(most=TELL_HUB_SECONDS)  # a following hub hears of it now
    return result
