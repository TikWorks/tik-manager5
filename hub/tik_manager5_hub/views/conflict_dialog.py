"""Resolve Conflict: keep one of the values two people wrote at the same time.

A conflict is a field (a name, a type, metadata, notes...) that two people changed without
seeing each other's change (docs/decisions/0003). The engine keeps both and shows one;
``conflicts.list`` says which and in plain words. Keeping a value writes it again as an
ordinary edit made with both in view, which settles the field for everyone; the other value
stays in the record's history.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.api import HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.dialogs import FormDialog

__all__ = ["CONFLICT_HINT", "ConflictChoice", "field_name", "resolve_conflicts", "summary_text"]

CONFLICT_HINT = "Right-click it and choose Resolve Conflict... to keep one value."

_FIELD_NAMES = {
    "label": "name",
    "subproject_type": "type",
    "deleted": "deleted state",
    "note": "notes",
    "tag": "tags",
}


def field_name(field: str) -> str:
    """What a field is called in the hub: label is "name", note is "notes"..."""
    if field.startswith("metadata."):
        return f"{field[len('metadata.') :]} (metadata)"
    return _FIELD_NAMES.get(field, field)


def summary_text(count: int) -> str:
    """The line under the tree: "" when there is nothing to decide."""
    if count == 0:
        return ""
    return "1 conflict needs a decision" if count == 1 else f"{count} conflicts need a decision"


def _first_upper(text: str) -> str:
    return text[:1].upper() + text[1:]


class ConflictChoice(QWidget):
    """One conflicted field: what happened, and a radio button per competing value. The
    value shown now starts picked: keeping it is the common choice."""

    def __init__(self, conflict: dict[str, Any], parent=None):
        super().__init__(parent)
        self.conflict = conflict
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        heading = QLabel(field_name(conflict["field"]).upper())
        set_role(heading, "section")
        layout.addWidget(heading)
        if conflict.get("text"):
            card = QFrame()
            set_role(card, "banner")
            inner = QVBoxLayout(card)
            inner.setContentsMargins(10, 6, 10, 6)
            text = QLabel(conflict["text"])
            text.setWordWrap(True)
            inner.addWidget(text)
            layout.addWidget(card)
        self.group = QButtonGroup(self)
        self.buttons: list[tuple[QRadioButton, dict[str, Any]]] = []
        shown_id = conflict.get("shown_id")
        for value in conflict.get("values", []):
            row = QHBoxLayout()
            row.setSpacing(8)
            button = QRadioButton(_first_upper(str(value.get("text", ""))))
            by = f"by {value.get('by', '')}"
            if value.get("host"):
                by += f" on {value['host']}"
            who = QLabel(by)
            set_role(who, "muted")
            row.addWidget(button)
            row.addWidget(who)
            if value.get("shown") or value.get("annotation_id") == shown_id:
                badge = QLabel("shown now")
                set_role(badge, "badge")
                row.addWidget(badge)
                button.setChecked(True)
            row.addStretch(1)
            self.group.addButton(button)
            self.buttons.append((button, value))
            layout.addLayout(row)
        if self.buttons and self.chosen() is None:
            self.buttons[0][0].setChecked(True)

    def chosen(self) -> dict[str, Any] | None:
        return next((value for button, value in self.buttons if button.isChecked()), None)

    def pick(self, annotation_id: str) -> None:
        for button, value in self.buttons:
            if value.get("annotation_id") == annotation_id:
                button.setChecked(True)


def resolve_conflicts(window, record_id: str, what: str) -> str | None:
    """Open Resolve Conflict for every conflicted field of ``record_id`` ("the subproject
    “SH0010”"). The conflicts are read again first: someone may have settled them meanwhile.
    The status line to show afterwards, or None when cancelled."""
    try:
        conflicts = window.api.call("conflicts.list", record_id=record_id)["conflicts"]
    except HubError as exc:
        window.fail(exc, "Could not read the conflicts")
        return None
    if not conflicts:
        return f"Nothing to resolve on {what}: someone settled it already"
    dialog = FormDialog(window, "Resolve Conflict", action="Keep")
    dialog.setMinimumWidth(560)
    dialog.add_hint(
        "explanation",
        f"Two people changed {what} at the same time, without seeing each other's change. "
        "Both changes are kept; the hub shows one. Pick the value to keep. The other stays "
        "in the history.",
    )
    choices = []
    for conflict in conflicts:
        choice = ConflictChoice(conflict)
        dialog.body.addSpacing(6)
        dialog.add_widget(choice)
        choices.append(choice)
    footer = dialog.add_hint(
        "footer",
        "Keeping a value is an ordinary edit made with both changes in view, so it settles "
        "the conflict for everyone.",
    )
    dialog.body.insertSpacing(dialog.body.indexOf(footer), 8)
    dialog.choices = choices

    def apply(_d) -> str:
        kept = []
        for choice in list(choices):
            value = choice.chosen()
            window.api.call(
                "conflicts.resolve",
                target_id=choice.conflict["target_id"],
                field=choice.conflict["field"],
                annotation_id=value["annotation_id"],
            )
            # Applied: a retry after a later refusal does not repeat it.
            choices.remove(choice)
            choice.setEnabled(False)
            kept.append(f"{value.get('text', '')} as the {field_name(choice.conflict['field'])}")
        return f"Kept {' and '.join(kept)} of {what}"

    dialog.validate = lambda _d: (
        "" if all(c.chosen() is not None for c in choices) else "Pick a value for each field."
    )
    dialog.apply = apply
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return dialog.result_value
