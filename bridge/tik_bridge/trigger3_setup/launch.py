"""The hub attached to Trigger (``tik_bridge.hub_attach``): Trigger's File > Tik Manager
opens it, owned by Maya's window, with Trigger's own handler, so the hub's Save New Work,
New Version, Publish and Load act on the Trigger session, not on the Maya scene.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from typing import Optional

from tik_bridge.handlers.trigger3 import Trigger3Handler, default_host
from tik_bridge.hub_attach import HubAttach
from tik_bridge.main_thread import QtMainThread

__all__ = ["ATTACH", "MAIN"]

MAIN = QtMainThread()


def _tell(message: str) -> None:
    try:
        default_host().feedback.pop_error("Tik Manager", message, "")
    except Exception:  # no Trigger window: say it in the script editor
        print("Tik Manager: " + message)


def _flash(message: str) -> None:
    print("Tik Manager: " + message)


def _ask_notes(title: str, button: str) -> Optional[str]:
    from tik_bridge import qt

    text, ok = qt.QtWidgets.QInputDialog.getText(None, title, "Notes:")
    return str(text) if ok else None


class _Attach(HubAttach):
    def host(self):
        MAIN.install()  # on the main thread: Trigger's menu click
        return super().host()


ATTACH = _Attach(
    Trigger3Handler,
    "Maya 2023 or newer with Trigger 3",
    call_in_main=MAIN.call,
    tell=_tell,
    flash=_flash,
    ask_notes=_ask_notes,
)
