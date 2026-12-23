"""What Katana's Tik Manager shelf runs (``tik_bridge.hub_attach``).

"Tik Manager" opens the hub attached to this Katana, owned by its main window; TM4's
"New Version" and "Publish Scene" open only the hub's New Version dialog or Publish
window for the open project, in front of it (``tik-hub --dialog``). TM4 loaded its Qt UI
into Katana (through a PyQt5 compatibility setting); here the hub is its own program.

The hub's requests arrive on the sidecar's server thread and the node graph may only be
changed on Katana's main thread, so they go through :class:`QtMainThread` (PyQt first:
Katana runs PyQt).

Python 3.9 syntax.
"""

from __future__ import annotations

from typing import Optional

from tik_bridge.handlers.katana import KatanaHandler, _qt
from tik_bridge.hub_attach import HubAttach
from tik_bridge.main_thread import QtMainThread

__all__ = ["ATTACH", "MAIN", "MENU_ACTIONS", "menu_action", "notify", "scene_replaced"]

MAIN = QtMainThread(("pyqt", "pyside"))


def _tell(message: str) -> None:
    _core, _gui, widgets = _qt()
    widgets.QMessageBox.information(KatanaHandler().main_window(), "Tik Manager", message)


def _flash(message: str) -> None:
    print("Tik Manager: " + message)


def _ask_notes(title: str, button: str) -> Optional[str]:
    """Notes from a dialog owned by Katana's window; None when cancelled."""
    _core, _gui, widgets = _qt()
    text, ok = widgets.QInputDialog.getText(KatanaHandler().main_window(), title, "Notes:")
    return str(text) if ok else None


class _Attach(HubAttach):
    def host(self):
        MAIN.install()  # on the main thread: the shelf's click
        return super().host()


ATTACH = _Attach(
    KatanaHandler,
    "Katana 6 or newer",
    call_in_main=MAIN.call,
    tell=_tell,
    flash=_flash,
    ask_notes=_ask_notes,
)

#: The shelf's actions: (name, label, what HubAttach runs).
MENU_ACTIONS = (
    ("show_hub", "Tik Manager", "open_hub"),
    ("new_version", "New Version", "increment_version"),
    ("publish", "Publish Scene", "publish"),
    ("send_to_review", "Send to Review", "send_to_review"),
)


def notify(*_args, **_kwargs) -> None:
    """Katana's scene callbacks call this: the project changed."""
    ATTACH.notify()


def scene_replaced(*_args, **_kwargs) -> None:
    """The open scene is another one (opened or new): drop the ingests held for the
    one before (``Session.scene_replaced``). The scene callbacks call this before
    :func:`notify`."""
    ATTACH.scene_replaced()


def menu_action(name: str):
    action = {n: run for n, _label, run in MENU_ACTIONS}[name]
    return ATTACH.run_action(action)
