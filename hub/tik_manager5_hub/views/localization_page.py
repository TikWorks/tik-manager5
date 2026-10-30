"""Settings > User > Localization: TM4's Localization settings, done safely (decision 0014).

One switch turns local work on. The Local Cache Folder is filled in already and shows its
free space; a red sentence says when it is not writable, is inside a project or the studio
folder, or is inside a Dropbox, Drive, OneDrive or Syncthing folder. The sub-options (Cache
Work Files, Cache Publish Files, Make available before opening, the cache limit) stay
greyed out while the switch is off. With a project open, the choice can be made for that
project only, so a freelancer can localize Studio X's project and nothing else. When the
project's policy decides (off or required) the switch is locked and says so.

Changes are staged in the Settings window like every other page and written on Apply.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QWidget,
)

from tik_manager5_hub.api import HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.settings_dialog import _NOTHING, _Page

if TYPE_CHECKING:
    from tik_manager5_hub.views.settings_dialog import SettingsDialog

__all__ = ["LocalizationPage"]

SECTION = "local_cache"
#: The per-project choice: follow the switch, on, or off for this project.
PROJECT_CHOICES = (("Follow my switch", None), ("On for this project", True), ("Off", False))
_POLICY_TEXT = {
    "off": "Localization is off for this project: every file is saved at the studio.",
    "optional": "Localization is optional for this project.",
    "default_on": "Localization is on by default for this project.",
    "required": "Set by the studio: localization is required for this project.",
}


def _gb(value: Any) -> str:
    try:
        return f"{int(value) / (1 << 30):.1f} GB free"
    except (TypeError, ValueError):
        return ""


class LocalizationPage(_Page):
    def __init__(self, dialog: SettingsDialog, section: dict, items: dict, where: str = ""):
        super().__init__(section["label"], section.get("help", ""), where)
        self.dialog = dialog
        self.items = {k: v for (s, k), v in items.items() if s == SECTION}
        self.status: dict[str, Any] = {}
        project = (dialog.resolved.get("where") or {}).get("project") or None
        self.project_id = project.get("id") if project else None
        self.policy = ""

        grid_holder = QWidget()
        grid = QGridLayout(grid_holder)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        row = 0

        self.switch = QCheckBox("Work in a Local Cache Folder on this machine")
        self.switch.setToolTip(self._help("enabled"))
        self.locked = QLabel("")
        set_role(self.locked, "badge")
        grid.addWidget(QLabel("Localization"), row, 0)
        grid.addWidget(self.switch, row, 1)
        grid.addWidget(self.locked, row, 2)
        row += 1

        self.project_choice = QComboBox()
        for text, value in PROJECT_CHOICES:
            self.project_choice.addItem(text, value)
        self.project_label = QLabel(
            f"This project  ·  {project['name']}" if project else "This project"
        )
        grid.addWidget(self.project_label, row, 0)
        grid.addWidget(self.project_choice, row, 1)
        row += 1

        folder_row = QHBoxLayout()
        self.folder = QLineEdit()
        browse = QPushButton("Browse...")
        browse.clicked.connect(self._browse)
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(browse)
        self.free = QLabel("")
        set_role(self.free, "muted")
        grid.addWidget(QLabel("Local Cache Folder"), row, 0)
        grid.addLayout(folder_row, row, 1)
        grid.addWidget(self.free, row, 2)
        row += 1
        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        grid.addWidget(self.problem, row, 1, 1, 2)
        row += 1

        self.works = QCheckBox("Cache Work Files")
        self.works.setToolTip(self._help("cache_works"))
        self.publishes = QCheckBox("Cache Publish Files")
        self.publishes.setToolTip(self._help("cache_publishes"))
        self.pull = QCheckBox("Make available before opening")
        self.pull.setToolTip(self._help("pull_on_open"))
        for box in (self.works, self.publishes, self.pull):
            grid.addWidget(box, row, 1)
            row += 1
        self.limit = QSpinBox()
        self.limit.setRange(0, 100_000)
        self.limit.setSuffix(" GB")
        self.limit.setSpecialValueText("No limit")
        self.limit.setToolTip(self._help("cache_limit_gb"))
        grid.addWidget(QLabel("Cache limit"), row, 0)
        grid.addWidget(self.limit, row, 1)
        row += 1
        self.add(grid_holder)

        self.reason = QLabel("")
        self.reason.setWordWrap(True)
        set_role(self.reason, "muted")
        self.add(self.reason)
        note = QLabel(
            "On a plain share the project's policy is honoured by every Tik Manager "
            "client but cannot be forced. Records and thumbnails always go to the "
            "studio; only the files wait on this machine until they are sent."
        )
        note.setWordWrap(True)
        set_role(note, "muted")
        self.add(note)
        self.finish()
        # local.status refreshes the engine and walks every version record: read it on
        # first show or search, not on every Settings open and Apply.
        self.fill_later = self._fill

    def _fill(self) -> None:
        self._read_status()
        self.folder.setPlaceholderText(str(self.status.get("default_folder") or ""))
        self.policy = self.status.get("effective", {}).get("policy", "")
        self._load()
        self.switch.toggled.connect(lambda v: self._stage("enabled", bool(v)))
        self.project_choice.currentIndexChanged.connect(self._project_changed)
        self.folder.editingFinished.connect(self._folder_changed)
        self.works.toggled.connect(lambda v: self._stage("cache_works", bool(v)))
        self.publishes.toggled.connect(lambda v: self._stage("cache_publishes", bool(v)))
        self.pull.toggled.connect(lambda v: self._stage("pull_on_open", bool(v)))
        self.limit.valueChanged.connect(lambda v: self._stage("cache_limit_gb", int(v)))

    # -- reading -----------------------------------------------------------------
    def _read_status(self) -> None:
        try:
            self.status = self.dialog.api.raw("local.status", handle=self.dialog.api.handle)
        except HubError as exc:
            self.status = {"problems": [exc.message], "effective": {}}

    def _help(self, key: str) -> str:
        for definition in self.dialog_section_keys():
            if definition["key"] == key:
                return definition.get("help", "")
        return ""

    def dialog_section_keys(self) -> list[dict[str, Any]]:
        for section in self.dialog.resolved.get("sections", []):
            if section["name"] == SECTION:
                return list(section["keys"])
        return []

    def value(self, key: str) -> Any:
        """The value shown: a pending change, else what the user set, else default."""
        pending = self.dialog.pending_value("user", SECTION, key)
        item = self.items.get(key) or {}
        if pending is not _NOTHING:
            return pending if pending is not None else item.get("default")
        scopes = item.get("scopes") or {}
        return scopes.get("user", item.get("default"))

    def _set(self, widget, value) -> None:
        widget.blockSignals(True)
        try:
            if isinstance(widget, QCheckBox):
                widget.setChecked(bool(value))
            elif isinstance(widget, QSpinBox):
                widget.setValue(int(value or 0))
            elif isinstance(widget, QLineEdit):
                widget.setText(str(value or ""))
            elif isinstance(widget, QComboBox):
                index = widget.findData(value)
                widget.setCurrentIndex(max(index, 0))
        finally:
            widget.blockSignals(False)

    def _load(self) -> None:
        self._set(self.switch, self.value("enabled"))
        projects = self.value("projects") or {}
        choice = projects.get(self.project_id) if self.project_id else None
        self._set(self.project_choice, choice if isinstance(choice, bool) else None)
        self._set(self.folder, self.value("cache_folder"))
        self._set(self.works, self.value("cache_works"))
        self._set(self.publishes, self.value("cache_publishes"))
        self._set(self.pull, self.value("pull_on_open"))
        self._set(self.limit, self.value("cache_limit_gb"))
        self._show_folder(self.status)
        self._refresh()

    # -- what is on --------------------------------------------------------------
    def is_on(self) -> bool:
        """Localization as it would be with the staged changes, for this project."""
        if self.policy == "required":
            return True
        if self.policy == "off" and self.project_id:
            return False
        choice = self.project_choice.currentData() if self.project_id else None
        if isinstance(choice, bool):
            return choice
        switch_item = self.items.get("enabled") or {}
        pending = self.dialog.pending_value("user", SECTION, "enabled")
        set_here = "user" in (switch_item.get("scopes") or {}) or pending is not _NOTHING
        if set_here or self.policy in ("", "optional"):
            return self.switch.isChecked()
        return self.policy == "default_on"

    def _refresh(self) -> None:
        locked = self.policy in ("off", "required") and bool(self.project_id)
        self.switch.setEnabled(not locked)
        self.project_choice.setEnabled(not locked)
        self.project_label.setVisible(bool(self.project_id))
        self.project_choice.setVisible(bool(self.project_id))
        if locked:
            self._set(self.switch, self.policy == "required")
            self.locked.setText(
                "Set by the studio" if self.policy == "required" else "Off for this project"
            )
        self.locked.setVisible(locked)
        on = self.is_on()
        allowed = self.status.get("effective", {})
        for box in (self.works, self.pull, self.limit, self.folder):
            box.setEnabled(on)
        publishes_allowed = bool(self.status.get("policy_cache_publishes", False))
        self.publishes.setEnabled(on and publishes_allowed)
        self.publishes.setToolTip(
            self._help("cache_publishes")
            if publishes_allowed
            else "The project's policy keeps publishes at the studio (Cache Publish Files "
            "is off in Localization Policy)."
        )
        text = _POLICY_TEXT.get(self.policy, "") if self.project_id else ""
        reason = allowed.get("reason") or ""
        self.reason.setText(" ".join(t for t in (text, reason) if t and t != reason) or reason)

    # -- staging -----------------------------------------------------------------
    def _stage(self, key: str, value: Any) -> None:
        self.dialog.stage("user", SECTION, key, value)
        self._refresh()

    def _project_changed(self) -> None:
        if not self.project_id:
            return
        projects = dict(self.value("projects") or {})
        choice = self.project_choice.currentData()
        if choice is None:
            projects.pop(self.project_id, None)
        else:
            projects[self.project_id] = bool(choice)
        self._stage("projects", projects)

    def _browse(self) -> None:
        start = self.folder.text() or self.folder.placeholderText()
        found = QFileDialog.getExistingDirectory(self, "Choose a Local Cache Folder", start)
        if found:
            self.folder.setText(os.path.normpath(found))
            self._folder_changed()

    def _folder_changed(self) -> None:
        text = self.folder.text().strip()
        self._stage("cache_folder", text or None)
        self.check_folder(text or self.folder.placeholderText())

    def check_folder(self, folder: str) -> list[str]:
        """Check a folder as the Local Cache Folder and show what is wrong with it."""
        try:
            found = self.dialog.api.raw(
                "local.check_folder", folder=folder, handle=self.dialog.api.handle
            )
        except HubError as exc:
            found = {"problems": [exc.message], "free_bytes": None}
        self._show_folder(found)
        return list(found.get("problems") or [])

    def _show_folder(self, found: dict[str, Any]) -> None:
        problems = list(found.get("problems") or [])
        self.problem.setText(" ".join(problems))
        self.problem.setVisible(bool(problems))
        self.free.setText(_gb(found.get("free_bytes")))
