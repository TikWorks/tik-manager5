"""Settings > Studio > Studio: the studio's identity, and Create studio here (TM5-121).

A studio is made only on purpose (decision 0013): picking a folder under User > General
never turns it into one. This page shows what the folder is: a studio (its name, short uid
and whether this person can change it), not a studio yet (with Create studio here), a
damaged studio store, or a folder that cannot be reached. Below it, the projects the studio
accepted (right-click > Release..., and Take Back on one it released, TM5-190) and the other
studios this machine knows (right-click > Forget..., TM5-183).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from tik_manager5.engine.studios import release_effect
from tik_manager5_hub.api import HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.dialogs import confirm
from tik_manager5_hub.views.settings_dialog import _Page

#: The Projects list shows this many rows before it scrolls.
PROJECT_ROWS = 6


def studio_state_text(status: dict[str, Any] | None) -> str:
    """One line for a studio's state, as the chip's tooltip and this page say it."""
    from tik_manager5_hub.status import _studio_state_text

    return _studio_state_text(status)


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
            self.import_button.clicked.connect(lambda: self.import_tm4())
            line = QHBoxLayout()
            line.setContentsMargins(0, 0, 0, 0)
            line.addWidget(self.import_button)
            line.addStretch(1)
            holder = QWidget()
            holder.setLayout(line)
            self.add(holder)
        self._add_projects()
        self._add_known()
        self.finish()

    # -- the projects it accepted --------------------------------------------------------

    def _add_projects(self) -> None:
        """The projects the studio accepted: hidden until they are read (off the UI thread,
        when the page is first shown) and while there are none."""
        self.projects_heading = QLabel("Projects")
        set_role(self.projects_heading, "section")
        self.projects = QTreeWidget()
        self.projects.setColumnCount(2)
        self.projects.setHeaderHidden(True)
        self.projects.setRootIsDecorated(False)
        self.projects.setIndentation(0)
        self.projects.setUniformRowHeights(True)
        self.projects.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.projects.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.projects.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.projects.customContextMenuRequested.connect(self._project_menu)
        self.projects_heading.hide()
        self.projects.hide()
        #: Why this person may not release a project; "" when they may.
        self.release_refusal = ""
        self.add(self.projects_heading)
        self.add(self.projects)
        if self.status.get("exists"):
            self.fill_later = self._load_projects

    def _load_projects(self) -> None:
        api, folder = self.dialog.api, self.status["folder"]

        def read():
            return api.raw("studio.projects", folder=folder)

        background = getattr(self.dialog, "background", None)
        if background is not None:
            background.run(read, self._show_projects)  # an unreadable studio lists nothing
            return
        try:
            self._show_projects(read())
        except HubError:
            pass

    def _show_projects(self, answer: dict[str, Any]) -> None:
        self.release_refusal = "" if answer["can_release"] else answer["reason"]
        self.projects.clear()
        muted = self.palette().placeholderText()
        released = [{**p, "released": True} for p in answer["released"]]
        for project in answer["projects"] + released:
            gone = project.get("released", False)
            item = QTreeWidgetItem([project["name"], "Released" if gone else project["folder"]])
            item.setData(0, Qt.ItemDataRole.UserRole, project)
            if gone:
                item.setForeground(0, muted)
            item.setForeground(1, muted)
            item.setToolTip(1, project["folder"])
            self.projects.addTopLevelItem(item)
        count = self.projects.topLevelItemCount()
        self.projects_heading.setVisible(count > 0)
        self.projects.setVisible(count > 0)
        if count:
            row = max(self.projects.sizeHintForRow(0), 1)
            self.projects.setFixedHeight(row * min(count, PROJECT_ROWS) + 4)

    def project_menu(self, project: dict[str, Any]) -> QMenu:
        menu = QMenu(self)
        if project.get("released"):
            release = menu.addAction("Take Back", lambda: self.take_back(project))
        else:
            release = menu.addAction("Release...", lambda: self.release(project))
        if self.release_refusal:
            release.setEnabled(False)
            release.setToolTip(self.release_refusal)
            menu.setToolTipsVisible(True)
        return menu

    def _project_menu(self, at: QPoint) -> None:
        item = self.projects.itemAt(at)
        if item is not None:
            menu = self.project_menu(item.data(0, Qt.ItemDataRole.UserRole))
            menu.exec(self.projects.viewport().mapToGlobal(at))

    def release(self, project: dict[str, Any]) -> bool:
        studio = self.status.get("name", "")
        if not confirm(
            self,
            "Release project",
            f"Release {project['name']} from {studio}?",
            release_effect(project["name"], studio),
            action="Release",
            danger=True,
            apply=lambda _f: self.dialog.api.raw(
                "studio.release", folder=self.status["folder"], project_id=project["id"]
            ),
        ):
            return False
        self.dialog.reload("studio/studio")
        return True

    def take_back(self, project: dict[str, Any]) -> None:
        """Undo a release. No question first: it only puts the studio's roles back."""
        try:
            self.dialog.api.raw(
                "studio.take_back", folder=self.status["folder"], project_id=project["id"]
            )
        except HubError as exc:
            self.dialog.show_problem(exc.message)
            return
        self.dialog.reload("studio/studio")

    # -- the other studios of this machine -----------------------------------------------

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
        heading = QLabel("Other studios on this machine")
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
            holder.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            holder.customContextMenuRequested.connect(
                lambda at, h=holder, e=entry: self.known_menu(e).exec(h.mapToGlobal(at))
            )
            self.add(holder)
            self.use_buttons[entry["uid"]] = use

    def known_menu(self, entry: dict[str, Any]) -> QMenu:
        menu = QMenu(self)
        forget = menu.addAction("Forget...", lambda: self.forget(entry))
        if entry.get("default"):
            forget.setEnabled(False)
            forget.setToolTip(
                "This is your studio folder. Pick another one in User > General first."
            )
            menu.setToolTipsVisible(True)
        return menu

    def forget(self, entry: dict[str, Any]) -> bool:
        if not confirm(
            self,
            "Forget studio",
            f"Forget {entry.get('name')} on this machine?",
            "It only leaves this list. Nothing in the studio folder is touched. Opening one "
            "of its projects lists it again.",
            action="Forget",
            apply=lambda _f: self.dialog.api.raw("studio.forget", uid=entry["uid"]),
        ):
            return False
        self.dialog.reload("studio/studio")
        return True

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
