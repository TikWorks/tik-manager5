"""A DCC menu's Publish Scene and New Version: the hub's own dialog, without its window.

TM4's shelf buttons opened the publish window straight from the DCC; TM5's do the same
with the hub's dialogs (``tik-hub --dialog publish|increment``). The DCC starts a hub
process that attaches to it, shows only the Publish window (validators, extracts, notes)
or the New Version dialog (notes, file format, the "older version" warning) in front
of the DCC, and exits when the dialog closes. Nothing else of the hub is built: no tree,
no live updates.

:class:`SceneDialogs` is just enough of the main window for its ``publish_scene`` and
``increment_version`` (``actions.DccActions``) to run as they do there.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QWidget

from tik_manager5_hub.actions import DccActions
from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.owner import place_over, set_owner
from tik_manager5_hub.settings import HubSettings
from tik_manager5_hub.workers import Background

__all__ = ["DIALOGS", "SceneDialogs", "run_scene_dialog"]

#: ``--dialog`` values -> the main window's action they run.
DIALOGS = {"publish": "publish_scene", "increment": "increment_version"}


class _OwnDialogs(QObject):
    """Make the DCC's main window own every dialog the host opens (TM5-155), so each comes
    up in front of the DCC as the hub itself does. The owner is set once the dialog is
    shown: while showing it, Qt makes the dialog's Qt parent (the hidden host) its owner
    again (Maya 2027 on Windows)."""

    def __init__(self, host: QWidget, handle: int):
        super().__init__(host)
        self.host = host
        self.handle = handle
        self.owned: set[int] = set()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 (Qt)
        if (
            event.type() == QEvent.Type.Show
            and isinstance(watched, QDialog)
            and watched.parentWidget() is self.host
            and id(watched) not in self.owned
        ):
            self.owned.add(id(watched))
            # Over the DCC and on its monitor, not on the one under the mouse.
            place_over(watched, self.handle)
            QTimer.singleShot(0, lambda dialog=watched: self._own(dialog))
        return False

    def _own(self, dialog: QDialog) -> None:
        try:
            set_owner(dialog, self.handle)
            dialog.raise_()
            dialog.activateWindow()
        except RuntimeError:  # closed before it was owned
            pass


class SceneDialogs(QWidget, DccActions):
    """The never-shown parent of the dialogs: holds the api, the background runner and the
    DCC's scene state, and keeps what the dialog did in ``result``."""

    def __init__(
        self,
        api: HubApi,
        background: Background | None = None,
        settings: HubSettings | None = None,
    ):
        super().__init__()
        self.api = api
        self.background = background or Background()
        #: The person's own (hub.json): which tick boxes were on last time.
        self.settings = settings or HubSettings.load()
        self.live_updates = False
        self.result: dict[str, Any] | None = None
        self._dcc_state: dict[str, Any] | None = None

    def own_dialogs(self) -> bool:
        """Put the dialogs in front of the DCC; False when it gave no window to own them."""
        handle = (self.api.dcc or {}).get("window_handle")
        if not handle:
            return False
        app = QApplication.instance()
        if app is None:
            return False
        app.installEventFilter(_OwnDialogs(self, int(handle)))
        return True

    def refresh_dcc_state(self) -> None:
        try:
            self._dcc_state = self.ask_dcc("dcc.state", handle=self.api.handle)
        except HubError as exc:
            self.fail(exc, "The DCC stopped answering")

    def refresh_dcc_state_later(self, then=None) -> None:
        """Nothing shows the state here, and this process ends with its dialog."""

    def context(self) -> dict[str, Any] | None:
        """The open scene's work version, or None when it is none."""
        return (self.dcc_state or {}).get("context") or None

    def _after_scene_action(self, result: dict[str, Any], status: str) -> None:
        self.result = dict(result or {}, status=result.get("message") or status)

    def fail(self, exc: BaseException, doing: str = "") -> None:
        message = exc.message if isinstance(exc, HubError) else str(exc)
        QMessageBox.warning(self, "Tik Manager", f"{doing}: {message}" if doing else message)

    def set_status(self, text: str, *, error: bool = False) -> None:
        if error:
            QMessageBox.warning(self, "Tik Manager", text)

    def run(self, dialog: str) -> None:
        getattr(self, DIALOGS[dialog])()


def run_scene_dialog(
    api: HubApi, dialog: str, root: str | None, settings: HubSettings | None = None
) -> int | None:
    """``--dialog``: open ``root`` and show ``dialog`` for the DCC's open scene. 0 when it
    ran (or was cancelled), 1 when the project could not be opened, None when the scene is
    no work version of it: the full hub opens instead."""
    if not root:
        return None
    try:
        api.open_project(root)
    except HubError as exc:
        QMessageBox.warning(None, "Tik Manager", f"Could not open {root}: {exc.message}")
        return 1
    host = SceneDialogs(api, settings=settings)
    try:
        host.refresh_dcc_state()
        if host.context() is None:
            api.close_project()
            return None
        host.own_dialogs()
        host.run(dialog)
    finally:
        host.background.shutdown()
    api.close_project()
    return 0
