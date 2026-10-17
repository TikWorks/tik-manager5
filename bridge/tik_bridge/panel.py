"""The in-DCC panel: five buttons, a notes field and the current context. Thin over ``session``.

Python 3.9 syntax. Qt comes from ``tik_bridge.qt``; building a ``TikPanel``
without PySide raises ``QtUnavailable``, importing this module does not.
"""

from __future__ import annotations

from typing import Optional

from tik_bridge import qt
from tik_bridge.session import ActionResult, Session

__all__ = ["TikPanel", "PANEL_OBJECT_NAME", "BUTTONS"]

PANEL_OBJECT_NAME = "TikManager5Panel"

#: (action, button label, tooltip), in panel order. Labels are Tik Manager 4's.
BUTTONS = (
    (
        "save",
        "Save",
        "Save over the open work version (increments the version if the engine says it must).",
    ),
    ("increment_version", "Increment Version", "Save the next work version of this work."),
    ("new_work", "Save New Work", "Start a new work in a category from this scene."),
    ("publish", "Publish Scene", "Validate, extract and publish the open work version."),
    (
        "send",
        "Send to Studio",
        "Send the open work version from this machine to the project folder, verified.",
    ),
    ("open_hub", "Hub", "Open the Tik Manager hub."),
)

_OK_STYLE = "color: #7fbf7f;"
_WARN_STYLE = "color: #e0b050; font-weight: bold;"
_ERROR_STYLE = "color: #e07070;"

_Base = qt.QtWidgets.QWidget if qt.available() else object


class TikPanel(_Base):  # type: ignore[misc, valid-type]
    """The five-action panel. ``session`` does the work; this only shows it."""

    def __init__(self, session: Session, parent=None):
        qt.require()
        super().__init__(parent)
        self.session = session
        self.setObjectName(PANEL_OBJECT_NAME)
        self.setWindowTitle("Tik Manager")
        widgets = qt.QtWidgets

        layout = widgets.QVBoxLayout(self)
        self.chip_label = widgets.QLabel()
        self.chip_label.setObjectName("tikChip")
        self.chip_label.setToolTip("Who acts and which studio applies")
        layout.addWidget(self.chip_label)
        self.context_label = widgets.QLabel()
        self.context_label.setObjectName("tikContext")
        font = self.context_label.font()
        font.setBold(True)
        self.context_label.setFont(font)
        layout.addWidget(self.context_label)

        self.notes = widgets.QPlainTextEdit()
        self.notes.setPlaceholderText("Notes for this work version or publish version")
        self.notes.setMaximumHeight(70)
        layout.addWidget(self.notes)

        row = widgets.QHBoxLayout()
        self.buttons = {}
        for action, label, tip in BUTTONS:
            button = widgets.QPushButton(label)
            button.setObjectName("tik_" + action)
            button.setToolTip(tip)
            button.clicked.connect(lambda _checked=False, a=action: self.run(a))
            row.addWidget(button)
            self.buttons[action] = button
        layout.addLayout(row)

        self.status = widgets.QLabel()
        self.status.setObjectName("tikStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.last_result: Optional[ActionResult] = None
        self.refresh()
        # A save or publish made anywhere in this DCC (the hub, a script) refreshes the
        # panel through the engine's post-save and post-publish hooks (TM5-170).
        hooks = getattr(getattr(session, "engine", None), "hooks", None)
        self._hook_listener = None
        if hooks is not None and hasattr(hooks, "listen"):
            self._hook_listener = hooks.listen(lambda _event: self.refresh())

        # Presence: keep "I have this open" fresh and the "also open by" label current.
        self.heartbeat_timer = qt.QtCore.QTimer(self)
        self.heartbeat_timer.setInterval(int(session.heartbeat_interval * 1000))
        self.heartbeat_timer.timeout.connect(self.heartbeat)
        self.heartbeat_timer.start()

    # -- behaviour -------------------------------------------------------------------

    def refresh(self) -> None:
        self.chip_label.setText(self.session.chip_text())
        unsent = False
        try:
            ctx = self.session.context()
        except Exception as exc:  # a broken project should still show the panel
            self.context_label.setText("Project unavailable")
            self.context_label.setToolTip(str(exc))
            return
        if ctx is None:
            self.context_label.setText(self.session.context_label())
            self.context_label.setToolTip("")
        else:
            state = self.session.local_state() or {}
            unsent = bool(state.get("unsent")) and state.get("where") == "local"
            # Local work (decision 0014): say plainly that it is only on this machine.
            suffix = "  ·  on this machine (not sent)" if unsent else ""
            self.context_label.setText(ctx.label + suffix)
            self.context_label.setToolTip(ctx.long_label)
        has_context = ctx is not None
        self.buttons["send"].setVisible(has_context and unsent)
        self.buttons["save"].setEnabled(has_context)
        self.buttons["increment_version"].setEnabled(has_context)
        self.buttons["publish"].setEnabled(has_context)

    def heartbeat(self) -> None:
        """Timer tick: refresh this user's presence note, then the context label."""
        self.session.heartbeat()
        self.refresh()

    def closeEvent(self, event):  # noqa: N802 - Qt override
        self.heartbeat_timer.stop()
        hooks = getattr(getattr(self.session, "engine", None), "hooks", None)
        if self._hook_listener is not None and hooks is not None:
            hooks.unlisten(self._hook_listener)
        self.session.close()
        super().closeEvent(event)

    def notes_text(self) -> str:
        return self.notes.toPlainText().strip()

    def run(self, action: str) -> Optional[ActionResult]:
        notes = self.notes_text()
        if action == "save":
            result = self.session.save(notes)
        elif action == "increment_version":
            result = self.session.increment_version(notes)
        elif action == "publish":
            result = self.session.publish(notes)
        elif action == "send":
            result = self.session.send_to_studio()
        elif action == "open_hub":
            result = self.session.open_hub()
        elif action == "new_work":
            picked = self.ask_new_work()
            if picked is None:
                return None
            category_id, name = picked
            result = self.session.new_work(category_id, name, notes)
        else:
            raise ValueError("unknown panel action %r" % action)
        self.show_result(result)
        return result

    def ask_new_work(self):
        """Ask for a category and a work name. Returns ``(category_id, name)`` or None."""
        widgets = qt.QtWidgets
        categories = self.session.categories()
        if not categories:
            self.show_message("No categories yet. Add a task with: tik create task", _ERROR_STYLE)
            return None
        labels = [c.label for c in categories]
        label, ok = widgets.QInputDialog.getItem(
            self, "Save New Work", "Category:", labels, 0, False
        )
        if not ok:
            return None
        name, ok = widgets.QInputDialog.getText(self, "Save New Work", "Name:", text="main")
        if not ok:
            return None
        return categories[labels.index(label)].category_id, name.strip()

    def show_result(self, result: ActionResult) -> None:
        self.last_result = result
        if not result.ok:
            style = _ERROR_STYLE
        elif result.fell_back:
            style = _WARN_STYLE  # Save became Increment Version: the artist must notice
        else:
            style = _OK_STYLE
        text = result.message
        if result.details:
            text += "\n" + "\n".join(result.details)
        self.show_message(text, style)
        if result.ok and result.action != "open_hub":
            self.notes.clear()
        self.refresh()

    def show_message(self, text: str, style: str = "") -> None:
        self.status.setStyleSheet(style)
        self.status.setText(text)
