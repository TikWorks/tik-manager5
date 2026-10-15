"""Scene Checks: what in the open scene differs from the project, before a save (TM5-153).

TM4 asked one modal question at a time, after the save, and only about fps and the frame
range. Here the DCC's ``dcc.check`` lists everything at once before the version is
claimed: each finding says what the scene has and what the project wants, with Fix when
the scene can be set from the project. A finding the project's checks mark ``block``
keeps Continue disabled until it is fixed; the others only warn.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from tik_manager5_hub.api import HubError
from tik_manager5_hub.theme import set_role

__all__ = ["PreflightDialog", "TITLES", "run_preflight"]

TITLES = {
    "fps": "Frame rate",
    "frame_range": "Frame range",
    "dcc_version": "DCC version",
    "work_dcc_version": "Saved in a newer version",
}


class PreflightDialog(QDialog):
    """The findings, a Fix per fixable one, Fix All, and Continue (or Close, when only
    checking). ``check()`` reads the findings again after every fix; ``fix(keys)`` sets
    the scene (``keys`` None: everything the project sets) and returns what it did."""

    def __init__(
        self,
        parent,
        findings: list[dict[str, Any]],
        check: Callable[[], list[dict[str, Any]]],
        fix: Callable[[list[str] | None], str],
        *,
        action: str = "Continue",
        subtitle: str = "",
    ):
        super().__init__(parent)
        self.setWindowTitle("Scene Checks")
        self.setModal(True)
        self.setMinimumWidth(560)
        self.check = check
        self.fix = fix
        self.findings: list[dict[str, Any]] = []
        self.only_checking = action == ""

        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 18)
        outer.setSpacing(10)
        heading = QLabel("Scene Checks")
        set_role(heading, "title")
        outer.addWidget(heading)
        self.subtitle = QLabel(subtitle or "The open scene differs from the project.")
        self.subtitle.setWordWrap(True)
        set_role(self.subtitle, "muted")
        outer.addWidget(self.subtitle)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(8)
        outer.addLayout(self.rows)
        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        outer.addWidget(self.problem)

        buttons = QHBoxLayout()
        self.fix_all = QPushButton("Apply Project Settings")
        set_role(self.fix_all, "ghost")
        self.fix_all.setToolTip("Set the scene's fps, frame range and resolution from the project")
        self.fix_all.clicked.connect(lambda: self._fix(None))
        buttons.addWidget(self.fix_all)
        buttons.addStretch(1)
        self.cancel_button = QPushButton("Close" if self.only_checking else "Cancel")
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)
        self.continue_button = QPushButton(action or "Continue")
        set_role(self.continue_button, "primary")
        self.continue_button.setDefault(True)
        self.continue_button.clicked.connect(self.accept)
        self.continue_button.setVisible(not self.only_checking)
        buttons.addWidget(self.continue_button)
        outer.addSpacing(6)
        outer.addLayout(buttons)
        self.show_findings(findings)

    def blocking(self) -> list[dict[str, Any]]:
        return [f for f in self.findings if f.get("blocking")]

    def show_findings(self, findings: list[dict[str, Any]]) -> None:
        self.findings = list(findings)
        while self.rows.count():
            item = self.rows.takeAt(0)
            widget = item.widget()
            if widget is not None:  # gone at once, not at the next event loop turn
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        if not self.findings:
            done = QLabel("The scene matches the project.")
            self.rows.addWidget(done)
        for finding in self.findings:
            self.rows.addWidget(self._row(finding))
        blocked = self.blocking()
        self.continue_button.setEnabled(not blocked)
        self.continue_button.setToolTip(
            "The project's checks block this until the scene is fixed." if blocked else ""
        )
        self.fix_all.setEnabled(any(f.get("fixable") for f in self.findings))

    def _row(self, finding: dict[str, Any]) -> QFrame:
        card = QFrame()
        set_role(card, "error" if finding.get("blocking") else "banner")
        row = QHBoxLayout(card)
        row.setContentsMargins(10, 8, 10, 8)
        row.setSpacing(10)
        text = QVBoxLayout()
        text.setSpacing(2)
        key = str(finding.get("key", ""))
        title = TITLES.get(key, key)
        if finding.get("blocking"):
            title += " · blocks"
        heading = QLabel(title.upper())
        set_role(heading, "section")
        text.addWidget(heading)
        message = QLabel(str(finding.get("message", "")))
        message.setWordWrap(True)
        text.addWidget(message)
        row.addLayout(text, 1)
        if finding.get("fixable"):
            button = QPushButton("Fix")
            button.setObjectName(f"fix_{key}")
            button.clicked.connect(lambda _=False, k=key: self._fix([k]))
            row.addWidget(button)
        return card

    def _fix(self, keys: list[str] | None) -> None:
        self.problem.hide()
        try:
            done = self.fix(keys)
            findings = self.check()
        except HubError as exc:
            self.problem.setText(str(exc))
            self.problem.show()
            return
        if done:
            self.subtitle.setText(done)
        self.show_findings(findings)
        if not findings and not self.only_checking:
            self.accept()


def run_preflight(
    window,
    action: str,
    record_id: str | None = None,
    *,
    button: str = "Continue",
    skip_fixable: bool = False,
) -> bool:
    """Check the open scene before ``action`` (``save``, ``increment``, ``ingest``,
    ``new_work``); True to go on. Nothing found goes on without a dialog; a check that
    cannot run never stops the artist (the DCC refuses a blocking save on its own).
    ``skip_fixable``: the action sets fps and ranges itself (Save New Work)."""
    params: dict[str, Any] = {"action": action}
    if record_id:
        params["record_id"] = record_id

    def check() -> list[dict[str, Any]]:
        found = window.api.call("dcc.check", **params)["findings"]
        return [f for f in found if not (skip_fixable and f.get("fixable"))]

    try:
        findings = check()
    except HubError:
        return True
    if not findings:
        return True

    def fix(keys: list[str] | None) -> str:
        fixed: dict[str, Any] = {}
        if record_id and action not in ("save", "increment"):
            fixed["record_id"] = record_id
        if keys is not None:
            fixed["keys"] = keys
        result = window.api.call("dcc.apply_project_settings", **fixed)
        if isinstance(result, dict) and result.get("ok") is False:
            raise HubError(str(result.get("message") or "Could not set the scene."))
        return str((result or {}).get("message") or "")

    dialog = PreflightDialog(window, findings, check, fix, action=button)
    return dialog.exec() == QDialog.DialogCode.Accepted
