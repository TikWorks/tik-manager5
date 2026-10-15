"""The hub's dialogs: one form dialog that every create, rename, save and notes action uses.

``FormDialog`` lays out labelled fields, checks them as the artist types (``validate``
returns the problem, or "" when the form can be applied), and runs ``apply`` when the main
button is pressed. A failure (a name already taken, the DCC refusing) is shown inside the
dialog, which stays open so nothing typed is lost.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.api import HubError
from tik_manager5_hub.theme import set_role

__all__ = ["FormDialog", "confirm"]


class FormDialog(QDialog):
    #: A problem was shown (``apply`` failed, or the DCC refused).
    problem_shown = Signal(str)

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        subtitle: str = "",
        *,
        action: str = "OK",
        danger: bool = False,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(460)
        self.fields: dict[str, QWidget] = {}
        self.validate: Callable[[FormDialog], str] | None = None
        self.apply: Callable[[FormDialog], Any] | None = None
        self.result_value: Any = None
        #: With a ``Background``, ``apply`` runs on a worker thread (a DCC saving or
        #: publishing) while the dialog shows ``busy_text``.
        self.background = None
        self.busy_text = "Working..."

        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 18)
        outer.setSpacing(10)
        heading = QLabel(title)
        set_role(heading, "title")
        outer.addWidget(heading)
        if subtitle:
            sub = QLabel(subtitle)
            sub.setWordWrap(True)
            set_role(sub, "muted")
            outer.addWidget(sub)
        self.body = QVBoxLayout()
        self.body.setSpacing(6)
        outer.addLayout(self.body)

        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        outer.addWidget(self.problem)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)
        self.ok_button = QPushButton(action)
        set_role(self.ok_button, "danger" if danger else "primary")
        self.ok_button.setDefault(True)
        self.ok_button.clicked.connect(self._on_ok)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.ok_button)
        outer.addSpacing(6)
        outer.addLayout(buttons)
        self._buttons = buttons
        #: The ``add_choice_button`` key that closed the dialog; None for the main button.
        self.choice: str | None = None

    def add_choice_button(self, key: str, label: str, *, danger: bool = False) -> QPushButton:
        """Another way to close the dialog, left of Cancel: it accepts without ``apply``
        and sets ``choice`` to ``key`` (Discard and Load beside Increment, then Load)."""
        button = QPushButton(label)
        button.setObjectName(f"choice_{key}")
        set_role(button, "danger" if danger else "ghost")

        def chosen() -> None:
            self.choice = key
            self.accept()

        button.clicked.connect(chosen)
        self._buttons.insertWidget(self._buttons.indexOf(self.cancel_button), button)
        return button

    # -- fields --------------------------------------------------------------------------

    def _label(self, text: str) -> None:
        label = QLabel(text.upper())
        set_role(label, "section")
        self.body.addSpacing(4)
        self.body.addWidget(label)

    def add_hint(self, key: str, text: str = "") -> QLabel:
        hint = QLabel(text)
        hint.setWordWrap(True)
        set_role(hint, "muted")
        self.fields[key] = hint
        self.body.addWidget(hint)
        return hint

    def add_text(self, key: str, label: str, value: str = "", placeholder: str = "") -> QLineEdit:
        self._label(label)
        edit = QLineEdit(value)
        edit.setPlaceholderText(placeholder)
        edit.textChanged.connect(self.recheck)
        self.fields[key] = edit
        self.body.addWidget(edit)
        return edit

    def add_notes(self, key: str, label: str, value: str = "", placeholder: str = ""):
        self._label(label)
        edit = QPlainTextEdit(value)
        edit.setPlaceholderText(placeholder)
        edit.setFixedHeight(96)
        edit.setTabChangesFocus(True)
        edit.textChanged.connect(self.recheck)
        self.fields[key] = edit
        self.body.addWidget(edit)
        return edit

    def add_choice(
        self,
        key: str,
        label: str,
        choices: Sequence[tuple[str, Any]],
        current: Any = None,
        *,
        editable: bool = False,
    ) -> QComboBox:
        self._label(label)
        combo = QComboBox()
        combo.setEditable(editable)
        for text, data in choices:
            combo.addItem(text, data)
        if current is not None:
            index = combo.findData(current)
            if index >= 0:
                combo.setCurrentIndex(index)
            elif editable:
                combo.setEditText(str(current))
        combo.currentIndexChanged.connect(self.recheck)
        combo.editTextChanged.connect(self.recheck)
        self.fields[key] = combo
        self.body.addWidget(combo)
        return combo

    def add_check(self, key: str, text: str, checked: bool = False) -> QCheckBox:
        box = QCheckBox(text)
        box.setChecked(checked)
        box.toggled.connect(self.recheck)
        self.fields[key] = box
        self.body.addWidget(box)
        return box

    def add_file(
        self, key: str, label: str, caption: str = "Choose a file", *, folders: bool = False
    ) -> QLineEdit:
        """A path field with Browse... (and Folder... when ``folders``)."""
        self._label(label)
        row = QHBoxLayout()
        edit = QLineEdit()
        edit.textChanged.connect(self.recheck)
        browse = QPushButton("File..." if folders else "Browse...")

        def pick():
            path, _ = QFileDialog.getOpenFileName(self, caption, edit.text())
            if path:
                edit.setText(path)

        browse.clicked.connect(pick)
        row.addWidget(edit, 1)
        row.addWidget(browse)
        if folders:
            folder = QPushButton("Folder...")

            def pick_folder():
                path = QFileDialog.getExistingDirectory(self, "Choose a folder", edit.text())
                if path:
                    edit.setText(path)

            folder.clicked.connect(pick_folder)
            row.addWidget(folder)
        self.fields[key] = edit
        self.body.addLayout(row)
        return edit

    def add_widget(self, widget: QWidget) -> None:
        self.body.addWidget(widget)

    def value(self, key: str) -> Any:
        widget = self.fields[key]
        if isinstance(widget, QLineEdit):
            return widget.text()
        if isinstance(widget, QPlainTextEdit):
            return widget.toPlainText()
        if isinstance(widget, QComboBox):
            if widget.isEditable():
                text = widget.currentText()
                index = widget.findText(text)
                return widget.itemData(index) if index >= 0 else text
            return widget.currentData()
        if isinstance(widget, QCheckBox):
            return widget.isChecked()
        if isinstance(widget, QLabel):
            return widget.text()
        raise KeyError(key)

    # -- run -----------------------------------------------------------------------------

    def recheck(self, *_args) -> None:
        problem = self.validate(self) if self.validate else ""
        self.ok_button.setEnabled(not problem)
        self.ok_button.setToolTip(problem)

    def show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))
        if text:
            self.problem_shown.emit(text)

    def _on_ok(self) -> None:
        self.recheck()
        if not self.ok_button.isEnabled():
            return
        if self.apply is None:
            self.accept()
            return
        self.ok_button.setEnabled(False)
        if self.background is not None:
            self._apply_in_background()
            return
        self.setCursor(Qt.CursorShape.WaitCursor)
        try:
            self.result_value = self.apply(self)
        except HubError as exc:
            self.show_problem(exc.message)
            self.ok_button.setEnabled(True)
            return
        finally:
            self.unsetCursor()
        self.accept()

    def _apply_in_background(self) -> None:
        label = self.ok_button.text()
        self.ok_button.setText(self.busy_text)
        self.cancel_button.setEnabled(False)
        for widget in self.fields.values():
            widget.setEnabled(False)
        self.show_problem("")
        apply = self.apply
        # Widgets belong to the UI thread: the worker reads a copy of the values.
        snapshot = _Values({key: self.value(key) for key in self.fields})

        def done(result):
            self.result_value = result
            self.accept()

        def failed(exc):
            self.ok_button.setText(label)
            self.cancel_button.setEnabled(True)
            for widget in self.fields.values():
                widget.setEnabled(True)
            self.show_problem(exc.message if isinstance(exc, HubError) else str(exc))
            self.recheck()

        self.background.run(lambda: apply(snapshot), done, failed)

    def reject(self) -> None:
        if self.cancel_button.isEnabled():
            super().reject()

    def exec(self) -> int:  # noqa: A003 - Qt's name
        self.recheck()
        first = next(
            (w for w in self.fields.values() if isinstance(w, (QLineEdit, QPlainTextEdit))),
            None,
        )
        if first is not None:
            first.setFocus()
        return super().exec()


class _Values:
    """The values of a ``FormDialog``'s fields, read on the UI thread."""

    def __init__(self, values: dict[str, Any]):
        self._values = values

    def value(self, key: str) -> Any:
        return self._values[key]


def confirm(
    parent: QWidget | None,
    title: str,
    question: str,
    detail: str = "",
    *,
    action: str = "OK",
    danger: bool = False,
    apply: Callable[[FormDialog], Any] | None = None,
) -> bool:
    """Ask a yes/no question; with ``apply`` the action runs inside the dialog."""
    dialog = FormDialog(parent, title, question, action=action, danger=danger)
    if detail:
        card = QFrame()
        set_role(card, "card")
        lay = QVBoxLayout(card)
        text = QLabel(detail)
        text.setWordWrap(True)
        lay.addWidget(text)
        dialog.add_widget(card)
    dialog.apply = apply
    return dialog.exec() == QDialog.DialogCode.Accepted
