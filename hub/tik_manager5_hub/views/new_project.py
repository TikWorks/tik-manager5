"""New Project, Save as Template and Import TM4 Project.

New Project makes a project folder from one of TM4's structure templates (Empty, Simple,
Asset, Asset-Shot, Asset-Sequence) or a studio's or the user's own, and sets TM4's project
settings as project metadata. The folder is checked as the name is typed. Import TM4 Project
previews what a TM4 project folder would bring over (and every problem found) before the
import runs; the import itself runs in the sidecar and is polled here.
"""

from __future__ import annotations

import os
from typing import Any

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.api import HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.dialogs import FormDialog

__all__ = ["ImportTM4Dialog", "NewProjectDialog", "save_as_template"]

#: TM4's project settings New Project asks for, as (metadata key, label, placeholder).
PROJECT_SETTINGS = (
    ("fps", "Frame rate", "25"),
    ("resolution", "Resolution", "1920x1080"),
    ("start_frame", "Start frame", "1001"),
    ("end_frame", "End frame", "1100"),
)

#: How a TM5 record kind reads in the import preview.
KIND_WORDS = {
    "subproject": ("subproject", "Subprojects"),
    "task": ("task", "Tasks"),
    "category": ("category", "Categories"),
    "work": ("work", "Works"),
    "work_version": ("work version", "Work versions"),
    "publish": ("publish", "Publishes"),
    "publish_version": ("publish version", "Publish versions"),
    "principal": ("person", "People"),
}


def _section(text: str) -> QLabel:
    label = QLabel(text)
    set_role(label, "section")
    return label


def _muted(text: str = "", wrap: bool = True) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(wrap)
    set_role(label, "muted")
    return label


def _counted(count: int, kind: str) -> str:
    one, many = KIND_WORDS.get(kind, (kind, kind + "s"))
    return f"{count} {one if count == 1 else many.lower()}"


class _Dialog(QDialog):
    """The shared frame: a title, a body and Cancel / main button, with a problem line."""

    def __init__(self, parent, title: str, action: str):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 18)
        outer.setSpacing(8)
        heading = QLabel(title)
        set_role(heading, "title")
        outer.addWidget(heading)
        self.body = QVBoxLayout()
        self.body.setSpacing(6)
        outer.addLayout(self.body, 1)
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
        set_role(self.ok_button, "primary")
        self.ok_button.setDefault(True)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.ok_button)
        outer.addSpacing(4)
        outer.addLayout(buttons)

    def show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))


# New Project -------------------------------------------------------------------------------
class NewProjectDialog(_Dialog):
    """``created`` holds ``project.create``'s answer after Create Project."""

    def __init__(
        self, api, parent_folder: str = "", parent=None, background=None, adopt_folder: str = ""
    ):
        title = "Make This Folder a Project" if adopt_folder else "New Project"
        super().__init__(parent, title, "Create Project")
        self.api = api
        #: Set Project's "Make This Folder a Project" (TM5-158): this existing folder
        #: becomes the project, its files staying where they are.
        self.adopt_folder = adopt_folder
        self.background = background
        self.created: dict[str, Any] | None = None
        #: A tracker project's create is running in the background: the dialog stays open.
        self.creating = False
        self.templates: list[dict[str, Any]] = []
        #: ``{tracker, label, url, project}`` when the project is made from a tracker one.
        self.tracker_source: dict[str, Any] | None = None
        self.setMinimumWidth(760)
        self.body.addWidget(
            _muted(
                "The folder becomes the project. Pick the structure it starts with: TM4's "
                "templates, or your studio's. Or start it from a production tracker "
                "project, which links and syncs it."
                if adopt_folder
                else "A project is a folder named after it. Pick the structure it starts "
                "with: TM4's templates, or your studio's. Or start it from a production "
                "tracker project, which names, links and syncs it."
            )
        )
        source = QHBoxLayout()
        self.tracker_label = _muted("", wrap=True)
        self.tracker_button = QPushButton("From Production Tracker...")
        self.tracker_button.clicked.connect(self.pick_tracker_project)
        self.tracker_clear = QPushButton("Clear")
        self.tracker_clear.clicked.connect(lambda: self.set_tracker_source(None))
        source.addWidget(self.tracker_button)
        source.addWidget(self.tracker_label, 1)
        source.addWidget(self.tracker_clear)
        self.body.addLayout(source)
        self.tracker_owns = QCheckBox("The tracker owns the structure")
        self.tracker_owns.setChecked(True)
        self.tracker_owns.setToolTip(
            "TM4's management-driven project: subprojects, tasks and their categories are "
            "added, renamed and removed on the tracker and arrive by sync. Tik Manager "
            "refuses changing them here (an owner can override, with a reason)."
        )
        self.tracker_owns.hide()
        self.body.addWidget(self.tracker_owns)
        self.body.addWidget(_section("Project name"))
        self.name = QLineEdit()
        self.name.setPlaceholderText("e.g. Spring Short")
        self.body.addWidget(self.name)
        if adopt_folder:
            self.body.addWidget(
                _muted(
                    "Its files stay where they are: Tik Manager adds its .tik folder and the "
                    "structure you pick. Works are not made from the files; New Work from "
                    "File brings them in."
                )
            )
        goes_in = _section("Goes in")
        self.body.addWidget(goes_in)
        row = QHBoxLayout()
        self.parent_folder = QLineEdit(parent_folder)
        self.parent_folder.setPlaceholderText("The folder your projects live in")
        browse = QPushButton("Browse...")
        browse.clicked.connect(self._browse)
        row.addWidget(self.parent_folder, 1)
        row.addWidget(browse)
        self.body.addLayout(row)
        if adopt_folder:
            for widget in (goes_in, self.parent_folder, browse):
                widget.hide()
            self.name.setText(os.path.basename(os.path.normpath(adopt_folder)))
        card = QFrame()
        set_role(card, "card")
        inner = QVBoxLayout(card)
        inner.setContentsMargins(10, 6, 10, 6)
        inner.setSpacing(0)
        inner.addWidget(_muted("Project folder"))
        self.folder = QLabel("")
        self.folder.setWordWrap(True)
        self.folder.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        inner.addWidget(self.folder)
        self.body.addWidget(card)

        self.body.addWidget(_section("Structure"))
        structure = QHBoxLayout()
        self.template_list = QListWidget()
        self.template_list.setFixedWidth(250)
        self.template_list.currentRowChanged.connect(self._show_template)
        structure.addWidget(self.template_list)
        preview = QFrame()
        set_role(preview, "card")
        side = QVBoxLayout(preview)
        side.setContentsMargins(12, 8, 12, 8)
        side.setSpacing(4)
        self.template_name = QLabel("")
        font = self.template_name.font()
        font.setBold(True)
        self.template_name.setFont(font)
        self.template_description = _muted()
        self.template_settings = QLabel("")
        side.addWidget(self.template_name)
        side.addWidget(self.template_description)
        side.addWidget(self.template_settings)
        side.addWidget(_section("Creates"))
        self.preview = QTreeWidget()
        self.preview.setHeaderHidden(True)
        self.preview.setColumnCount(3)
        self.preview.setRootIsDecorated(True)
        self.preview.setMinimumHeight(220)
        self.preview.setFrameShape(QFrame.Shape.NoFrame)
        side.addWidget(self.preview, 1)
        structure.addWidget(preview, 1)
        self.body.addLayout(structure)

        self.body.addWidget(_section("Project metadata (optional)"))
        self.body.addWidget(
            _muted(
                "Every key the studio defines (TM4's project settings and the rest). Tick one "
                "to set it on the project: every subproject and task inherits it. Project "
                "Metadata changes them later."
            )
        )
        self.settings: dict[str, QLineEdit] = {}
        self.enabled: dict[str, QCheckBox] = {}
        holder = QWidget()
        grid = QGridLayout(holder)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        for index, (key, kind, default) in enumerate(self._metadata_keys()):
            row_at, column = divmod(index, 2)
            box = QCheckBox(key)
            box.setObjectName(f"enable_{key}")
            box.setToolTip(f"Set {key} on the project ({kind})")
            edit = QLineEdit()
            edit.setObjectName(f"value_{key}")
            edit.setPlaceholderText(default)
            edit.setEnabled(False)
            box.toggled.connect(edit.setEnabled)
            # Typing in a box ticks it: what is typed is what gets set.
            edit.textChanged.connect(lambda text, b=box: b.setChecked(bool(text) or b.isChecked()))
            grid.addWidget(box, row_at, column * 2)
            grid.addWidget(edit, row_at, column * 2 + 1)
            self.settings[key] = edit
            self.enabled[key] = box
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(holder)
        scroll.setMinimumHeight(min(150, 30 * max(1, (len(self.settings) + 1) // 2)))
        self.body.addWidget(scroll)
        self._add_studio_choice()

        # The check stats folders on the share: once typing pauses, not on every key.
        self._check_timer = QTimer(self, singleShot=True, interval=250)
        self._check_timer.timeout.connect(self.recheck)
        self.name.textChanged.connect(lambda _text: self._check_timer.start())
        self.parent_folder.textChanged.connect(lambda _text: self._check_timer.start())
        self.ok_button.clicked.connect(self.create)
        self._load_templates()
        self.set_tracker_source(None)
        self.recheck()

    # -- studio (the studio lock, TM5-122) --------------------------------------------------

    def _add_studio_choice(self) -> None:
        """Bind the project to the user's studio (on by default), or make it personal."""
        try:
            studio = self.api.raw("studio.show")
        except HubError:
            studio = None
        self.studio = studio if studio and studio.get("exists") else None
        self.studio_bind = QCheckBox("")
        self.studio_bind.setChecked(True)
        if self.studio is None:
            self.studio_bind.hide()
            return
        name = self.studio.get("name") or "the studio"
        self.body.addWidget(_section("Studio"))
        self.studio_bind.setText(f"Bind to {name} ({self.studio.get('short_uid', '')})")
        self.studio_bind.setToolTip(
            f"The project uses {name}'s settings, people and roles on every machine, and "
            f"{name} lists it as one of its projects. A machine that does not know {name} "
            "opens it read-only. Untick it for a personal project (TM4's unrestricted)."
        )
        self.body.addWidget(self.studio_bind)

    def _metadata_keys(self) -> list[tuple[str, str, str]]:
        """``(key, type, default text)`` of every metadata key the studio defines (the
        merged definitions: built in, then the studio's), TM4's project settings first."""
        from tik_manager5.core import metadata as md

        try:
            found = self.api.raw("settings.get", handle=None)
            items = [i for i in found.get("items", []) if i.get("section") == "metadata"]
        except HubError:
            items = []
        rows = []
        for item in items:
            value = item.get("value") if isinstance(item.get("value"), dict) else {}
            kind = str(value.get("type") or "string")
            try:
                default = md.format_value(value.get("default"), kind)
            except Exception:  # noqa: BLE001 - only a placeholder
                default = ""
            rows.append((str(item["key"]), kind, default))
        if not rows:
            rows = [(key, "", placeholder) for key, _label, placeholder in PROJECT_SETTINGS]
        first = [k for k, _l, _p in PROJECT_SETTINGS]
        rows.sort(key=lambda r: first.index(r[0]) if r[0] in first else len(first))
        return rows

    def set_metadata_text(self, key: str, text: str) -> None:
        """Put ``text`` in a key's box and tick it (a template's or tracker's value)."""
        edit, box = self.settings.get(key), self.enabled.get(key)
        if edit is None or box is None:
            return
        edit.setText(text)
        box.setChecked(bool(text))

    # -- production tracker --------------------------------------------------------------

    def pick_tracker_project(self) -> None:
        from tik_manager5_hub.views.tracker_browser import TrackerProjectBrowser

        last = self.tracker_source or {}
        browser = TrackerProjectBrowser(
            self.api,
            last.get("tracker", "kitsu"),
            last.get("url", ""),
            background=self.background,
            parent=self,
        )
        if last.get("url"):
            browser.load()
        if browser.exec() == QDialog.DialogCode.Accepted and browser.chosen:
            self.set_tracker_source(browser.chosen)

    def set_tracker_source(self, chosen: dict[str, Any] | None) -> None:
        """Start from ``chosen`` (the browser's pick): the name and empty settings take the
        tracker project's; None goes back to a plain project."""
        before = self.tracker_source
        self.tracker_source = chosen
        self.tracker_clear.setVisible(chosen is not None)
        self.tracker_owns.setVisible(chosen is not None)
        if chosen is None:
            self.tracker_label.setText("")
            if before is not None and self.name.text() == before["project"]["name"]:
                self.name.clear()
            return
        project = chosen["project"]
        self.tracker_label.setText(
            f"{chosen.get('label', chosen['tracker'])} project {project['name']!r}: linked and "
            "synced when it is created. Its task types become categories."
        )
        if not self.name.text().strip() or (
            before is not None and self.name.text() == before["project"]["name"]
        ):
            self.name.setText(project["name"])
        self._fill_from_tracker()

    def _fill_from_tracker(self) -> None:
        """Fill the empty settings boxes from the tracker project started from, if any."""
        chosen = getattr(self, "tracker_source", None)
        if chosen is None:
            return
        for key, value in (chosen["project"].get("metadata") or {}).items():
            edit = self.settings.get(key)
            if edit is not None and not edit.text().strip():
                self.set_metadata_text(key, str(value))

    # -- templates -----------------------------------------------------------------------

    def _load_templates(self) -> None:
        try:
            found = self.api.raw("project.templates")
        except HubError as exc:
            self.show_problem(f"Could not read the structure templates: {exc.message}")
            return
        self.templates = found.get("templates", [])
        default = found.get("default")
        for template in self.templates:
            item = QListWidgetItem(f"{template['name']}\n{template.get('summary', '')}")
            tip = template.get("source") or "Tik Manager 4's template"
            item.setToolTip(f"{template.get('description', '')}\n{tip}".strip())
            self.template_list.addItem(item)
        if self.templates:
            self.template_list.setCurrentRow(0)
            self.select_template(default or "")
        problems = found.get("problems") or []
        if problems:
            self.template_description.setToolTip(
                "\n".join(str(p.get("message", p)) for p in problems)
            )

    def selected_template(self) -> dict[str, Any] | None:
        row = self.template_list.currentRow()
        return self.templates[row] if 0 <= row < len(self.templates) else None

    def select_template(self, name: str) -> None:
        for row, template in enumerate(self.templates):
            if name in (template["id"], template["name"]):
                self.template_list.setCurrentRow(row)

    def _show_template(self, _row: int) -> None:
        template = self.selected_template()
        self.preview.clear()
        if template is None:
            return
        self.template_name.setText(template["name"])
        self.template_description.setText(template.get("description", ""))
        metadata = template.get("metadata") or {}
        bits = [metadata[k] for k in ("resolution",) if metadata.get(k)]
        if metadata.get("fps"):
            bits.append(f"{metadata['fps']} fps")
        if metadata.get("mode"):
            bits.append(f"mode {metadata['mode']}")
        self.template_settings.setText(" · ".join(bits))
        self.template_settings.setVisible(bool(bits))
        # The template's values start in the boxes, as TM4's New Project showed them.
        for key in self.settings:
            self.set_metadata_text(key, str(metadata.get(key, "")))
        self._fill_from_tracker()  # where the template sets nothing, as when picked first
        parents: dict[int, QTreeWidgetItem] = {}
        for row in template.get("preview", []):
            depth = int(row.get("depth", 0))
            if row["kind"] == "subproject":
                meta = row.get("metadata") or {}
                extra = f"mode {meta['mode']}" if meta.get("mode") else ""
                item = QTreeWidgetItem([row["name"], row.get("type", ""), extra])
            else:
                categories = row.get("categories") or []
                extra = (
                    f"{len(categories)} categories: {', '.join(categories)}" if categories else ""
                )
                item = QTreeWidgetItem([row["name"], "task", extra])
                item.setToolTip(2, extra)
            parent = parents.get(depth - 1)
            if parent is None:
                self.preview.addTopLevelItem(item)
            else:
                parent.addChild(item)
            parents[depth] = item
            for deeper in [d for d in parents if d > depth]:
                parents.pop(deeper)
        if not template.get("preview"):
            self.preview.addTopLevelItem(QTreeWidgetItem(["Nothing: an empty project"]))
        self.preview.expandAll()
        for column in range(3):
            self.preview.resizeColumnToContents(column)

    # -- checking and creating -----------------------------------------------------------

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Where the project goes", self.parent_folder.text()
        )
        if folder:
            self.parent_folder.setText(folder)

    def check(self) -> dict[str, Any] | None:
        """``project.check_new`` for what is typed, or None when nothing is typed yet."""
        name, parent = self.name.text().strip(), self.parent_folder.text().strip()
        if not name or not (parent or self.adopt_folder):
            return None
        params = {"folder": self.adopt_folder} if self.adopt_folder else {}
        try:
            return self.api.raw("project.check_new", parent_folder=parent, name=name, **params)
        except HubError as exc:
            return {"ok": False, "problem": exc.message, "project_root": None}

    def recheck(self, *_args) -> None:
        self._check_timer.stop()
        if self.creating:
            return  # a background create is running: OK stays off until it answers
        checked = self.check()
        if checked is None:
            self.folder.setText("Type a name and pick where it goes.")
            self.ok_button.setEnabled(False)
            self.show_problem("")
            return
        root = checked.get("project_root") or ""
        if checked.get("renamed"):
            root += f"   (the folder is named {checked.get('folder_name')})"
        self.folder.setText(root)
        self.ok_button.setEnabled(bool(checked.get("ok")))
        self.show_problem("" if checked.get("ok") else str(checked.get("problem") or ""))

    def create(self) -> None:
        if self.creating:
            return
        if self._check_timer.isActive():
            self.recheck()  # what was typed last, not the check before it
        if not self.ok_button.isEnabled():
            return
        template = self.selected_template()
        # A ticked key is set; an unticked one is left out, or typed empty to drop the
        # template's value of it.
        metadata = {
            key: (edit.text().strip() if self.enabled[key].isChecked() else "")
            for key, edit in self.settings.items()
        }
        metadata = {
            k: v for k, v in metadata.items() if v or k in ((template or {}).get("metadata") or {})
        }
        extra = {"folder": self.adopt_folder} if self.adopt_folder else {}
        params = dict(
            parent_folder=self.parent_folder.text().strip(),
            name=self.name.text().strip(),
            template=template["id"] if template else None,
            metadata=metadata,
            personal=self.studio is not None and not self.studio_bind.isChecked(),
            tracker=None
            if self.tracker_source is None
            else {
                "tracker": self.tracker_source["tracker"],
                "url": self.tracker_source["url"],
                "project_id": self.tracker_source["project"]["id"],
                "drives_structure": self.tracker_owns.isChecked(),
            },
            **extra,
        )
        self.ok_button.setEnabled(False)
        if self.background is not None and self.tracker_source is not None:
            self._create_in_background(params)
            return
        self.setCursor(Qt.CursorShape.WaitCursor)
        try:
            self.created = self.api.raw("project.create", **params)
        except HubError as exc:
            self.show_problem(exc.message)
            self.ok_button.setEnabled(True)
            return
        finally:
            self.unsetCursor()
        self.accept()

    def _create_in_background(self, params: dict[str, Any]) -> None:
        """A tracker project is synced once before ``project.create`` answers, which can
        take long on a big show or a slow server: run it off the UI thread."""

        def finish() -> None:
            self.creating = False
            self.cancel_button.setEnabled(True)
            self.unsetCursor()

        def done(result: dict[str, Any]) -> None:
            finish()
            self.created = result
            self.accept()

        def failed(exc: BaseException) -> None:
            finish()
            # The inputs stay editable while it runs: check what they say now, so OK and
            # the folder match them, then keep the failure in view.
            self.recheck()
            self.show_problem(exc.message if isinstance(exc, HubError) else str(exc))

        self.creating = True
        self.cancel_button.setEnabled(False)
        self.show_problem("")
        label = self.tracker_source.get("label", self.tracker_source["tracker"])
        self.folder.setText(f"Creating the project and syncing with {label}...")
        self.setCursor(Qt.CursorShape.WaitCursor)
        self.background.run(lambda: self.api.raw("project.create", **params), done, failed)

    def reject(self) -> None:
        # Cancel, Esc and the close box wait for the create: the project is being written.
        if self.creating:
            return
        super().reject()

    def wait_created(self, timeout_s: float = 60.0) -> bool:
        """Process events until a background create has answered (tests and scripts).
        True when the project was created."""
        import time

        app = QApplication.instance()
        end = time.monotonic() + timeout_s
        while self.creating and time.monotonic() < end:
            app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
            time.sleep(0.005)
        return self.created is not None


# Save as Template --------------------------------------------------------------------------
def save_as_template(window) -> str | None:
    """TM4's Set Project as A Structure Template, for the open project, saved for Me or the
    Studio (TM5-164). The status line to show afterwards, or None when cancelled."""
    project = getattr(window, "_project_name", "") or "the project"
    try:
        studio_folder = window.api.raw("project.templates").get("studio_folder")
    except Exception:  # listing never stops a save for oneself
        studio_folder = None
    dialog = FormDialog(
        window,
        "Save as Template",
        f"Saves {project}'s subprojects, tasks with their categories, metadata and project "
        "settings as a structure template. New Project offers it from then on.",
        action="Save",
    )
    dialog.add_text("name", "Template name", f"{project} structure", "e.g. Studio Show")
    dialog.add_text("description", "Description", "", "One line, shown in New Project")
    choices = [("Me: my templates folder", "user")]
    if studio_folder:
        choices.append(("Studio: everyone in the studio", "studio"))
    scope = dialog.add_choice("scope", "Save for", choices, "user")
    scope.setEnabled(len(choices) > 1)
    if not studio_folder:
        scope.setToolTip("Pick a studio folder under Settings > User > General to share them.")
    keep = dialog.add_check("keep_tasks", "Keep the tasks and project settings", True)
    keep.setToolTip("Off: only the subprojects and metadata, as TM4 saved them.")
    overwrite = dialog.add_check("overwrite", "Replace a template with the same name")
    hint = dialog.add_hint("hint", "")

    def explain(*_args):
        where = studio_folder if scope.currentData() == "studio" else "your templates folder"
        text = f"Saved in {where}."
        if scope.currentData() == "studio":
            text += " Saving for the studio needs the right to configure it."
        if not keep.isChecked():
            text += " A project made from it gets the main task with every category."
        hint.setText(text)

    scope.currentIndexChanged.connect(explain)
    keep.toggled.connect(explain)
    explain()
    dialog.validate = lambda d: "" if d.value("name").strip() else "Give it a name."
    dialog.apply = lambda d: window.api.call(
        "project.save_template",
        name=d.value("name").strip(),
        description=d.value("description").strip(),
        overwrite=overwrite.isChecked(),
        scope=scope.currentData(),
        keep_tasks=keep.isChecked(),
        keep_settings=keep.isChecked(),
    )
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    path = (dialog.result_value or {}).get("path", "")
    whose = " for the studio" if scope.currentData() == "studio" else ""
    return f"Saved the template {dialog.value('name').strip()}{whose} to {path}"


# Import TM4 Project ------------------------------------------------------------------------
class ImportTM4Dialog(_Dialog):
    """Preview, then import. ``imported`` holds the finished job's status after Import;
    ``project_root`` is where the TM5 project is (the TM4 folder itself)."""

    POLL_MS = 150
    #: Polls in a row that may fail (a slow read, a busy sidecar) before giving up.
    POLL_RETRIES = 10

    def __init__(self, api, folder: str = "", parent=None, background=None):
        super().__init__(parent, "Import TM4 Project", "Import")
        self.api = api
        # The preview reads the whole TM4 project, so with a ``Background`` it runs off the
        # UI thread; ``_preview_token`` drops an answer for an older folder or preview.
        self.background = background
        self._preview_token = 0
        self.previewing = False
        self.preview_result: dict[str, Any] | None = None
        self.imported: dict[str, Any] | None = None
        self.project_root = ""
        self._job: str | None = None
        self._poll_failures = 0
        self.setMinimumWidth(700)
        self.body.addWidget(_section("TM4 project folder"))
        row = QHBoxLayout()
        self.folder = QLineEdit(folder)
        self.folder.setPlaceholderText("The folder holding tikDatabase")
        self.browse_button = QPushButton("Browse...")
        self.browse_button.clicked.connect(self._browse)
        self.preview_button = QPushButton("Preview")
        self.preview_button.clicked.connect(self.run_preview)
        row.addWidget(self.folder, 1)
        row.addWidget(self.browse_button)
        row.addWidget(self.preview_button)
        self.body.addLayout(row)
        self.body.addWidget(
            _muted(
                "The TM5 project is the same folder: its records go to .tik inside it and "
                "TM4's files are never changed. Importing again later brings over only "
                "what is new."
            )
        )
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        font = self.summary.font()
        font.setBold(True)
        self.summary.setFont(font)
        self.body.addWidget(self.summary)
        self.tiles = QGridLayout()
        self.tiles.setSpacing(8)
        self.body.addLayout(self.tiles)
        self.problems_title = _section("")
        self.body.addWidget(self.problems_title)
        self.problems = QScrollArea()
        self.problems.setWidgetResizable(True)
        self.problems.setFrameShape(QFrame.Shape.NoFrame)
        self.problems.setMinimumHeight(200)
        self.problem_rows = QVBoxLayout()
        holder = QWidget()
        holder.setLayout(self.problem_rows)
        self.problems.setWidget(holder)
        self.body.addWidget(self.problems, 1)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.hide()
        self.body.addWidget(self.progress)
        self.progress_text = _muted()
        self.progress_text.hide()
        self.body.addWidget(self.progress_text)
        self._timer = QTimer(self)
        self._timer.setInterval(self.POLL_MS)
        self._timer.timeout.connect(self.poll)
        self.ok_button.clicked.connect(self.start_import)
        self.folder.textChanged.connect(self._folder_changed)
        self.folder.returnPressed.connect(self.run_preview)
        self._folder_changed()

    def _browse(self) -> None:
        if self._timer.isActive():
            return  # an import is running: the folder cannot change under it
        folder = QFileDialog.getExistingDirectory(self, "TM4 project folder", self.folder.text())
        if folder:
            self.folder.setText(folder)
            self.run_preview()

    def _folder_changed(self, *_args) -> None:
        self._preview_token += 1  # a preview of the old folder lands nowhere
        if self.previewing:
            self.summary.setText("")  # nothing is reading any more
        self.previewing = False
        self.preview_result = None
        self.ok_button.setEnabled(False)
        self.preview_button.setEnabled(bool(self.folder.text().strip()))

    def done(self, result: int) -> None:  # noqa: A003 - QDialog's name
        self._preview_token += 1  # a preview still running lands nowhere
        self._timer.stop()  # a closed dialog never polls in the background
        super().done(result)

    def reject(self) -> None:
        # Cancel, Esc and the close box wait for a running import: it cannot be stopped,
        # and closing early would lose the project it opens and its summary.
        if self._timer.isActive():
            return
        super().reject()

    def _clear(self) -> None:
        for layout in (self.tiles, self.problem_rows):
            while layout.count():
                item = layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()
                elif item.layout() is not None:
                    inner = item.layout()
                    while inner.count():
                        w = inner.takeAt(0).widget()
                        if w is not None:
                            w.deleteLater()
        self.summary.setText("")
        self.problems_title.setText("")
        self.problems.setVisible(False)

    def run_preview(self) -> bool:
        """``tm4.preview``: what an import would bring over. True when it can import.

        With a ``Background`` the preview runs off the UI thread and this returns False at
        once; the answer fills the dialog when it comes (``wait_preview`` waits for it)."""
        self._clear()
        self.show_problem("")
        self._preview_token += 1
        token, path = self._preview_token, self.folder.text().strip()
        if self.background is None:
            try:
                result = self.api.raw("tm4.preview", tm4_path=path)
            except HubError as exc:
                return self._preview_failed(exc)
            return self._show_preview(result)

        def answered(result):
            if token == self._preview_token:
                self._preview_finished()
                self._show_preview(result)

        def refused(exc):
            if token == self._preview_token:
                self._preview_finished()
                self._preview_failed(exc)

        self.previewing = True
        self.ok_button.setEnabled(False)
        self.preview_button.setEnabled(False)
        self.summary.setText("Reading the TM4 project...")
        self.background.run(lambda: self.api.raw("tm4.preview", tm4_path=path), answered, refused)
        return False

    def _preview_finished(self) -> None:
        self.previewing = False
        self.summary.setText("")
        self.preview_button.setEnabled(bool(self.folder.text().strip()))

    def _preview_failed(self, exc: BaseException) -> bool:
        self.show_problem(exc.message if isinstance(exc, HubError) else str(exc))
        self.ok_button.setEnabled(False)
        return False

    def wait_preview(self, timeout_s: float = 60.0) -> bool:
        """Process events until a background preview has answered (tests and scripts).
        True when the folder can be imported."""
        import time

        app = QApplication.instance()
        end = time.monotonic() + timeout_s
        while self.previewing and time.monotonic() < end:
            app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
            time.sleep(0.005)
        return bool(self.preview_result and self.preview_result.get("can_import"))

    def _show_preview(self, result: dict[str, Any]) -> bool:
        self.preview_result = result
        to_create = result.get("to_create") or {}
        found = result.get("found") or {}
        parts = [_counted(to_create[k], k) for k in KIND_WORDS if to_create.get(k)]
        if parts:
            listed = ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1]
            self.summary.setText(f"“{result['project_name']}” will be imported with {listed}.")
        if result.get("skipped_existing"):
            self.summary.setText(
                self.summary.text()
                + f" {result['skipped_existing']} records are already imported and stay as "
                "they are."
            )
        for i, kind in enumerate(k for k in KIND_WORDS if to_create.get(k)):
            tile = QFrame()
            set_role(tile, "card")
            tile.setMinimumWidth(130)
            inner = QVBoxLayout(tile)
            inner.setContentsMargins(10, 6, 10, 6)
            inner.setSpacing(0)
            number = QLabel(str(to_create[kind]))
            set_role(number, "title")
            inner.addWidget(number)
            inner.addWidget(_muted(KIND_WORDS[kind][1], wrap=False))
            if kind in found and found[kind] != to_create[kind]:
                inner.addWidget(_muted(f"{found[kind]} in TM4", wrap=False))
            self.tiles.addWidget(tile, i // 4, i % 4)
        problems = result.get("problems") or []
        errors, warnings = result.get("errors", 0), result.get("warnings", 0)
        if problems:
            words = []
            if errors:
                words.append(f"{errors} problem{'s' if errors != 1 else ''} left out")
            if warnings:
                words.append(f"{warnings} warning{'s' if warnings != 1 else ''}")
            text = ", ".join(words)
            self.problems_title.setText(text[:1].upper() + text[1:])
            for problem in problems:
                self.problem_rows.addLayout(self._problem_row(problem))
            self.problem_rows.addStretch(1)
            self.problems.setVisible(True)
        if not result.get("can_import"):
            self.show_problem(str(result.get("blocked") or "This folder cannot be imported."))
        self.ok_button.setEnabled(bool(result.get("can_import")))
        return bool(result.get("can_import"))

    @staticmethod
    def _problem_row(problem: dict[str, Any]) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        error = problem.get("severity") == "error"
        badge = QLabel("left out" if error else "warning")
        set_role(badge, "badge-deleted" if error else "badge-warning")
        badge.setAlignment(Qt.AlignmentFlag.AlignTop)
        row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(0)
        message = QLabel(str(problem.get("message", "")))
        message.setWordWrap(True)
        message.setMinimumWidth(1)
        text.addWidget(message)
        if problem.get("path"):
            path = _muted(str(problem["path"]))
            path.setMinimumWidth(1)
            text.addWidget(path)
        row.addLayout(text, 1)
        return row

    def start_import(self) -> None:
        if not self.ok_button.isEnabled():
            return
        self.ok_button.setEnabled(False)
        self.preview_button.setEnabled(False)
        self.folder.setEnabled(False)
        self.browse_button.setEnabled(False)
        self.show_problem("")
        try:
            status = self.api.raw("tm4.import", tm4_path=self.folder.text().strip())
        except HubError as exc:
            self.show_problem(exc.message)
            self._import_ended()
            return
        self._job = status["job"]
        self.cancel_button.setEnabled(False)  # the import cannot be stopped
        self._poll_failures = 0
        self.project_root = status.get("project_root") or self.folder.text().strip()
        self.progress.show()
        self.progress_text.show()
        self._show_progress(status)
        self._timer.start()

    def _import_ended(self) -> None:
        """The import failed or the wait gave up: the folder can be changed and tried again."""
        self._job = None
        self.folder.setEnabled(True)
        self.browse_button.setEnabled(True)
        self.preview_button.setEnabled(True)
        self.cancel_button.setEnabled(True)

    def _show_progress(self, status: dict[str, Any]) -> None:
        total, done = int(status.get("total") or 0), int(status.get("done") or 0)
        self.progress.setRange(0, max(total, 1) if total else 0)
        self.progress.setValue(done)
        self.progress_text.setText(
            f"Importing: {done} of {total} records" if total else "Reading the TM4 project..."
        )

    def poll(self) -> None:
        if self._job is None:
            return
        try:
            status = self.api.raw("tm4.import_status", job=self._job)
        except HubError as exc:
            # The job keeps running in the sidecar: one failed poll is not its end. An
            # unknown job (InvalidParams: the sidecar restarted) is.
            self._poll_failures += 1
            if exc.type != "InvalidParams" and self._poll_failures < self.POLL_RETRIES:
                return
            self._timer.stop()
            self.show_problem(exc.message)
            self._import_ended()
            return
        self._poll_failures = 0
        self._show_progress(status)
        if status.get("state") == "running":
            return
        self._timer.stop()
        if status.get("state") == "failed":
            error = status.get("error") or {}
            self.show_problem(str(error.get("message") or "The import stopped."))
            self._import_ended()
            return
        self.imported = status
        self.accept()

    def wait(self, timeout_s: float = 60.0) -> bool:
        """Poll until the import finishes (tests and scripts)."""
        import time

        end = time.monotonic() + timeout_s
        while self._timer.isActive() and time.monotonic() < end:
            time.sleep(0.05)
            self.poll()
        return self.imported is not None

    def summary_text(self) -> str:
        created = (self.imported or {}).get("created") or {}
        parts = [_counted(n, k) for k, n in created.items() if n]
        name = os.path.basename(os.path.normpath(self.project_root))
        text = f"Imported {name}: {', '.join(parts) or 'nothing new'}"
        # Bound to the studio of its TM4 commons, personal, or what to do (TM5-126).
        studio = str((self.imported or {}).get("studio") or "")
        return f"{text}. {studio[:1].upper()}{studio[1:]}." if studio else text
