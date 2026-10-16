"""Settings > Studio > Studio: the studio's identity, and Create studio here (TM5-121).

A studio is made only on purpose (decision 0013): picking a folder under User > General
never turns it into one. This page shows what the folder is: a studio (its name, short uid
and whether this person can change it), not a studio yet (with Create studio here), a
damaged studio store, or a folder that cannot be reached.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QWidget,
)

from tik_manager5_hub.api import HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.settings_dialog import _Page


def studio_state_text(status: dict[str, Any] | None) -> str:
    """One line for a studio's state, as the chip's tooltip and this page say it."""
    if not status:
        return "No studio: built-in settings"
    if not status.get("reachable"):
        return "Offline: the studio folder cannot be reached"
    if status.get("damaged"):
        return "Damaged: a studio store without its studio record"
    if not status.get("exists"):
        return "Not a studio yet"
    if not status.get("writable"):
        return "Online, read-only for you"
    return "Online"


class StudioPage(_Page):
    """The studio's name, uid and state, or Create studio here."""

    def __init__(self, dialog, status: dict[str, Any]):
        super().__init__(
            "Studio",
            "The studio every project of the studio shares: its settings, templates, people "
            "and roles. Its uid never changes, so projects stay bound to it wherever the "
            "folder is mounted.",
            status.get("folder", ""),
        )
        self.dialog = dialog
        self.status = status
        self.name_edit: QLineEdit | None = None
        self.create_button: QPushButton | None = None
        holder = QWidget()
        grid = QGridLayout(holder)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(14)
        grid.setColumnStretch(1, 1)
        state = QLabel(studio_state_text(status))
        set_role(state, "danger" if status.get("damaged") or not status.get("reachable") else "")
        if status.get("exists"):
            rows = [
                ("Name", QLabel(status.get("name", ""))),
                ("Studio id", QLabel(f"{status.get('short_uid', '')}   ({status.get('uid')})")),
                ("State", state),
            ]
        else:
            rows = [("State", state)]
        for row, (label, widget) in enumerate(rows):
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(widget, row, 1)
            if label == "Studio id":
                set_role(widget, "mono")
        self.add(holder)
        if status.get("reachable") and not status.get("exists") and not status.get("damaged"):
            hint = QLabel(
                "Make this folder a studio to share settings, templates, people and roles "
                "between projects. You become its owner."
            )
            hint.setWordWrap(True)
            set_role(hint, "muted")
            self.add(hint)
            line = QHBoxLayout()
            self.name_edit = QLineEdit()
            self.name_edit.setPlaceholderText("Studio name, such as Studio X")
            self.create_button = QPushButton("Create studio here")
            set_role(self.create_button, "primary")
            self.create_button.clicked.connect(self.create)
            line.addWidget(self.name_edit, 1)
            line.addWidget(self.create_button)
            row_holder = QWidget()
            row_holder.setLayout(line)
            line.setContentsMargins(0, 0, 0, 0)
            self.add(row_holder)
        if status.get("reachable") and not status.get("damaged"):
            self.import_button = QPushButton("Import a TM4 commons...")
            self.import_button.setToolTip(
                "Bring a Tik Manager 4 commons in: its settings, structures, users and their "
                "levels. TM4 projects locked to it then import bound to this studio."
            )
            self.import_button.clicked.connect(self.import_tm4)
            line = QHBoxLayout()
            line.setContentsMargins(0, 0, 0, 0)
            line.addWidget(self.import_button)
            line.addStretch(1)
            holder = QWidget()
            holder.setLayout(line)
            self.add(holder)
        self._add_known()
        self.finish()

    def _add_known(self) -> None:
        """The other studios this machine knows: switch the default with one click (TM4's
        recent commons, keyed by studio id rather than typed paths)."""
        try:
            known = self.dialog.api.raw("studio.known").get("studios", [])
        except HubError:
            known = []
        others = [k for k in known if k.get("uid") != self.status.get("uid") and k.get("folder")]
        if not others:
            return
        heading = QLabel("OTHER STUDIOS ON THIS MACHINE")
        set_role(heading, "section")
        self.add(heading)
        self.use_buttons: dict[str, QPushButton] = {}
        for entry in others:
            line = QHBoxLayout()
            line.setContentsMargins(0, 0, 0, 0)
            name = QLabel(f"{entry.get('name')}  ·  {entry['uid'].replace('-', '')[-6:]}")
            where = QLabel(entry["folder"])
            set_role(where, "muted")
            use = QPushButton("Use as default")
            use.setToolTip(
                "Your studio for personal and new projects. Projects bound to a "
                "studio always use their own."
            )
            use.clicked.connect(lambda _=False, f=entry["folder"]: self.use(f))
            line.addWidget(name)
            line.addWidget(where, 1)
            line.addWidget(use)
            holder = QWidget()
            holder.setLayout(line)
            self.add(holder)
            self.use_buttons[entry["uid"]] = use

    def use(self, folder: str) -> None:
        try:
            self.dialog.api.raw(
                "settings.set", scope="user", section="general", key="studio_folder", value=folder
            )
        except HubError as exc:
            self.dialog.show_problem(exc.message)
            return
        self.dialog.reload("studio/studio")

    def import_tm4(self, commons: str | None = None) -> bool:
        """Pick a TM4 commons, check the plan and the logins, import (TM5-126). Into this
        studio when the folder is one, else the commons folder becomes the studio."""
        from tik_manager5_hub.views.tm4_commons_dialog import ImportCommonsDialog

        if commons is None:
            commons = QFileDialog.getExistingDirectory(self, "The TM4 commons folder")
        if not commons:
            return False
        into = self.status.get("folder") if self.status.get("exists") else None
        try:
            dialog = ImportCommonsDialog(self.dialog.api, commons, into, self)
        except HubError as exc:
            self.dialog.show_problem(f"Could not read the commons: {exc.message}")
            return False
        self.last_import = dialog
        if not dialog.exec():
            return False
        self.dialog.reload("studio/studio")
        return True

    def create(self) -> bool:
        name = self.name_edit.text().strip() if self.name_edit is not None else ""
        if not name:
            self.dialog.show_problem("Give the studio a name first.")
            return False
        try:
            self.dialog.api.raw(
                "studio.init", folder=self.status["folder"], name=name, use_as_default=False
            )
        except HubError as exc:
            self.dialog.show_problem(f"Could not create the studio: {exc.message}")
            return False
        self.dialog.reload("studio/studio")
        return True
