"""What ZBrush's Tik Manager subpalette runs (``tik_bridge.hub_attach``).

"Tik Manager" opens the hub attached to this ZBrush; "New Version" and "Publish Scene" ask
for notes in a ZBrush prompt and run without the hub when the open project is a work
version.

ZBrush has no Qt and no main-thread queue its Python can post to. The hub's requests
arrive on the sidecar's server thread and run there one at a time, as the Photoshop
host's do (whether ZBrush accepts its commands from another thread is still to be
checked in a real ZBrush).

Python 3.9 syntax.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Optional

from tik_bridge.actions import SHELF_ACTIONS
from tik_bridge.handlers.zbrush import ZBrushHandler, command
from tik_bridge.hub_attach import HubAttach

__all__ = ["ATTACH", "MENU_ACTIONS", "call_in_main", "menu_action", "notify"]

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
)

#: The subpalette's buttons: (name, label, what HubAttach runs), from the one actions table.
MENU_ACTIONS = tuple((a.key, a.label, a.action) for a in SHELF_ACTIONS)


def notify(*_args) -> None:
    ATTACH.notify()


def menu_action(name: str):
    action = {n: run for n, _label, run in MENU_ACTIONS}[name]
    result = ATTACH.run_action(action)
    notify()
    return result
