"""What Substance 3D Painter's Tik Manager menu runs (``tik_bridge.hub_attach``).

"Tik Manager" opens the hub attached to this Substance Painter, owned by its main
window; TM4's "New Version" and "Publish Scene" open only the hub's New Version dialog
or Publish window for the open project, in front of it (``tik-hub --dialog``). TM4
loaded its whole Qt UI into Substance Painter; here the hub is its own program.

``substance_painter`` may only be used on the main thread, and the hub's requests arrive
on the sidecar's server thread, so they go through :class:`QtMainThread`.

Python 3.9 syntax.
"""

from __future__ import annotations

from typing import Optional

from tik_bridge.handlers.substance import SubstanceHandler
from tik_bridge.hub_attach import HubAttach
from tik_bridge.main_thread import QtMainThread

__all__ = ["ATTACH", "MAIN", "MENU_ACTIONS", "menu_action", "notify", "scene_replaced"]

MAIN = QtMainThread()


def _tell(message: str) -> None:
    from tik_bridge import qt

    qt.QtWidgets.QMessageBox.information(SubstanceHandler().main_window(), "Tik Manager", message)


def _flash(message: str) -> None:
    import substance_painter

    substance_painter.logging.info("Tik Manager: " + message)


def _ask_notes(title: str, button: str) -> Optional[str]:
    """Notes from a dialog owned by Substance Painter's window; None when cancelled."""
    from tik_bridge import qt

    text, ok = qt.QtWidgets.QInputDialog.getText(SubstanceHandler().main_window(), title, "Notes:")
    return str(text) if ok else None


class _Attach(HubAttach):
    def host(self):
        MAIN.install()  # on the main thread: the menu's click
        return super().host()


ATTACH = _Attach(
    SubstanceHandler,
    "a Substance 3D Painter whose Python is 3.9 or newer",
    call_in_main=MAIN.call,
    tell=_tell,
    flash=_flash,
    ask_notes=_ask_notes,
)

#: The menu's actions: (name, label, what HubAttach runs).
MENU_ACTIONS = (
    ("show_hub", "Tik Manager", "open_hub"),
    ("new_version", "New Version", "increment_version"),
    ("publish", "Publish Scene", "publish"),
    ("send_to_review", "Send to Review", "send_to_review"),
)


def notify(*_args) -> None:
    """Substance Painter's project events call this: the project changed."""
    ATTACH.notify()


def scene_replaced(*_args) -> None:
    """The open scene is another one (opened or new): drop the ingests held for the
    one before (``Session.scene_replaced``). The scene callbacks call this before
    :func:`notify`."""
    ATTACH.scene_replaced()


def menu_action(name: str):
    action = {n: run for n, _label, run in MENU_ACTIONS}[name]
    return ATTACH.run_action(action)
