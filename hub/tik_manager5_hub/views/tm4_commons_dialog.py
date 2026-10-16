"""Import a TM4 commons as a studio (TM5-126): the plan first, logins confirmed by hand.

``studio.import_tm4`` with ``dry_run`` gives the plan: every TM4 user with the role their
TM4 level becomes and a proposed login. The admin confirms or corrects each login (an
empty one binds nothing: the person signs in later and is bound on the People page), then
Import writes the studio. TM4's four seeded accounts arrive deactivated and take no login.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.theme import set_role

__all__ = ["ImportCommonsDialog", "plan_summary"]

COLUMNS = ["TM4 user", "Role (TM4 level)", "Login", "Note"]


def plan_summary(plan: dict[str, Any]) -> str:
    """``3 people, 2 settings, templates: film, 1 plugin to approve``."""
    people = len(plan.get("people") or [])
    settings = len(plan.get("settings") or [])
    parts = [f"{people} {'person' if people == 1 else 'people'}"]
    parts.append(f"{settings} setting{'s' * (settings != 1)}")
    templates = plan.get("templates") or []
    if templates:
        parts.append(f"templates: {', '.join(templates)}")
    plugins = plan.get("plugins") or []
    if plugins:
        parts.append(f"{len(plugins)} plugin{'s' * (len(plugins) != 1)} to approve")
    return ", ".join(parts)


class ImportCommonsDialog(QDialog):
    def __init__(
        self,
        api: HubApi,
        commons: str,
        into: str | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.api = api
        self.commons = commons
        self.into = into
        self.result_: dict[str, Any] | None = None
        self.setWindowTitle("Import a TM4 commons")
        self.resize(760, 440)
        self.plan: dict[str, Any] = api.raw("studio.import_tm4", commons=commons, dry_run=True)
        outer = QVBoxLayout(self)
        title = QLabel(f"Import {self.plan.get('name') or commons} as a studio")
        set_role(title, "title")
        outer.addWidget(title)
        where = into or commons
        hint = QLabel(
            f"{plan_summary(self.plan)}. Into {where}. Passwords are never read. Check each "
            "login: it is what lets that person in. Leave one empty to bind it later on the "
            "People page."
        )
        hint.setWordWrap(True)
        set_role(hint, "muted")
        outer.addWidget(hint)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().hide()
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.logins: dict[str, QLineEdit] = {}
        for person in self.plan.get("people") or []:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(person["name"]))
            role = f"{str(person['role']).title()} ({person.get('level')})"
            self.table.setItem(row, 1, QTableWidgetItem(role))
            if person.get("seeded"):
                self.table.setItem(row, 2, QTableWidgetItem("none"))
                note = "TM4's seeded account: arrives deactivated"
            else:
                edit = QLineEdit(person.get("login") or "")
                edit.setPlaceholderText("no login yet")
                self.table.setCellWidget(row, 2, edit)
                self.logins[person["tm4_name"]] = edit
                note = person.get("email") or ""
            self.table.setItem(row, 3, QTableWidgetItem(note))
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(
            len(COLUMNS) - 1, QHeaderView.ResizeMode.Stretch
        )
        outer.addWidget(self.table, 1)
        notes = self.plan.get("notes") or []
        if notes:
            noted = QLabel("\n".join(f"• {n}" for n in notes))
            noted.setWordWrap(True)
            set_role(noted, "muted")
            outer.addWidget(noted)
        self.problem = QLabel("")
        set_role(self.problem, "danger")
        self.problem.hide()
        outer.addWidget(self.problem)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.import_button = buttons.addButton("Import", QDialogButtonBox.ButtonRole.AcceptRole)
        set_role(self.import_button, "primary")
        buttons.accepted.connect(self.run)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

    def confirmed_logins(self) -> dict[str, str]:
        return {name: edit.text().strip() for name, edit in self.logins.items()}

    def run(self) -> bool:
        try:
            self.result_ = self.api.raw(
                "studio.import_tm4",
                commons=self.commons,
                into=self.into,
                logins=self.confirmed_logins(),
            )
        except HubError as exc:
            self.problem.setText(f"Could not import: {exc.message}")
            self.problem.show()
            return False
        self.accept()
        return True
