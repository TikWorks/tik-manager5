"""What the hub's buttons and menus do, as mixins of the main window.

``StructureActions``: create, rename, retype, delete and restore subprojects, tasks and
categories, and edit their metadata. ``VersionActions``: open, reveal, notes, live publish,
works from files, delete and restore. ``DccActions``: the DCC bar and every action that
runs inside the DCC that opened the hub (Save New Work, New Version, Ingest Version,
Publish Scene, Load, Import, Reference). ``ReviewActions``, part of ``DccActions``: send a
version for review, withdraw it, tick the notes a new version answers, and read what waits
for the person's own review.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QPoint, QStandardPaths, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tik_manager5.core.settings import category_names, ticked_categories
from tik_manager5.plugins.ingest import bundle_extensions, rank_ingestors
from tik_manager5_hub.api import HubError
from tik_manager5_hub.dccs import (
    display_name,
    has_scene_for,
    is_known_dcc,
    normalise_dcc,
    open_with_viewer,
    reveal,
)
from tik_manager5_hub.layout import ui_state
from tik_manager5_hub.owner import clear_owner, set_owner
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.access_gate import live_action_text
from tik_manager5_hub.views.bundle_dialog import BundleDialog
from tik_manager5_hub.views.conflict_dialog import resolve_conflicts, summary_text
from tik_manager5_hub.views.dialogs import FormDialog, confirm, name_problem
from tik_manager5_hub.views.display import human_size, local_time
from tik_manager5_hub.views.inventory_dialog import InventoryDialog
from tik_manager5_hub.views.metadata_dialog import edit_metadata
from tik_manager5_hub.views.preflight_dialog import PreflightDialog, run_preflight
from tik_manager5_hub.views.preview_cameras import PreviewCameras
from tik_manager5_hub.views.publish_window import PublishWindow
from tik_manager5_hub.views.task_status import in_review
from tik_manager5_hub.views.thumbnail_tools import (
    PICKABLE,
    Lightbox,
    clipboard_file,
    clipboard_image,
    grab_region,
    prepare_image,
    save_jpeg,
)
from tik_manager5_hub.views.works_panel import ITEM_ROLE, WorksPanel
from tik_manager5_hub.workers import POLL_MS, Poller

if TYPE_CHECKING:
    from tik_manager5_hub.main_window import MainWindow
    from tik_manager5_hub.views.send_review import SendReviewDialog

__all__ = [
    "CategoryPicker",
    "DccActions",
    "ReviewActions",
    "StructureActions",
    "VersionActions",
]

#: The shipped subproject types offered in New/Edit Subproject. A type typed by hand, or one an
#: older project already uses (character, prop...), still works and is treated as an asset.
SUBPROJECT_TYPES = ("global", "asset", "shot", "sequence", "episode")
ASSET_CATEGORIES = ("Model", "Assembly", "LookDev", "Rig")
SHOT_CATEGORIES = ("Layout", "Animation", "Lighting", "Fx", "Comp")
SHOT_TYPES = ("shot", "sequence", "episode", "season")

#: A DCC started before artist review was installed answers no ``reviews`` calls.
DCC_WITHOUT_REVIEWS = "Update Tik Manager in the DCC to send for review"

#: What a subproject's type drives (TM5-158), shown under the Type field.
TYPE_HINTS = {
    "asset": "Asset: New Task under it ticks the asset categories (Model, Rig, LookDev...), "
    "its tasks are asset tasks and it shows the asset icon.",
    "shot": "Shot: New Task under it ticks the shot categories (Layout, Animation, "
    "Lighting...), its tasks are shot tasks, and the frame range metadata applies.",
    "global": "Global: shared work (libraries, tools). New Task ticks the asset categories; "
    "its tasks are global tasks.",
}


def type_hint(subproject_type: str) -> str:
    """What choosing ``subproject_type`` changes, in a sentence."""
    kind = str(subproject_type or "").strip().lower()
    if kind in SHOT_TYPES:
        hint = TYPE_HINTS["shot"]
    elif kind == "global":
        hint = TYPE_HINTS["global"]
    else:
        hint = TYPE_HINTS["asset"]
    if kind and kind not in SUBPROJECT_TYPES:
        hint = f"{kind} is your own type, treated as an asset. " + hint.split(": ", 1)[1]
    return hint


_IMPACT_WORDS = (
    ("subproject", "subproject", "subprojects"),
    ("task", "task", "tasks"),
    ("category", "category", "categories"),
    ("work", "work", "works"),
    ("work_version", "work version", "work versions"),
    ("publish_version", "publish version", "publish versions"),
)


def impact_text(counts: dict[str, int] | None) -> str:
    """What a delete hides ("Hides 2 tasks, 34 works and 12 publish versions."), for its
    confirmation."""
    parts = [
        f"{n} {one if n == 1 else many}"
        for key, one, many in _IMPACT_WORDS
        if (n := int((counts or {}).get(key) or 0))
    ]
    if not parts:
        return "Nothing else is under it."
    listed = parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"
    return f"Hides {listed}."


def _number(text: str) -> float | None:
    try:
        return float(str(text).strip())
    except ValueError:
        return None


def _resolution(text: str) -> tuple[int, int] | None:
    """``(1920, 1080)`` from ``1920x1080`` (or ``1920 1080``, ``1920*1080``); None if not."""
    found = re.fullmatch(r"\s*(\d{2,5})\s*[xX*, ]\s*(\d{2,5})\s*", str(text))
    return (int(found.group(1)), int(found.group(2))) if found else None


def _breakable(plan: dict[str, Any]) -> str:
    """The plan's folder with a zero-width break after each separator, so a long path
    wraps at a folder instead of after the drive ("In: V:" and the rest below)."""
    folder = str(plan.get("abs_folder") or "")
    return folder.replace("\\", "\\\u200b").replace("/", "/\u200b")


class _PlanLabel(QLabel):
    """The plan card's text: selectable, and copied without the zero-width breaks."""

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.selectedText().replace("\u200b", ""))

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt)
        if event.matches(QKeySequence.StandardKey.Copy):
            self._copy()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: N802 (Qt)
        menu = QMenu(self)
        copy = menu.addAction("Copy", self._copy)
        copy.setEnabled(self.hasSelectedText())
        menu.addAction("Select all", lambda: self.setSelection(0, len(self.text())))
        menu.exec(event.globalPos())


def _ok(result: Any) -> Any:
    """A DCC action's result, or HubError when the DCC said it failed. The DCC's details
    (each validator's message, plugins that did not load) follow the message, one per
    line, so the artist sees why."""
    if isinstance(result, dict) and result.get("ok") is False:
        message = str(result.get("message") or "The DCC could not do it.")
        details = [str(d) for d in result.get("details") or [] if d]
        if details:
            message += "\n" + "\n".join(f"\u2022 {d}" for d in details)
        raise HubError(message, "DccRefused", result)
    return result


def scene_details(result: dict[str, Any]) -> str:
    """A DCC action's details as a tooltip, one per line."""
    return "\n".join(str(d) for d in result.get("details") or [] if d)


class CategoryPicker(QWidget):
    """Checkboxes for a task's categories, with a field to add one.

    ``existing`` rows are ``(label, id, deleted)``: unchecking a live one deletes it,
    checking a deleted one restores it. Presets not taken yet show unchecked.
    """

    def __init__(self, presets, checked=(), existing=(), parent=None, counts=None):
        super().__init__(parent)
        self.boxes: list[tuple[QCheckBox, str | None, bool]] = []
        #: Live works per category id, shown beside it (TM5-158).
        self.counts: dict[str, int] = dict(counts or {})
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(14)
        layout.addLayout(self.grid)
        taken = set()
        for label, record_id, deleted in existing:
            self._add(label, record_id, deleted, checked=not deleted)
            taken.add(label.lower())
        for name in presets:
            if name.lower() not in taken:
                self._add(name, None, False, checked=name in checked)
                taken.add(name.lower())
        row = QHBoxLayout()
        self.new_name = QLineEdit()
        self.new_name.setPlaceholderText("Add a category, e.g. Groom")
        add = QPushButton("Add")
        add.clicked.connect(self._add_typed)
        self.new_name.returnPressed.connect(self._add_typed)
        row.addWidget(self.new_name, 1)
        row.addWidget(add)
        layout.addLayout(row)
        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        layout.addWidget(self.problem)

    def _add(self, label: str, record_id: str | None, deleted: bool, checked: bool) -> None:
        count = self.counts.get(record_id or "", 0)
        extra = (
            "  (deleted)"
            if deleted
            else (f"  ({count} work{'s' if count != 1 else ''})" if count else "")
        )
        box = QCheckBox(label + extra)
        if count:
            box.setToolTip(f"{count} live work{'s' if count != 1 else ''} in it")
        box.setChecked(checked)
        index = len(self.boxes)
        self.grid.addWidget(box, index // 3, index % 3)
        self.boxes.append((box, record_id, deleted))

    def name_of(self, box: QCheckBox) -> str:
        return box.text().split("  (")[0]

    def _add_typed(self) -> None:
        name = self.new_name.text().strip()
        if not name:
            return
        problem = name_problem(name, "category name")
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))
        if problem:
            return
        for box, _id, _deleted in self.boxes:
            if box.text().split("  (")[0].lower() == name.lower():
                box.setChecked(True)
                break
        else:
            self._add(name, None, False, checked=True)
        self.new_name.clear()

    def emptied(self) -> list[tuple[str, int]]:
        """``(name, works)`` of each live category unticked that holds works."""
        return [
            (self.name_of(box), self.counts[record_id])
            for box, record_id, deleted in self.boxes
            if record_id and not deleted and not box.isChecked() and self.counts.get(record_id)
        ]

    def changes(self) -> dict[str, list]:
        """``{"create": [names], "delete": [ids], "restore": [ids]}``."""
        out: dict[str, list] = {"create": [], "delete": [], "restore": []}
        for box, record_id, deleted in self.boxes:
            name = box.text().split("  (")[0]
            if record_id is None:
                if box.isChecked():
                    out["create"].append(name)
            elif deleted and box.isChecked():
                out["restore"].append(record_id)
            elif not deleted and not box.isChecked():
                out["delete"].append(record_id)
        return out


def _presets(
    subproject_type: str | None, categories: dict[str, Any] | None = None
) -> tuple[list[str], list[str]]:
    """Category presets and the ones ticked by default, for a subproject's type.

    ``categories`` are the project's category definitions (Settings > Categories:
    ``{name: {type, archived, ticked}}``). As in TM4's New Task, the live ones of the
    subproject's kind (asset or shot) and those for any task come ticked, unless Settings
    says not to (TM5-194); the other kind's are offered unticked. Without definitions,
    TM4's defaults.
    """
    kind = "shot" if str(subproject_type or "").strip().lower() in SHOT_TYPES else "asset"
    if categories is None:
        if kind == "shot":
            return [*SHOT_CATEGORIES, *ASSET_CATEGORIES], [
                "Layout",
                "Animation",
                "Lighting",
                "Comp",
            ]
        return [*ASSET_CATEGORIES, *SHOT_CATEGORIES], ["Model", "Rig", "LookDev"]
    fitting = category_names(categories, kind=kind)
    rest = [name for name in category_names(categories) if name not in fitting]
    return [*fitting, *rest], ticked_categories(categories, kind)


class StructureActions:
    def category_definitions(self: MainWindow) -> dict[str, Any] | None:
        """The open project's categories (Settings > Categories), or None when they cannot
        be read (an older DCC sidecar): New Task then offers TM4's."""
        try:
            resolved = self.api.raw("settings.get", handle=self.api.handle)
        except HubError:
            return None
        return {
            i["key"]: i["value"] for i in resolved.get("items", []) if i["section"] == "categories"
        }

    def connect_structure_signals(self: MainWindow) -> None:
        tree = self.tree_panel
        tree.new_subproject.connect(self.new_subproject)
        tree.new_task.connect(self.new_task)
        tree.new_category.connect(self.new_category)
        tree.edit_node.connect(self.edit_node)
        tree.edit_metadata.connect(self.edit_metadata)
        tree.resolve_conflict.connect(self.resolve_conflict)
        tree.next_conflict.connect(self.show_next_conflict)
        tree.nodes_changed.connect(self.load_conflicts)
        tree.nodes_changed.connect(self.update_tracker_ui)
        tree.delete_node.connect(self.delete_node)
        tree.restore_node.connect(self.restore_node)
        tree.omit_node.connect(lambda node: self.omit_record(node, "task"))
        tree.revive_node.connect(lambda node: self.revive_record(node))
        tree.open_in_tracker.connect(lambda node, name: self.open_in_tracker(node["id"], name))

    def _where(self: MainWindow, node: dict[str, Any] | None) -> str:
        crumbs = self.breadcrumb(node["id"]) if node and node["kind"] != "project" else ""
        name = getattr(self, "_project_name", "")
        return f"In {name}" + (f" / {crumbs}" if crumbs else "")

    def new_subproject(self: MainWindow, parent: dict[str, Any] | None) -> None:
        """New Subproject, with its name checked as it is typed, what its type drives, and
        its metadata set in the same dialog (TM5-158), written right after it is made."""
        from tik_manager5_hub.views.metadata_dialog import MetadataEditor

        parent = parent or self.tree_panel.root_node()
        if parent is None:
            return
        dialog = FormDialog(self, "New Subproject", self._where(parent), action="Create")
        dialog.add_name(
            "name", "Name", placeholder="SH0030, Hero, Props...", what="subproject name"
        )
        combo = dialog.add_choice(
            "type", "Type", [(t, t) for t in SUBPROJECT_TYPES], "asset", editable=True
        )
        hint = dialog.add_hint("type_hint", type_hint("asset"))
        combo.currentTextChanged.connect(lambda text: hint.setText(type_hint(text)))
        toggle = QPushButton("Set its metadata now \u25b8")
        toggle.setObjectName("metadata_toggle")
        toggle.setCheckable(True)
        set_role(toggle, "small")
        toggle.setToolTip(
            "Give the subproject its own fps, resolution, frame range or any key, starting "
            "from what it inherits"
        )
        line = QHBoxLayout()
        line.addWidget(toggle)
        line.addStretch(1)
        dialog.body.addLayout(line)
        editor = MetadataEditor(self.api, parent["id"])
        editor.inherit_only = True
        editor.hide()
        editor.changed.connect(dialog.recheck)
        dialog.add_widget(editor)
        dialog.metadata_editor = editor
        state = {"loaded": False}

        def show_metadata(on: bool) -> None:
            if on and not state["loaded"]:
                try:
                    editor.load()
                except HubError as exc:
                    dialog.show_problem(f"Could not read the inherited metadata: {exc.message}")
                    toggle.setChecked(False)
                    return
                state["loaded"] = True
            editor.setVisible(on)
            toggle.setText("Set its metadata now \u25be" if on else "Set its metadata now \u25b8")
            dialog.setMinimumWidth(640 if on else 460)
            dialog.adjustSize()

        toggle.toggled.connect(show_metadata)
        dialog.validate = lambda d: editor.problem_text() if state["loaded"] else ""

        def apply(d):
            created = self.api.call(
                "create.subproject",
                parent_id=parent["id"],
                name=d.value("name").strip(),
                subproject_type=str(d.value("type")).strip() or "asset",
            )
            if state["loaded"] and editor.has_changes:
                editor.record_id = created["id"]
                try:
                    editor.apply()
                except HubError as exc:
                    raise HubError(
                        f"Created the subproject, but its metadata was not all set: "
                        f"{exc.message}. Edit Metadata sets the rest.",
                        exc.type,
                        exc.data,
                    ) from exc
            return created

        dialog.apply = apply
        if dialog.exec() == QDialog.DialogCode.Accepted:
            created = dialog.result_value or {}
            self.reload_and_select(created.get("id"))
            self.set_status(f"Created subproject {dialog.value('name').strip()}")

    def new_task(self: MainWindow, parent: Any) -> None:
        """New Task under a subproject, at the project's root, or (a list) in several
        subprojects at once: TM4's New Task (Multiple Selection), checked as one batch so
        a name taken in one of them creates nothing anywhere (TM5-157)."""
        parents = [p for p in (parent if isinstance(parent, list) else [parent]) if p]
        parents = [p for p in parents if p["kind"] in ("project", "subproject")]
        if not parents:
            self.set_status("Pick a subproject, or nothing for the project root.", error=True)
            return
        several = len(parents) > 1
        where = (
            f"In {len(parents)} subprojects: "
            + ", ".join(self.breadcrumb(p["id"]) for p in parents[:6])
            + (" ..." if len(parents) > 6 else "")
            if several
            else self._where(parents[0])
        )
        if not several and parents[0]["kind"] == "project":
            where += " (the project root)"
        dialog = FormDialog(
            self,
            "New Task" + (f" in {len(parents)} Subprojects" if several else ""),
            where,
            action="Create",
        )
        dialog.add_name("name", "Name", placeholder="model, anim, light...", what="task name")
        presets, ticked = _presets(parents[0].get("type"), self.category_definitions())
        dialog._label("Categories")
        picker = CategoryPicker(presets, ticked)
        dialog.add_widget(picker)

        def apply(d):
            name = d.value("name").strip()
            categories = picker.changes()["create"]
            if not several:
                return self.api.call(
                    "create.task", parent_id=parents[0]["id"], name=name, categories=categories
                )
            try:
                made = self.api.call(
                    "create.tasks",
                    parent_ids=[p["id"] for p in parents],
                    name=name,
                    categories=categories,
                )
            except HubError as exc:
                problems = exc.data.get("problems") or []
                if not problems:
                    raise
                lines = [
                    f"{self.breadcrumb(p.get('record_id')) or 'the project'}: {p.get('message')}"
                    for p in problems
                ]
                raise HubError(
                    "Nothing was created. " + "; ".join(lines), exc.type, exc.data
                ) from exc
            return (made.get("tasks") or [None])[0]

        dialog.apply = apply
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.reload_and_select((dialog.result_value or {}).get("id"))
            name = dialog.value("name").strip()
            self.set_status(
                f"Created task {name} in {len(parents)} subprojects"
                if several
                else f"Created task {name}"
            )

    def new_category(self: MainWindow, task: dict[str, Any]) -> None:
        dialog = FormDialog(self, "New Category", self._where(task), action="Create")
        dialog.add_name("name", "Name", placeholder="Model, Animation...", what="category name")
        dialog.apply = lambda d: self.api.call(
            "create.category", task_id=task["id"], name=d.value("name").strip()
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.reload_and_select((dialog.result_value or {}).get("id"))
            self.set_status(f"Created category {dialog.value('name').strip()}")

    def edit_node(self: MainWindow, node: dict[str, Any]) -> None:
        kind = node["kind"]
        dialog = FormDialog(self, f"Edit {kind.title()}", self._where(node), action="Save")
        name = dialog.add_name("name", "Name", str(node.get("label", "")), what=f"{kind} name")
        locked = str(node.get("locked_by") or "")
        dialog.add_hint(
            "hint",
            f"Managed by {locked}: rename it, change its type or its categories there, then sync."
            if locked
            else "Renaming changes the name shown everywhere. Folders on disk keep the name "
            "they were created with.",
        )
        name.setEnabled(not locked)
        picker = None
        if kind == "subproject":
            combo = dialog.add_choice(
                "type",
                "Type",
                [(t, t) for t in SUBPROJECT_TYPES],
                node.get("type") or "asset",
                editable=True,
            )
            combo.setEnabled(not locked)
        if kind == "task":
            try:
                everything = self.api.call("project.tree", include_deleted=True)["nodes"]
            except HubError as exc:
                self.fail(exc)
                return
            existing = [
                (str(n.get("label", "")), n["id"], bool(n.get("deleted")))
                for n in everything
                if n["kind"] == "category" and n["parent_id"] == node["id"]
            ]
            mine = {e[1] for e in existing}
            counts: dict[str, int] = {}
            for n in everything:
                if n["kind"] == "work" and n["parent_id"] in mine and not n.get("deleted"):
                    counts[n["parent_id"]] = counts.get(n["parent_id"], 0) + 1
            parent = next((n for n in self.nodes if n["id"] == node.get("parent_id")), None)
            presets, _ticked = _presets((parent or {}).get("type"), self.category_definitions())
            dialog._label("Categories")
            picker = CategoryPicker(presets, (), existing, counts=counts)
            picker.setEnabled(not locked)
            dialog.add_widget(picker)

        def apply(d):
            if picker is not None and picker.emptied():
                # Warn before a category that holds works leaves the task (TM5-158).
                listed = ", ".join(
                    f"{n} ({c} work{'s' if c != 1 else ''})" for n, c in picker.emptied()
                )
                if not confirm(
                    self,
                    "Remove categories with works?",
                    f"Remove {listed} from {node.get('label', '')}?",
                    "Their works leave the task's lists for everyone. No file is touched, "
                    "and ticking the category again (Show deleted) brings them back.",
                    action="Remove",
                    danger=True,
                ):
                    raise HubError("Nothing was saved. Tick the categories again to keep them.")
            label = d.value("name").strip()
            if label != node.get("label"):
                self.api.call("structure.rename", record_id=node["id"], label=label)
            if kind == "subproject":
                new_type = str(d.value("type")).strip()
                if new_type and new_type != node.get("type"):
                    self.api.call(
                        "subproject.set_type", subproject_id=node["id"], subproject_type=new_type
                    )
            if picker is not None:
                changes = picker.changes()
                for record_id in changes["delete"]:
                    self.api.call("structure.delete", record_id=record_id)
                for record_id in changes["restore"]:
                    self.api.call("structure.restore", record_id=record_id)
                for name in changes["create"]:
                    self.api.call("create.category", task_id=node["id"], name=name)
            return label

        dialog.apply = apply
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.reload_and_select(node["id"])
            self.set_status(f"Saved {dialog.result_value}")

    def edit_metadata(self: MainWindow, node: dict[str, Any] | None = None) -> None:
        """Edit Metadata on a project, subproject or task (the project when ``node`` is
        None)."""
        node = node or self.tree_panel.root_node()
        if node is None:
            return
        status = edit_metadata(self, node, self._where(node))
        if status:
            self.set_status(status)

    # Production trackers (docs/decisions/0005, 0008) ----------------------------------

    def tracker_links(self: MainWindow) -> list[dict[str, Any]]:
        """The trackers the open project is linked to (from its tree node, no network)."""
        root = self.tree_panel.root_node() if self.api.is_open else None
        return list((root or {}).get("trackers") or [])

    def open_in_tracker(self: MainWindow, record_id: str, tracker: str) -> str:
        """Open a record's page on a linked tracker in the browser (TM5-146): built from
        its links, so it needs no sign-in. Returns the address ("" when none)."""
        label = next((t["label"] for t in self.tracker_links() if t["tracker"] == tracker), "")
        try:
            found = self.api.raw("tracker.entity_url", handle=self.api.handle, record_id=record_id)
        except HubError as exc:
            self.set_status(f"Could not find it on {label or tracker}: {exc.message}")
            return ""
        url = next((u["url"] for u in found.get("urls", []) if u["tracker"] == tracker), "")
        if not url:
            self.set_status(f"Not linked to {label or tracker}: sync first.")
            return ""
        QDesktopServices.openUrl(QUrl(url))
        self.set_status(f"Opened {url}")
        return url

    def add_tracker_menu(self: MainWindow, menu: QMenu, record_id: str, what: str = "") -> None:
        """Open in <tracker> for each tracker the project is linked to."""
        links = self.tracker_links()
        if links:
            menu.addSeparator()
        for link in links:
            menu.addAction(
                f"Open {what}in {link['label']}",
                lambda n=link["tracker"]: self.open_in_tracker(record_id, n),
            )

    def update_tracker_ui(self: MainWindow) -> None:
        links = self.tracker_links()
        if links:
            self.sync_button.setText(f"Sync with {links[0]['label']}")
        self.sync_button.setVisible(bool(links))

    def sync_tracker(self: MainWindow, tracker: str = "") -> None:
        """Sync with the linked tracker: a dry run to look at, then Apply."""
        from tik_manager5_hub.views.trackers import SyncDialog

        links = self.tracker_links()
        link = next((x for x in links if x["tracker"] == tracker), links[0] if links else None)
        if link is None:
            self.open_settings("project/tracker")
            return
        dialog = SyncDialog(self.api, link["tracker"], link["label"], self.background, parent=self)
        dialog.start()
        dialog.exec()
        if dialog.synced:
            self.reload()
            self.set_status(dialog.status_text())

    # Conflicts (docs/decisions/0003) ---------------------------------------------------

    def load_conflicts(self: MainWindow) -> None:
        """Read the project's conflicts off the UI thread: the line under the tree and the
        conflicted nodes' tooltips."""
        if not self.api.is_open:
            self.project_conflicts = []
            self.tree_panel.set_conflicts("", {})
            return
        if not getattr(self, "_first_view_shown", True):
            self.after_first_view(self.load_conflicts)  # the versions are read first
            return
        root = self.api.project_root

        def done(result):
            if self.api.project_root != root:
                return
            self.project_conflicts = result["conflicts"]
            texts: dict[str, list[str]] = {}
            for conflict in self.project_conflicts:
                texts.setdefault(conflict["target_id"], []).append(conflict["text"])
            self.tree_panel.set_conflicts(summary_text(len(self.project_conflicts)), texts)

        # Without the list the badges still show, from the nodes' own conflict fields.
        self.background.run(lambda: self.api.call("conflicts.list"), done, lambda _exc: None)

    def resolve_conflict(self: MainWindow, target: dict[str, Any], what: str = "") -> None:
        """Resolve Conflict on a tree node, work, work version, publish version or an entry
        of ``conflicts.list``."""
        record_id = target.get("target_id") or target["id"]
        if not what:
            kind = str(target.get("kind", "")).replace("_", " ")
            label = target.get("number_text") or target.get("label", "")
            what = f"the {kind} \u201c{label}\u201d"
        status = resolve_conflicts(self, record_id, what)
        if status is None:
            return
        self.reload()
        if target.get("kind") in ("work_version", "publish_version"):
            self.refresh_versions(record_id)
        self.set_status(status)

    def show_next_conflict(self: MainWindow) -> None:
        """The line under the tree: show the next conflicted record and offer to resolve it."""
        conflicts = getattr(self, "project_conflicts", [])
        if not conflicts:
            return
        self._next_conflict = getattr(self, "_next_conflict", 0)
        conflict = conflicts[self._next_conflict % len(conflicts)]
        self._next_conflict += 1
        kind, record_id = conflict["kind"], conflict["target_id"]
        if kind == "publish_version":
            publish = next((n for n in self.nodes if n["id"] == conflict.get("parent_id")), None)
            if publish is not None:
                self.reveal_work(publish["parent_id"], record_id, tab=1)
        elif kind != "project":
            self.focus_record(record_id)
        self.resolve_conflict(conflict)

    def delete_impact(self: MainWindow, record_id: str) -> dict[str, int]:
        try:
            return self.api.call("records.delete_impact", record_id=record_id)["counts"]
        except HubError:
            return {}

    def confirm_delete(
        self: MainWindow,
        title: str,
        question: str,
        detail: str,
        run,
        *,
        typed: str = "",
    ) -> bool:
        """Ask before a delete, with a reason kept with it (TM5-148). ``typed``: the name
        to type first, for deletes that hide publishes other people may use."""
        dialog = FormDialog(self, title, question, action="Delete", danger=True)
        card = QFrame()
        set_role(card, "card")
        lay = QVBoxLayout(card)
        text = QLabel(detail)
        text.setWordWrap(True)
        lay.addWidget(text)
        dialog.add_widget(card)
        dialog.add_text("reason", "Why", "", "Optional, kept with the delete")
        if typed:
            dialog.add_text("typed", "Type its name to confirm", "", typed)
            dialog.validate = lambda d: (
                "" if d.value("typed").strip() == typed else f"Type {typed} to delete it."
            )
        dialog.apply = lambda d: run(d.value("reason").strip())
        return dialog.exec() == QDialog.DialogCode.Accepted

    def delete_node(self: MainWindow, node: dict[str, Any]) -> None:
        label = str(node.get("label", ""))
        counts = self.delete_impact(node["id"])
        if self.confirm_delete(
            f"Delete {node['kind']}",
            f"Delete {label} and everything under it?",
            f"{impact_text(counts)} It leaves the tree for everyone. No file on disk is "
            "touched, and Show deleted brings it back with Restore.",
            lambda reason: self.api.call("structure.delete", record_id=node["id"], reason=reason),
            typed=label if counts.get("publish_version") else "",
        ):
            self.reload()
            self.set_status(f"Deleted {label}")

    def restore_with_parents(self: MainWindow, method: str, params: dict[str, Any], label: str):
        """Restore; under a deleted parent, offer to restore the parents too (TM4's
        Resurrect). Returns the call's result, or None when it did not happen."""
        try:
            return self.api.call(method, **params)
        except HubError as exc:
            if exc.type != "ParentDeleted":
                self.fail(exc, f"Could not restore {label}")
                return None
            question = exc.message[:1].upper() + exc.message[1:]
        if not confirm(
            self,
            "Restore with parents",
            f"Restore {label} and the deleted items above it?",
            f"{question.split(':')[0]}. Restoring brings those back too.",
            action="Restore all",
        ):
            return None
        try:
            return self.api.call(method, **params, with_parents=True)
        except HubError as exc:
            self.fail(exc, f"Could not restore {label}")
            return None

    def restore_node(self: MainWindow, node: dict[str, Any]) -> None:
        label = str(node.get("label", ""))
        if self.restore_with_parents("structure.restore", {"record_id": node["id"]}, label):
            self.reload_and_select(node["id"])
            self.set_status(f"Restored {label}")

    def omit_record(self: MainWindow, target: dict[str, Any], kind: str, label: str = "") -> bool:
        """Omit a task, work or publish (TM5-147), asking why. ``target`` has its ``id``."""
        label = label or str(target.get("label", ""))
        dialog = FormDialog(
            self,
            f"Omit {kind}",
            f"Omit {label}? It is struck through and hidden until Show omitted; its files "
            "and history stay, and Revive brings it back.",
            action="Omit",
        )
        dialog.add_text("reason", "Why", "")
        dialog.apply = lambda d: self.api.call(
            "records.omit", record_id=target["id"], reason=d.value("reason").strip()
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        self.reload()
        self.set_status(f"Omitted {label}")
        return True

    def revive_record(self: MainWindow, target: dict[str, Any], label: str = "") -> bool:
        label = label or str(target.get("label", ""))
        try:
            self.api.call("records.revive", record_id=target["id"])
        except HubError as exc:
            self.fail(exc, f"Could not revive {label}")
            return False
        self.reload()
        self.set_status(f"Revived {label}")
        return True

    def reload_and_select(self: MainWindow, node_id: str | None) -> None:
        self.reload()
        if node_id:
            self.tree_panel.select(node_id)


class VersionActions:
    def view_file(self: MainWindow, path: str) -> None:
        """Open a published file in the viewer the user set for its type (Settings >
        Viewers), else in the program the system opens it with."""
        from tik_manager5_hub.studio_defaults import viewers

        if not path or not os.path.exists(path):
            self.set_status("The file is missing on disk.", error=True)
            return
        try:
            # Yours, else the studio's (TM5-172), per file type.
            used = open_with_viewer(path, viewers(self.api))
        except OSError as exc:
            self.fail(exc, "Could not open the viewer")
            return
        self.set_status(f"Opened {os.path.basename(path)} with {used}")

    def reveal_path(self: MainWindow, path: str) -> None:
        if not path:
            return
        try:
            reveal(path)
        except OSError as exc:
            self.fail(exc, "Could not open the folder")

    def open_version(self: MainWindow, version: dict[str, Any] | None) -> None:
        work = self.works_panel.selected_work()
        if version is None or work is None:
            return
        if version["kind"] == "publish_version":
            if self.api.dcc:
                self.import_publish(version, False)
            else:
                self.reveal_path(version.get("folder") or "")
            return
        if self.api.dcc and normalise_dcc(work.get("dcc")) == normalise_dcc(
            self.api.dcc.get("name")
        ):
            self.load_in_dcc(work, version)
            return
        scene = version.get("abs_path") or ""
        dcc = normalise_dcc(work.get("dcc"), scene)
        if not scene or not os.path.exists(scene):
            self.set_status("The scene file is missing on disk.", error=True)
            return
        if not dcc or dcc == "standalone" or not is_known_dcc(dcc):
            # A file in the viewer set for its type; a folder work in the file browser. So
            # do works of an application Tik Manager does not drive (TM4's Photoshop ones).
            if os.path.isfile(scene):
                self.view_file(scene)
            else:
                self.reveal_path(scene)
            return
        body = (version.get("record") or {}).get("body") or {}
        # The DCC's launch profile, version constraint and attach (TM5-174), as Launch.
        if self.launch(
            work["id"], dcc=dcc, scene=scene, scene_version=body.get("dcc_version") or None
        ):
            self.set_status(f"Opening {work.get('label')} {version['number_text']} in {dcc}")

    def edit_notes(self: MainWindow, version: dict[str, Any]) -> None:
        dialog = FormDialog(
            self,
            "Edit notes",
            f"{(self.works_panel.selected_work() or {}).get('label', '')} "
            f"{version.get('number_text', '')}. Earlier notes are kept in the history.",
            action="Save",
        )
        dialog.add_notes("notes", "Notes", str(version.get("notes") or ""))
        dialog.validate = lambda d: (
            "" if d.value("notes").strip() != str(version.get("notes") or "").strip() else " "
        )
        dialog.apply = lambda d: self.api.call(
            "notes.add", record_id=version["id"], text=d.value("notes").strip()
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.refresh_versions(version["id"])
            self.set_status("Saved the notes")

    def resolve_review_note(self: MainWindow, version_id: str, note_id: str, answered: bool):
        """Tick a review note as answered, by hand, or reopen it."""
        self._write_review(
            version_id, note_id, "reviews.resolve", note_ids=[note_id], reopen=not answered
        )

    def reply_to_review_note(
        self: MainWindow, version_id: str, review_id: str, note_id: str, text: str
    ):
        self._write_review(
            version_id, note_id, "reviews.note", review_id=review_id, text=text, reply_to=note_id
        )

    def _write_review(self: MainWindow, version_id: str, note_id: str, method: str, **params):
        """Write to a review off the UI thread, then read the versions again (the row says
        how many notes are open). The details' Review block says why it was refused."""
        api = self.api

        def done(_result):
            block = self.details.review_of(version_id)
            if block is not None:
                block.written(note_id, reply=method == "reviews.note")
            if self.api is api and any(
                v["id"] == version_id for v in self.works_panel._all_versions
            ):
                self.refresh_versions()

        def failed(exc):
            block = self.details.review_of(version_id)
            if block is not None:
                block.refused(note_id, exc.message if isinstance(exc, HubError) else str(exc))
            else:
                self.fail(exc, "Could not write to the review")

        self.background.run(lambda: api.call(method, **params), done, failed)

    def set_live(self: MainWindow, version: dict[str, Any]) -> None:
        try:
            self.api.call("publish_versions.set_live", publish_version_id=version["id"])
        except HubError as exc:
            self.fail(exc, "Could not set it live")
            return
        self.refresh_versions(version["id"])
        self.set_status(f"{version['number_text']} is live")

    def promote(self: MainWindow, version: dict[str, Any]) -> None:
        """Promote a publish version, after asking: it reaches every scene that follows
        PROMOTED."""
        number = str(version.get("number_text") or "")
        detail = "Works that follow PROMOTED will switch to it."
        count = self.details.used_by_count if self.details._shown_id == version.get("id") else None
        if count:
            detail += f" {count} work{'s' if count != 1 else ''} use this publish."
        if not confirm(self, "Promote", f"Promote {number}?", detail, action="Promote"):
            return
        try:
            self.api.call("publish_versions.promote", publish_version_id=version["id"])
        except HubError as exc:
            self.fail(exc, "Could not promote it")
            return
        self.refresh_versions(version["id"])
        self.set_status(f"Promoted {version['number_text']}")

    # -- thumbnails (TM5-151) --------------------------------------------------------------

    def can_capture_thumbnail(self: MainWindow) -> bool:
        return bool((self.api.dcc or {}).get("can_capture_thumbnail"))

    def add_thumbnail_menu(self: MainWindow, menu: QMenu, version: dict[str, Any]) -> None:
        """View Thumbnail and TM4's Replace Thumbnail entries for a version."""
        menu.addAction("View Thumbnail", lambda: self.view_thumbnail(version))
        replace = menu.addMenu("Replace Thumbnail")
        replace.setEnabled(not version.get("deleted"))
        self.add_replace_thumbnail(replace, version)

    def add_replace_thumbnail(self: MainWindow, menu: QMenu, version: dict[str, Any]) -> None:
        """Every way to replace a thumbnail. Re-take shows even without a DCC, greyed,
        so the artist learns it is there."""
        menu.setToolTipsVisible(True)
        if self.can_capture_thumbnail():
            name = display_name(self.api.dcc.get("name"))
            menu.addAction(
                f"Re-take from the {name} View", lambda: self.replace_thumbnail(version, "viewport")
            )
        else:
            retake = menu.addAction("Re-take from the DCC View")
            retake.setEnabled(False)
            retake.setToolTip("Open the hub from Maya, Houdini or another DCC to capture its view")
        menu.addAction(
            "Snapshot a Screen Region...", lambda: self.replace_thumbnail(version, "screen")
        )
        menu.addAction(
            "Use an Image or GIF File...", lambda: self.replace_thumbnail(version, "file")
        )
        paste = menu.addAction("Paste Image", lambda: self.replace_thumbnail(version, "clipboard"))
        paste.setEnabled(bool(clipboard_file()) or not clipboard_image().isNull())

    def thumbnail_menu(self: MainWindow, version: dict[str, Any]) -> QMenu:
        """The right-click menu on the details' thumbnail."""
        menu = QMenu(self)
        menu.addAction("View Full Frame", lambda: self.view_thumbnail(version))
        if not version.get("deleted"):
            menu.addSeparator()
            self.add_replace_thumbnail(menu, version)
        return menu

    def show_thumbnail_menu(self: MainWindow, version: dict[str, Any], at: QPoint) -> None:
        self.thumbnail_menu(version).exec(at)

    def thumbnail_caption(self: MainWindow, version: dict[str, Any]) -> str:
        """Who captured the shown thumbnail, when and how."""
        how = {
            "saved": "saved with the version",
            "published": "captured at publish",
            "viewport": "from the view",
            "screen": "from a screen region",
            "file": "from a file",
            "clipboard": "pasted",
        }
        try:
            found = self.api.call("records.thumbnails", record_id=version["id"])["thumbnails"]
        except HubError:
            return ""
        current = next((t for t in found if t.get("current")), None)
        if current is None:
            return ""
        earlier = len(found) - 1
        older = f", {earlier} earlier kept" if earlier else ""
        return (
            f"{how.get(current['source'], current['source'])}, by {current['by']}, "
            f"{local_time(current['at'])}{older}"
        )

    def view_thumbnail(self: MainWindow, version: dict[str, Any] | None = None) -> Lightbox | None:
        """The lightbox on ``version`` (the selected one), stepping through the list."""
        version = version or self.works_panel.selected_version()
        if version is None:
            return None
        view = self.works_panel.versions
        listed = [view.item(i).data(ITEM_ROLE) for i in range(view.count())]
        listed = [v for v in listed if v] or [version]
        work = (self.works_panel.selected_work() or {}).get("label", "")
        items = [
            {
                "path": v.get("thumb", v.get("thumbnail_path")),
                "title": f"{work} {v.get('number_text', '')}".strip(),
                "version": v,
            }
            for v in listed
        ]
        start = next((i for i, v in enumerate(listed) if v["id"] == version["id"]), 0)
        box = Lightbox(
            items, start, lambda item: self.thumbnail_caption(item["version"]), parent=self
        )
        box.exec()
        box.deleteLater()  # freed on the next event-loop pass; nothing keeps a closed lightbox
        return box

    def thumbnail_folder(self: MainWindow) -> str:
        """Where the file picker opens: the folder last picked from, else Pictures. Never
        the hub's working folder, which inside a DCC is the DCC's install folder."""
        if self._thumbnail_folder:
            return self._thumbnail_folder
        pictures = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
        return pictures or os.path.expanduser("~")

    def replace_thumbnail(
        self: MainWindow, version: dict[str, Any], source: str, path: str = ""
    ) -> bool:
        """TM4's Replace Thumbnail: from the DCC's view, a screen region, a file (``path``
        when one was dropped, else picked) or the clipboard. The old image is kept; the
        new one is copied in beside it."""
        temporary = None
        if source == "clipboard" and clipboard_file():
            path = clipboard_file()  # a copied file, kept as it is (an animated GIF plays)
        try:
            if source == "viewport":
                _ok(self.ask_dcc("dcc.capture_thumbnail", record_id=version["id"]))
            else:
                if source == "screen" or (source == "clipboard" and not path):
                    image = grab_region(self.window()) if source == "screen" else clipboard_image()
                    if image is None or image.isNull():
                        if source == "clipboard":
                            self.set_status("There is no image on the clipboard", error=True)
                        return False
                    path = temporary = save_jpeg(image, size=self.thumbnail_size)
                else:
                    if not path:
                        path, _filter = QFileDialog.getOpenFileName(
                            self,
                            "Replace the thumbnail with",
                            self.thumbnail_folder(),
                            "Images and GIFs (" + " ".join(f"*{ext}" for ext in PICKABLE) + ")",
                        )
                    if not path:
                        return False
                    self._thumbnail_folder = os.path.dirname(path)
                    try:
                        path, made = prepare_image(path, self.thumbnail_size)
                    except ValueError as exc:
                        self.set_status(str(exc), error=True)
                        return False
                    temporary = path if made else None
                self.api.call(
                    "records.replace_thumbnail",
                    record_id=version["id"],
                    source_path=path,
                    source=source,
                )
        except HubError as exc:
            self.fail(exc, "Could not replace the thumbnail")
            return False
        finally:
            if temporary:
                try:
                    os.remove(temporary)
                except OSError:
                    pass
        self.refresh_versions(version["id"])
        self.set_status(f"Replaced the thumbnail of {version.get('number_text', '')}")
        return True

    def refresh_versions(self: MainWindow, select: str | None = None) -> None:
        work = self.works_panel.selected_work()
        self.on_work_selected(work, select_version=select)

    def _delete_or_restore_version(self: MainWindow, version: dict[str, Any]) -> None:
        kind = version["kind"]
        param = "work_version_id" if kind == "work_version" else "publish_version_id"
        what = (
            f"{(self.works_panel.selected_work() or {}).get('label', '')} {version['number_text']}"
        )
        if version.get("deleted"):
            if self.restore_with_parents(f"{kind}s.restore", {param: version["id"]}, what):
                self.reload()
                self.refresh_versions(version["id"])
                self.set_status(f"Restored {what}")
            return
        if kind == "publish_version":
            detail = (
                "Anything that loads it keeps its path, but it leaves every list. Its files "
                "stay on disk until purged; Delete Permanently removes them now."
            )
        elif version.get("published"):
            detail = "It was published: the publish versions made from it stay."
        else:
            detail = "It is hidden for everyone; its files stay on disk."
        if self.confirm_delete(
            "Delete version",
            f"Delete {what}?",
            f"{detail} Show deleted brings it back.",
            lambda reason: self.api.call(
                f"{kind}s.delete", **{param: version["id"]}, reason=reason
            ),
            typed=version["number_text"] if kind == "publish_version" else "",
        ):
            self.refresh_versions(version["id"])
            self.set_status(f"Deleted {what}")

    def delete_versions(self: MainWindow, versions: list[dict[str, Any]]) -> bool:
        """Delete several versions with one confirmation (batch delete, TM5-148)."""
        live = [v for v in versions if not v.get("deleted")]
        if not live:
            return False
        work = str((self.works_panel.selected_work() or {}).get("label", ""))
        numbers = ", ".join(v["number_text"] for v in sorted(live, key=lambda v: v["number"]))
        publishes = any(v["kind"] == "publish_version" for v in live)

        def run(reason: str) -> None:
            for version in live:
                kind = version["kind"]
                param = "work_version_id" if kind == "work_version" else "publish_version_id"
                self.api.call(f"{kind}s.delete", **{param: version["id"]}, reason=reason)

        count = f"{len(live)} versions"
        if not self.confirm_delete(
            "Delete versions",
            f"Delete {count} of {work}?",
            f"{numbers}. They are hidden for everyone; their files stay on disk. Show deleted "
            "brings them back.",
            run,
            typed=count if publishes else "",
        ):
            return False
        self.refresh_versions()
        self.set_status(f"Deleted {count} of {work}")
        return True

    def work_context_menu(self: MainWindow, work: dict[str, Any], pos) -> None:
        menu = self.build_work_menu(work)
        self.gate_menu(menu, work)
        menu.exec(pos)

    def _add_omit(self: MainWindow, menu: QMenu, work: dict[str, Any]) -> None:
        """Omit or Revive the work, or on the Publish tab its publish (TM5-147)."""
        if work.get("deleted"):
            return
        label = str(work.get("label", ""))
        if self.works_panel.tab == WorksPanel.PUBLISH and work.get("publish_id"):
            target = {"id": work["publish_id"]}
            if work.get("publish_omitted"):
                menu.addAction("Revive Publish", lambda: self.revive_record(target, label))
            else:
                menu.addAction(
                    "Omit Publish...", lambda: self.omit_record(target, "publish", label)
                )
        elif work.get("status") == "omitted":
            menu.addAction("Revive Work", lambda: self.revive_record(work))
        else:
            menu.addAction("Omit Work...", lambda: self.omit_record(work, "work"))

    def build_work_menu(self: MainWindow, work: dict[str, Any]) -> QMenu:
        menu = QMenu(self)
        if work.get("conflicts"):
            menu.addAction("Resolve Conflict...", lambda: self.resolve_conflict(work))
            menu.addSeparator()
        if not work.get("deleted"):
            self.add_save_items(menu, self.category_of(work), work)
        menu.addAction("Rename...", lambda: self.rename_work(work))
        if work.get("parent_id"):
            self.add_tracker_menu(menu, work["parent_id"], "the Category ")
            menu.addSeparator()
        self._add_omit(menu, work)
        if work.get("deleted"):
            menu.addAction("Restore", lambda: self._work_state(work, "restore"))
        else:
            menu.addAction("Delete...", lambda: self._work_state(work, "delete"))
        self._add_delete_permanently(menu, [work], str(work.get("label", "")))
        self.add_locate_menu(menu, str(work.get("id") or ""), "work")  # TM5-159
        return menu

    def rename_work(self: MainWindow, work: dict[str, Any]) -> None:
        dialog = FormDialog(
            self, "Rename work", "Its folder and files keep their name.", action="Save"
        )
        dialog.add_name("name", "Name", str(work.get("label", "")), what="work name")
        dialog.apply = lambda d: self.api.call(
            "works.rename", work_id=work["id"], label=d.value("name").strip()
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.reveal_work(work["id"], tab=self.works_panel.tab)
            self.set_status(f"Renamed to {dialog.value('name').strip()}")

    def _work_state(self: MainWindow, work: dict[str, Any], verb: str) -> None:
        label = str(work.get("label", ""))
        if verb == "restore":
            if self.restore_with_parents("works.restore", {"work_id": work["id"]}, label):
                self.reload()
                self.set_status(f"Restored {label}")
            return
        counts = self.delete_impact(work["id"])
        if self.confirm_delete(
            "Delete work",
            f"Delete {label} and all its versions?",
            f"{impact_text(counts)} It is hidden for everyone; its files stay on disk. Show "
            "deleted brings it back.",
            lambda reason: self.api.call("works.delete", work_id=work["id"], reason=reason),
            typed=label if counts.get("publish_version") else "",
        ):
            self.reload()
            self.set_status(f"Deleted {label}")

    def version_context_menu(self: MainWindow, version: dict[str, Any], pos) -> None:
        menu = self.build_version_menu(version)
        self.gate_menu(menu, version)
        menu.exec(pos)

    def build_version_menu(self: MainWindow, version: dict[str, Any]) -> QMenu:
        menu = QMenu(self)
        deleted = bool(version.get("deleted"))
        if version.get("conflicts"):
            menu.addAction("Resolve Conflict...", lambda: self.resolve_conflict(version))
            menu.addSeparator()
        if version["kind"] == "work_version":
            work = self.works_panel.selected_work() or {}
            open_text = (
                f"Load in this {display_name(self.api.dcc.get('name'))}"
                if self.api.dcc
                and normalise_dcc(work.get("dcc")) == normalise_dcc(self.api.dcc.get("name"))
                else f"Open in {display_name(work.get('dcc'))}"
            )
            action = menu.addAction(open_text, lambda: self.open_version(version))
            action.setEnabled(not deleted and bool(version.get("scene_exists")))
            if self.api.dcc and normalise_dcc(work.get("dcc")) == normalise_dcc(
                self.api.dcc.get("name")
            ):
                # TM4 allowed it; outside the dependency workflow, so tucked away (TM5-181).
                testing = QMenu("For testing", menu)  # owned by the menu, not by Python
                menu.addMenu(testing)
                for mode in ("import", "reference"):
                    testing.addAction(
                        f"{mode.title()}...",
                        lambda m=mode: self.ingest_work_version(version, m),
                    ).setEnabled(not deleted)
            snapshot = menu.addAction("Publish Snapshot...", lambda: self.publish_snapshot(version))
            snapshot.setEnabled(not deleted and version.get("scene_exists") is not False)
            go_on = menu.addAction(  # TM5-160
                "Continue from This Version...", lambda: self.continue_from(version)
            )
            go_on.setEnabled(not deleted and version.get("scene_exists") is not False)
            if work and not deleted and not work.get("deleted"):  # the version's work
                menu.addSeparator()
                self.add_save_items(menu, self.category_of(work), work)
        else:
            if self.api.dcc:
                menu.addAction("Import", lambda: self.import_publish(version, False))
                menu.addAction("Reference", lambda: self.import_publish(version, True))
                menu.addSeparator()
            if self.can_work_from_publish(version):
                menu.addAction("Create Work From...", lambda: self.work_from_publish(version))
                menu.addAction("Open Read-only", lambda: self.open_read_only(version))
                menu.addSeparator()
            live = menu.addAction(live_action_text(version), lambda: self.set_live(version))
            live.setEnabled(not version.get("is_live") and not deleted)
            promote = menu.addAction("Promote", lambda: self.promote(version))
            promote.setEnabled(not version.get("is_promoted") and not deleted)
            self.add_tracker_menu(menu, version["id"])
        menu.addSeparator()
        if in_review(version):
            menu.addAction("Withdraw from Review", lambda: self.withdraw_review(version))
        else:
            send = menu.addAction("Send to Review", lambda: self.send_to_review(version))
            send.setEnabled(not deleted)
        menu.addSeparator()
        copy = self.add_locate_menu(menu, version["id"], version["kind"])  # TM5-159
        for element in version.get("elements") or ():
            path = str(element.get("abs_path") or "")
            if path:
                copy.addAction(
                    f"Element path: {element.get('role', '')}",
                    lambda p=path: QGuiApplication.clipboard().setText(p),
                )
        menu.addSeparator()
        menu.addAction("Info...", lambda: self.show_info(version))  # TM5-160
        menu.addAction("Edit notes...", lambda: self.edit_notes(version))
        menu.addAction("Dependencies...", lambda: self.show_dependencies(version))
        self.add_thumbnail_menu(menu, version)
        if version["kind"] == "work_version":
            self.add_previews_menu(menu, version)
        menu.addSeparator()
        self._add_omit(menu, self.works_panel.selected_work() or {})
        chosen = self.works_panel.selected_versions()
        if len(chosen) > 1 and any(v["id"] == version["id"] for v in chosen):
            batch = menu.addAction(
                f"Delete {len(chosen)} versions...", lambda: self.delete_versions(chosen)
            )
            batch.setEnabled(any(not v.get("deleted") for v in chosen))
            self._add_delete_permanently(
                menu, chosen, f"{len(chosen)} versions", text=f"Delete {len(chosen)} Permanently..."
            )
        else:
            menu.addAction(
                "Restore" if deleted else "Delete...",
                lambda: self._delete_or_restore_version(version),
            )
            work = str((self.works_panel.selected_work() or {}).get("label", ""))
            self._add_delete_permanently(
                menu,
                [version],
                f"{work} {version['number_text']}".strip(),
                typed=version["number_text"],
            )
        return menu

    def _add_delete_permanently(
        self: MainWindow,
        menu: QMenu,
        records: list[dict[str, Any]],
        what: str,
        *,
        typed: str = "",
        text: str = "Delete Permanently...",
    ) -> None:
        """Delete Permanently: remove the files from disk for good (purge), from a work or
        version's own menu. Greyed out once everything chosen was purged already."""
        left = [r for r in records if not ((r.get("deleted_info") or {}).get("purged"))]
        action = menu.addAction(text, lambda: self.delete_permanently(left, what, typed or what))
        action.setEnabled(bool(left))
        if not left:
            action.setToolTip("Its files were purged from disk already.")

    def delete_permanently(
        self: MainWindow, records: list[dict[str, Any]], what: str, typed: str
    ) -> bool:
        """Show what Delete Permanently removes (files, sizes, LIVE, who uses it), then
        delete and purge at once (TM5-148)."""
        from tik_manager5_hub.views.purge_dialog import DeletePermanentlyDialog

        if not records:
            return False
        dialog = DeletePermanentlyDialog(
            self.api, [r["id"] for r in records], what, typed, parent=self
        )
        if not dialog.load():
            self.fail(HubError(dialog.refusal), "Cannot delete permanently")
            return False
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        result = dialog.result_value or {}
        self.reload()
        self.refresh_versions()
        freed = human_size(result.get("freed") or 0)
        failed = result.get("failed") or []
        if failed:
            paths = ", ".join(f["path"] for f in failed)
            self.set_status(
                f"Deleted {what}; {freed} freed, but {len(failed)} files could not be removed "
                f"(in use?): {paths}. Purge Deleted Files tries again.",
                error=True,
            )
        else:
            self.set_status(f"Deleted {what} permanently: {freed} freed")
        return True

    def build_works_menu(self: MainWindow) -> QMenu:
        """The works list's empty-area menu: TM4's blank-area menu, Save New Work first."""
        menu = QMenu(self)
        self.add_save_items(menu, self.selected_category())
        return menu

    def build_new_work_menu(
        self: MainWindow, category: dict[str, Any] | None, parent: QMenu | None = None
    ) -> QMenu:
        """New Work's ways in: from a file or folder, from a scene template, or from the
        attached DCC's selection. Each says why when it cannot run here."""
        menu = QMenu("New Work", parent or self)
        menu.setToolTipsVisible(True)
        usable = bool(category) and not (category or {}).get("deleted")
        where = self.breadcrumb(category["id"]) if category else ""
        pick = "Pick a category to start the work in."
        entries = (
            ("from File...", lambda: self.work_from_file(category=category)),
            ("from Template...", lambda: self.work_from_template(category=category)),
        )
        for text, run in entries:
            action = menu.addAction(text, run)
            action.setEnabled(usable)
            action.setToolTip(where if usable else pick)
        action = menu.addAction(
            "from Selection...", lambda: self.export_selection_as_work(category=category)
        )
        action.setEnabled(usable and self.can_save_selection())
        action.setToolTip(selection_tip(self.api.dcc, self.can_save_selection(), usable))
        return menu

    def add_save_items(
        self: MainWindow,
        menu: QMenu,
        category: dict[str, Any] | None,
        work: dict[str, Any] | None = None,
    ) -> QMenu:
        """TM4's right-click saving, anywhere a work can go: Save New Work, Ingest Version
        on a work (the open scene as its next version) and New Work's other ways in. Items
        that need a DCC stay listed when none is attached, greyed, saying why. Returns the
        New Work submenu."""
        menu.setToolTipsVisible(True)
        dcc = self.api.dcc
        usable = bool(category) and not (category or {}).get("deleted")
        save = menu.addAction("Save New Work...", lambda: self.save_new_work(category=category))
        save.setEnabled(bool(dcc) and usable)
        if not dcc:
            save.setToolTip(NO_DCC_TIP)
        elif not usable:
            save.setToolTip("Pick a category to save the scene into.")
        else:
            save.setToolTip(
                f"Save the open {display_name(dcc.get('name'))} scene as v001 of a new work "
                f"in {self.breadcrumb(category['id'])}."
            )
        if work is not None and self.works_panel.tab == WorksPanel.WORKS:
            # A scene goes into a work, not a publish: the Publish tab leaves it out.
            ingest = menu.addAction("Ingest Version...", lambda: self.ingest_version(work))
            problem = ingest_problem(work, dcc)
            ingest.setEnabled(not problem)
            ingest.setToolTip(
                problem
                or f"Save the open {display_name(dcc.get('name'))} scene as the next version "
                f"of {work.get('label', 'this work')}."
            )
        new_work = self.build_new_work_menu(category, menu)
        menu.addMenu(new_work)
        menu.addSeparator()
        return new_work

    def work_from_template(
        self: MainWindow, category: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        """TM4's Create Work from Template (TM5-149): pick a scene template from the
        project's, the studio's or your own, and start a work from it in ``category`` (the
        selected one unless given)."""
        category = category or self.selected_category()
        if category is None:
            self.set_status("Pick a category first.", error=True)
            return None
        dcc = normalise_dcc(self.api.dcc.get("name")) if self.api.dcc else None
        try:
            found = self.api.call("templates.scenes", dcc=dcc, category_id=category["id"])
        except HubError as exc:
            self.fail(exc, "Could not list the scene templates")
            return None
        templates = [t for t in found["templates"] if not t.get("shadowed_by")]
        where = self.breadcrumb(category["id"])
        if not templates:
            looked = "\n".join(f["path"] for f in found["folders"])
            what = f"{display_name(dcc)} scene templates" if dcc else "scene templates"
            confirm(
                self,
                "No scene templates",
                f"There are no {what} for {where} yet.",
                "Put scene files (a lighting rig, a comp script) in one of these folders, the "
                f"first winning over the others:\n{looked}",
            )
            return None
        by_id = {t["id"]: t for t in templates}
        dialog = FormDialog(
            self,
            "New Work from Template",
            f"Copies the template in as v001 of a new work in {where}.",
            action="Create",
        )
        scopes = {"project": "this project", "studio": "the studio", "user": "yours"}
        combo = dialog.add_choice(
            "template",
            "Template",
            [
                (f"{t['label']}  ·  {display_name(t['dcc'])}  ·  {scopes[t['scope']]}", t["id"])
                for t in templates
            ],
        )
        about = dialog.add_hint("about")
        name = dialog.add_text("name", "Name", templates[0]["label"])
        dialog.add_notes("notes", "Notes", placeholder="From the template, unless you say more")
        dialog.require_notes("notes", self.notes_rule("work_version"))
        state = {"label": templates[0]["label"]}

        def describe(*_args) -> None:
            template = by_id.get(combo.currentData()) or templates[0]
            lines = [template.get("description") or "", f"From {template['path']}"]
            about.setText("\n".join(line for line in lines if line))
            if name.text() == state["label"]:
                name.setText(template["label"])
            state["label"] = template["label"]

        combo.currentIndexChanged.connect(describe)
        describe()
        dialog.validate = lambda d: "" if d.value("template") else "Pick a template."
        dialog.apply = lambda d: self.api.call(
            "works.create_from_template",
            category_id=category["id"],
            template_id=d.value("template"),
            name=d.value("name").strip(),
            notes=d.value("notes").strip(),
        )
        dialog.background = self.background
        dialog.busy_text = "Copying in..."
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.result_value:
            return None
        result = dialog.result_value
        work = result.get("work") or {}
        self.reveal_work(work.get("id"), (result.get("work_version") or {}).get("id"))
        self.set_status(f"Started {work.get('body', {}).get('name', 'the work')} from a template")
        return result

    def work_from_file(
        self: MainWindow,
        paths: list[str] | None = None,
        category: dict[str, Any] | None = None,
    ) -> None:
        """TM4's Save File as Work, Save Folder as Work and Direct Publish (TM5-107): one
        dialog for a picked path or for every file and folder dropped on the works. Each
        is copied in (verified by sha256) as its own work, one after the other in the
        background; with Publish it now, each becomes a snapshot publish too."""
        category = category or self.selected_category()
        if category is None:
            self.set_status("Pick a category first.", error=True)
            return
        paths = [p for p in (paths or []) if p]
        many = len(paths) > 1
        where = self.breadcrumb(category["id"])
        dialog = FormDialog(
            self,
            f"New Works from {len(paths)} Files" if many else "New Work from File",
            (
                f"Copies each in as v001 of its own work in {where}, named after it."
                if many
                else f"Copies the file or folder in as v001 of a new work in {where}."
            ),
            action="Create",
        )
        if many:
            names = [f"{os.path.basename(p.rstrip('/'))}  →  {work_name_for(p)}" for p in paths]
            shown = names[:8] + ([f"and {len(names) - 8} more"] if len(names) > 8 else [])
            dialog.add_hint("files", "\n".join(shown))
        else:
            dialog.add_file("file", "File or folder", folders=True).setText(
                paths[0] if paths else ""
            )
            dialog.add_text("name", "Name", placeholder="main, plate, reference...")
            if paths:
                dialog.fields["name"].setText(work_name_for(paths[0]))
        dialog.add_choice("dcc", "Application", DCC_CHOICES)
        dialog.add_text("vendor", "Delivered by", placeholder="Vendor or client (optional)")
        dialog.add_notes("notes", "Notes")
        dialog.require_notes("notes", self.notes_rule("work_version"))
        dialog.add_check("publish", "Publish it now as a snapshot (Direct Publish)")

        def validate(d):
            chosen = paths if many else [d.value("file").strip()]
            if not chosen[0]:
                return "Pick a file or a folder."
            missing = [p for p in chosen if not os.path.exists(p)]
            if missing:
                return f"{os.path.basename(missing[0])} does not exist."
            if d.value("publish") and not d.value("notes").strip():
                return "Say what it is in the notes: a publish needs them."
            return ""

        def apply(values):
            chosen = paths if many else [values.value("file").strip()]
            method = "works.direct_publish" if values.value("publish") else "works.create_from_file"
            results = []
            for number, path in enumerate(chosen, 1):
                if many:
                    text = f"Copying {number} of {len(chosen)}..."
                    self.background.on_ui(lambda t=text: dialog.ok_button.setText(t))
                name = values.value("name").strip() if not many else work_name_for(path)
                try:
                    results.append(
                        self.api.call(
                            method,
                            category_id=category["id"],
                            name=name,
                            file_path=path,
                            dcc=values.value("dcc"),
                            notes=values.value("notes").strip(),
                            vendor=values.value("vendor").strip(),
                        )
                    )
                except HubError as exc:
                    done = f" The first {len(results)} were added." if results else ""
                    raise HubError(
                        f"{os.path.basename(path)}: {exc.message}{done}", exc.type, exc.data
                    ) from exc
            return results

        dialog.validate = validate
        dialog.apply = apply
        dialog.background = self.background
        dialog.busy_text = "Copying in..."
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        results = dialog.result_value or []
        if not results:
            return
        last = results[-1]
        work = last.get("work") or {}
        published = last.get("publish_version")
        if published:
            self.reveal_work(work.get("id"), published.get("id"), tab=WorksPanel.PUBLISH)
        else:
            self.reveal_work(work.get("id"), (last.get("work_version") or {}).get("id"))
        name = work.get("body", {}).get("name", "the work")
        if many:
            verb = "Published" if published else "Added"
            self.set_status(f"{verb} {len(results)} works from the dropped files.")
        elif published:
            number = published.get("body", {}).get("number", 0)
            self.set_status(f"Published {name} v{number:03d} as a snapshot.")
        else:
            self.set_status(
                f"Created {name}"
                if last.get("created")
                else "Added it as the next version of the work with that name"
            )

    def publish_snapshot(self: MainWindow, version: dict[str, Any]) -> None:
        """TM4's Publish Snapshot: the work version's file or folder, as it is, becomes a
        publish version. Asks for notes and says what will happen first."""
        work = self.works_panel.selected_work() or {}
        path = version.get("abs_path") or ""
        number = int(version.get("number") or 0)
        dialog = FormDialog(
            self,
            "Publish Snapshot",
            f"Publishes {os.path.basename(path)} (work version v{number:03d}) as it is: no "
            "application opens it. The category's checks that need no application run "
            "first, and the copy is compared with the work version before it is recorded.",
            action="Publish",
        )
        dialog.add_notes("notes", "Notes", placeholder="What is this publish?")
        dialog.require_notes("notes", max(1, self.notes_rule("publish")))
        self._add_plan_card(dialog)
        try:
            plan = self.api.call("publish_versions.plan", work_version_id=version["id"])
        except HubError as exc:
            plan = {"ok": False, "problem": exc.message}
        dialog.validate = lambda d: self._show_plan(d, plan)
        dialog.apply = lambda values: self.api.call(
            "publish_versions.snapshot",
            work_version_id=version["id"],
            notes=values.value("notes").strip(),
        )
        dialog.background = self.background
        dialog.busy_text = "Publishing..."
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        record = (dialog.result_value or {}).get("publish_version") or {}
        self.reveal_work(work.get("id") or version.get("work_id"), record.get("id"), tab=1)
        self.set_status(
            f"Published {work.get('label') or 'the work'} "
            f"v{record.get('body', {}).get('number', 0):03d} as a snapshot of v{number:03d}."
        )


#: The Application choices of New Work from File: from the extension, or a named one.
DCC_CHOICES = (
    ("From the file", None),
    ("Standalone (no application)", "standalone"),
    ("Maya", "maya"),
    ("Houdini", "houdini"),
    ("Nuke", "nuke"),
    ("Blender", "blender"),
    ("3ds Max", "3dsmax"),
)


def work_name_for(path: str) -> str:
    """The work name a dropped file or folder gets: its name without the extension, in the
    characters work names allow (``SH010 plate.exr`` -> ``SH010_plate``)."""
    base = os.path.basename(str(path).rstrip("/\\"))
    stem = base if os.path.isdir(path) else os.path.splitext(base)[0]
    name = re.sub(r"[^A-Za-z0-9]+", "_", stem).strip("_")
    return name or "file"


#: Why a saving entry is greyed out when no DCC is attached.
NO_DCC_TIP = (
    "Needs a DCC: open the hub from Maya, Houdini, Blender, 3ds Max or Nuke (its Tik "
    "Manager menu) to save its scene here."
)


def ingest_problem(work: dict[str, Any], dcc: dict[str, Any] | None) -> str:
    """Why the open scene cannot go into ``work`` as its next version, or ""."""
    if not dcc:
        return NO_DCC_TIP
    if work.get("deleted"):
        return "This work is deleted: restore it first."
    if normalise_dcc(work.get("dcc")) != normalise_dcc(dcc.get("name")):
        # The engine's DccMismatch (TM5-155): a work keeps one application.
        return (
            f"{work.get('label', 'This work')} is a "
            f"{display_name(normalise_dcc(work.get('dcc')))} work; pick a "
            f"{display_name(dcc.get('name'))} work, or Save New Work."
        )
    return ""


def selection_tip(dcc: dict[str, Any] | None, can_save: bool, usable: bool) -> str:
    """The tooltip of New Work > from Selection."""
    if not dcc:
        return NO_DCC_TIP.replace("save its scene", "export its selection")
    if not can_save:
        return f"{display_name(dcc.get('name'))} cannot export its selection as a work yet."
    if not usable:
        return "Pick a category to start the work in."
    return (
        f"Export what is selected in {display_name(dcc.get('name'))} as v001 of a new work; "
        "the open scene stays as it is."
    )


def dcc_gone(api: Any, failures: int) -> bool:
    """Whether the DCC behind ``api`` is gone: its process has exited, or (process not
    known) it has not answered three times in a row."""
    from tik_manager5.sidecar.discovery import pid_alive

    pid = int(getattr(api, "dcc_pid", 0) or 0)
    return not pid_alive(pid) if pid else failures >= 3


class ReviewActions:
    """Sending versions for review and reviewing them (TM5-200). ``views.send_review`` is
    imported only when a dialog that needs it opens, ``views.review_window`` (and with it the
    drawing canvas and the frame cache) only when a review is opened."""

    def _send_dialog(
        self: MainWindow, options: dict[str, Any], version: dict[str, Any], **scene: Any
    ) -> SendReviewDialog:
        """The Send to Review dialog, whose Send sends ``version``."""
        from tik_manager5_hub.views.send_review import SendReviewDialog

        api = self.api
        dialog = SendReviewDialog(self, options, version, **scene)
        dialog.background = self.background
        dialog.apply = lambda _d: api.call(
            "reviews.send", version_id=version["id"], **dialog.chosen
        )
        return dialog

    def send_to_review(self: MainWindow, version: dict[str, Any]) -> bool:
        """The Send to Review dialog for a work version or publish version; True once sent."""
        number = str(version.get("number_text") or "")
        try:
            options = self.ask_dcc("reviews.send_options", version_id=version["id"])
            body = (version.get("record") or {}).get("body") or {}
            if version["kind"] == "publish_version" and not body.get("previews"):
                # Without a preview of its own, its work version's is what reviewers see.
                source = body.get("work_version_id")
                if source and not options["previews"]:
                    options["previews"] = self._previews_of(source)
        except HubError as exc:
            self._cannot_send(exc)
            return False
        if options["state"] == "in_review":  # someone sent it since the list was read
            self.refresh_versions(version["id"])
            self.set_status(f"{number} is in review already")
            return False
        work = str((self.works_panel.selected_work() or {}).get("label", ""))
        dialog = self._send_dialog(options, dict(version, label=f"{work} {number}".strip()))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        self.refresh_versions(version["id"])
        self.refresh(quiet=True)  # its task may have moved to Review
        self.set_status(f"Sent {number} for review")
        return True

    def _previews_of(self: MainWindow, version_id: str) -> list[dict[str, Any]]:
        """A publish version's work version's previews; none when they cannot be read (it
        may be deleted, or not synced yet), which does not keep the publish from being sent."""
        try:
            return self.ask_dcc("reviews.send_options", version_id=version_id)["previews"]
        except HubError:
            return []

    def _cannot_send(self: MainWindow, exc: HubError) -> None:
        """Say why what to send could not be read."""
        if exc.type == "MethodNotFound":
            self.set_status(DCC_WITHOUT_REVIEWS, error=True)
        else:
            self.fail(exc, "Could not read what to send")

    def withdraw_review(self: MainWindow, version: dict[str, Any]) -> None:
        """Take a version back out of review; the engine says who may."""
        api = self.api

        def done(_result):
            if self.api is api and any(
                v["id"] == version["id"] for v in self.works_panel._all_versions
            ):
                self.refresh_versions()
            self.load_review_queue()
            self.set_status(f"Withdrew {version.get('number_text', '')} from review")

        self.background.run(
            lambda: api.call("reviews.withdraw", version_id=version["id"]),
            done,
            lambda exc: self.fail(exc, "Could not withdraw it"),
        )

    def open_review(
        self: MainWindow,
        version_ids: list[str],
        start: str | None = None,
        note_id: str | None = None,
    ) -> None:
        """Open the review window on ``version_ids``, at ``start`` and its note ``note_id``.
        There is one review window: the one that is open is raised and moved there."""
        from tik_manager5_hub.views.review_window import ReviewWindow

        window = self.review_window
        if window is None:
            window = self.review_window = ReviewWindow(self, version_ids, start)
            window.closed.connect(self._review_closed)
        else:
            window.set_queue(version_ids, start)
        if note_id:
            window.go_to_note(note_id)
        window.show()
        window.raise_()
        window.activateWindow()
        window.setFocus()  # its keys step frames: not the note box's until it is clicked

    def review_shown(self: MainWindow, version_id: str, note_id: str = "") -> None:
        """The details' Review button: in To review the window holds the whole queue, at
        this version, as a double-click on its row; elsewhere it holds this version alone."""
        waiting = self.tree_panel.review_ids()
        ids = waiting if version_id in waiting else [version_id]
        self.open_review(ids, version_id, note_id or None)

    def _review_closed(self: MainWindow) -> None:
        self.review_window = None

    def close_review(self: MainWindow) -> bool:
        """Close the review window: what it shows is the project that is being closed. False
        when the reviewer keeps it open for what is not saved there."""
        return self.review_window is None or self.review_window.close()

    def review_written(self: MainWindow, version_id: str, decided: bool = False) -> None:
        """The review window wrote to a version's review (a note, a tick, a decision): the
        versions list, the details' Review block and To review follow. The project may have
        been closed since."""
        if not self.api.is_open:
            return
        if any(v["id"] == version_id for v in self.works_panel._all_versions):
            self.refresh_versions()
        if decided:
            self.refresh(quiet=True)  # its task may have moved; To review is read after it
        else:
            self.load_review_queue()

    def load_review_queue(self: MainWindow) -> None:
        """Read what waits for this person's review, off the UI thread, for To review, which
        is hidden for who may review nowhere here. One read at a time: asked again meanwhile,
        it reads once more after. A DCC started before artist review was installed knows no
        reviews: it is asked once."""
        if not self.api.is_open or self._api_without_reviews is self.api:
            return
        if self._queue_loading:
            self._queue_again = True
            return
        self._queue_loading, self._queue_again = True, False
        api, handle = self.api, self.api.handle

        def settled() -> bool:
            """Read again if asked to; True when the answer is still for the open project."""
            self._queue_loading = False
            current = self.api is api and api.handle == handle
            if self._queue_again or not current:
                self.load_review_queue()
            return current

        def show(result):
            if settled():
                self.tree_panel.set_queue(result["rows"] if result["may_review"] else None)

        def failed(exc):
            unknown = getattr(exc, "type", "") == "MethodNotFound"
            if unknown:
                self._api_without_reviews = api
            if not settled():
                return
            if unknown or getattr(exc, "type", "") == "PermissionDenied":
                self.tree_panel.set_queue(None)
            else:  # the last rows read stay
                self.fail(exc, "Could not read what to review")

        self.background.run(lambda: api.call("reviews.queue", handle=handle), show, failed)

    def show_review_row(self: MainWindow, row: dict[str, Any]) -> None:
        """Show the version picked in To review in the works list and the details. The row
        does not say which work it is in, so its records are asked, off the UI thread."""
        api, version_id = self.api, row["id"]
        publish = row["row"]["kind"] == "publish_version"

        def fetch():
            parent = api.call("records.get", record_id=version_id)["parent_id"]
            if publish:  # a publish version is in the work's publish
                parent = api.call("records.get", record_id=parent)["parent_id"]
            return parent

        def picked() -> bool:
            shown = self.tree_panel.selected_review()
            return self.api is api and shown is not None and shown["id"] == version_id

        def find(work_id):
            """The work, once the tree has what its tab lists: for a publish version, its
            publish too."""
            if publish and all(
                n["kind"] != "publish" or n["parent_id"] != work_id for n in self.nodes
            ):
                return None
            return next((n for n in self.nodes if n["id"] == work_id), None)

        def show(work_id):
            if not picked():
                return
            work = find(work_id)
            if work is None:  # made since the tree was read
                self.reload()
                work = find(work_id)
            if work is None:
                self._show_no_work()
                self.review_row_not_here()
                return
            self.tree_panel.place_review(version_id, work["parent_id"], work_id)
            tab = WorksPanel.PUBLISH if publish else WorksPanel.WORKS
            self._review_asked = (work_id, tab, version_id)
            self.reveal(work["parent_id"], work_id, version_id, tab)

        def failed(exc):
            if picked():
                self._show_no_work()
                self.fail(exc, "Could not show the version")

        self.background.run(fetch, show, failed)

    def _show_no_work(self: MainWindow) -> None:
        """Empty the lists and the details: what they show is not the row picked."""
        self.tree_panel.forget_place()
        self.on_node_selected(None)
        self.works_panel.set_works([])

    def _review_pick(self: MainWindow, work: dict[str, Any] | None) -> str | None:
        """The version of ``work`` picked in To review that is still to be shown, if any."""
        row = self.tree_panel.selected_review()
        if self._review_asked is None or row is None or work is None:
            return None
        asked = (work["id"], self.works_panel.tab, row["id"])
        return row["id"] if self._review_asked == asked else None

    def review_row_not_here(self: MainWindow) -> None:
        """Say that the version picked in To review cannot be shown."""
        row = (self.tree_panel.selected_review() or {}).get("row") or {}
        self.set_status(
            f"{row.get('work', '')} v{row.get('number', 0):03d} was deleted or is not synced "
            "here yet."
        )

    def _open_notes_of(self: MainWindow, work_id: str | None) -> list[dict[str, Any]]:
        """The work's open review notes, for the dialogs that make its next version."""
        if not work_id:
            return []
        try:
            return self.ask_dcc("reviews.open_notes", work_id=work_id)["notes"]
        except HubError:  # an older sidecar: the version can still be made
            return []

    def _review_made(
        self: MainWindow,
        version_id: str | None,
        answered: list[str],
        send: dict[str, Any] | None = None,
    ) -> str:
        """Tick the notes a version just made answers, then send it for review when ``send``
        (its note) is given. The version stays whatever is refused; returns why, or ""."""
        api, problems = self.api, []

        def step(doing: str, method: str, **params: Any) -> bool:
            try:
                self.background.wait(lambda: api.call(method, **params))
            except (HubError, RuntimeError) as exc:
                if getattr(exc, "type", "") == "MethodNotFound":
                    problems.append(DCC_WITHOUT_REVIEWS)
                else:
                    problems.append(f"{doing}: {getattr(exc, 'message', exc)}")
                return False
            return True

        if not version_id:
            return ""
        if answered and not step(
            "Could not tick the notes", "reviews.resolve", note_ids=answered, by=version_id
        ):
            answered = []  # else sending is refused for the same reason
        if send is not None:
            doing = "Could not send it for review"
            step(doing, "reviews.send", version_id=version_id, answered=answered, **send)
        return " ".join(problems)

    def _send_preview(self: MainWindow, version_id: str, preview_id: str, label: str) -> str:
        """Send a work version with the preview just made of it, on the worker that made it;
        returns why it was refused, or ""."""
        try:
            options = self.api.call("reviews.send_options", version_id=version_id)
            if options["state"] == "in_review":  # sending again would keep the older preview
                return (
                    "Could not send it for review: this version is in review already. "
                    "Withdraw it from review, then send it with the new preview."
                )
            self.api.call("reviews.send", version_id=version_id, preview=preview_id, note=label)
        except HubError as exc:
            if exc.type == "MethodNotFound":
                return DCC_WITHOUT_REVIEWS
            return f"Could not send it for review: {exc.message}"
        return ""

    def _ticked_last_time(self: MainWindow, key: str) -> bool:
        return ui_state(self.settings).get(key) is True

    def _remember_tick(self: MainWindow, key: str, on: bool) -> None:
        """Keep a dialog's "Send to Review" tick for next time, per user."""
        if on != self._ticked_last_time(key):
            ui_state(self.settings)[key] = on
            self.settings.save()

    def _after_made(
        self: MainWindow, result: dict[str, Any], done: str, problem: str, sent: bool = False
    ) -> None:
        """Show what a scene action made and, of its review part, that it was ``sent`` or
        why it was refused."""
        self._after_scene_action(result, done)
        made = str(result.get("message") or done).rstrip(".")
        if problem:
            self.set_status(f"{made}. {problem}", error=True)
        elif sent:
            self.set_status(f"{made}. Sent for review.")


class DccActions(ReviewActions):
    def attach_dcc(self: MainWindow) -> None:
        """Show the DCC bar, stay in front of the DCC, and follow its scene."""
        dcc = self.api.dcc
        if not dcc:
            return
        self.dcc_bar.set_dcc(dcc)
        self.dcc_bar.show()
        self.dcc_bar_holder.setVisible(getattr(self, "_dcc_bar_wanted", True))  # TM5-161
        if not getattr(self, "_dcc_bar_wired", False):  # a launched DCC attaches again
            self._dcc_bar_wired = True
            self.dcc_bar.increment_requested.connect(self.increment_version)
            self.dcc_bar.preview_requested.connect(self.create_preview)
            self.dcc_bar.check_requested.connect(self.check_scene)
            self.dcc_bar.publish_requested.connect(self.publish_scene)
            self.dcc_bar.show_scene_requested.connect(self.show_scene_work)
            self.dcc_bar.inventory_requested.connect(self.show_inventory)
            from tik_manager5_hub.views.tools_menu import connect_tools

            connect_tools(self)  # the Tools menu (TM5-154)
        self._update_project_ui()
        api = self.api
        seq = {"value": 0}
        failures = {"count": 0}

        def step():
            try:
                woke = api.raw("dcc.wait", since=seq["value"], timeout_ms=POLL_MS)
            except HubError as exc:
                if exc.type != "DccUnreachable":
                    raise
                failures["count"] += 1
                if dcc_gone(api, failures["count"]):
                    return {"gone": True}
                raise
            failures["count"] = 0
            changed = woke.get("seq", seq["value"]) != seq["value"]
            seq["value"] = woke.get("seq", seq["value"])
            if changed or woke.get("raise"):
                return {"changed": changed, "raise": bool(woke.get("raise"))}
            return None

        def deliver(woke):
            if woke.get("gone"):
                if self.api is api:  # not after it already detached
                    self.dcc_gone()
                return
            if woke["raise"]:
                self.bring_to_front()
            if woke["changed"]:
                # Off the window's thread: a DCC changes while it is busy (a publish saves
                # its scene), and the window must keep answering it meanwhile.
                self.refresh_dcc_state_later()

        def follow():
            if self.live_updates and self.api is api and not self.background.closed:
                seq["value"] = int((self.dcc_state or {}).get("seq") or 0)
                self.stop_dcc()
                self._dcc_poller = Poller(self.background, step, deliver).start()

        self.refresh_dcc_state_later(then=follow)

    def dcc_gone(self: MainWindow) -> None:
        """The DCC this hub follows has exited (or crashed). A hub the DCC opened closes
        with it, without asking about a review: nothing can be saved over a dead connection.
        A hub that launched the DCC works on its own again (TM5-44)."""
        self.stop_dcc()
        if getattr(self, "_own_api", None) is not None:
            self.detach_launched_dcc()
            return
        if self.review_window is not None:
            self.review_window.leave()
        self.close()

    def own_by_dcc(self: MainWindow) -> bool:
        """Make the DCC's main window this window's owner (call once the window exists)."""
        handle = (self.api.dcc or {}).get("window_handle")
        return set_owner(self, handle) if handle else False

    def disown(self: MainWindow) -> None:
        """Stand on its own again: the DCC that owned this window has closed."""
        clear_owner(self)

    def bring_to_front(self: MainWindow) -> None:
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def stop_dcc(self: MainWindow) -> None:
        if getattr(self, "_dcc_poller", None) is not None:
            self._dcc_poller.stop()
            self._dcc_poller = None

    def say_closed_to_dcc(self: MainWindow) -> None:
        """Tell the DCC this hub is gone (after ``stop_dcc``), so its Tik Manager button
        starts the next hub at once instead of first waiting for this one to answer a raise.
        An older bridge does not know the call: it then waits as before."""
        if not self.api.dcc:
            return
        try:
            self.api.raw("dcc.hub_closed")
        except Exception:  # noqa: BLE001 - an older bridge, or the DCC is gone
            pass

    @property
    def dcc_state(self: MainWindow) -> dict[str, Any] | None:
        return getattr(self, "_dcc_state", None)

    def ask_dcc(self: MainWindow, method: str, **params: Any) -> dict[str, Any]:
        """``api.call`` for a question the DCC's main thread answers, when the hub cannot go
        on without the answer. The window keeps answering the DCC meanwhile: a DCC that owns
        this window and waits on it while the window waits on the DCC hung both."""
        api = self.api
        try:
            return self.background.wait(lambda: api.call(method, **params))
        except RuntimeError as exc:
            raise HubError("The hub is closing.", "Closing") from exc

    def refresh_dcc_state(self: MainWindow) -> None:
        """Read the DCC's state and wait for it: only where the next line needs it, else
        ``refresh_dcc_state_later``."""
        if not self.api.dcc:
            return
        api = self.api
        try:
            state = self.ask_dcc("dcc.state", handle=api.handle)
        except HubError as exc:
            if exc.type != "Closing":
                self.fail(exc, f"{display_name((api.dcc or {}).get('name'))} stopped answering")
            return
        if self.api is api:
            if getattr(self, "_dcc_reading", None) is api:
                self._dcc_read_again = True  # an older answer is still on its way
            self._apply_dcc_state(state)

    def refresh_dcc_state_later(self: MainWindow, then: Callable[[], None] | None = None) -> None:
        """refresh_dcc_state with the read off the window's thread (TM5-44). dcc.state waits
        for the DCC's main thread; when that is busy (a publish saving its scene) and the
        DCC owns this window, a read on the window's thread hung both until the hub was
        killed. Wake-ups during a read are folded into one more read. ``then`` runs once
        this read ended, also when it failed."""
        if not self.api.dcc:
            return
        if getattr(self, "_dcc_reading", None) is self.api:
            self._dcc_read_again = True
            return
        api, handle = self.api, self.api.handle
        self._dcc_reading = api
        self._dcc_read_again = False

        def ended() -> bool:
            """Whether the answer still counts: not after another DCC was attached."""
            if self._dcc_reading is not api:
                return False
            self._dcc_reading = None
            return self.api is api and bool(api.dcc)

        def done(state):
            if not ended():
                return
            again, self._dcc_read_again = self._dcc_read_again, False
            if not (again and api.handle != handle):  # else about a project no longer open
                self._apply_dcc_state(state)
            if again:
                self.refresh_dcc_state_later()
            if then is not None:
                then()

        def failed(exc):
            if not ended():
                return
            self._dcc_read_again = False
            self.fail(exc, f"{display_name(api.dcc.get('name'))} stopped answering")
            if then is not None:
                then()

        try:
            self.background.run(lambda: api.raw("dcc.state", handle=handle), done, failed)
        except RuntimeError:  # the hub is closing
            self._dcc_reading = None

    def _apply_dcc_state(self: MainWindow, state: dict[str, Any]) -> None:
        self._dcc_state = state
        self.dcc_bar.set_state(state)
        self.dcc_bar.tools.setVisible(self.api.is_open)
        self.update_dcc_buttons()

    def update_dcc_buttons(self: MainWindow) -> None:
        if not hasattr(self, "save_new_work_button"):
            return
        attached = bool(self.api.dcc)
        category = self.selected_category() if self.api.is_open else None
        work = self.works_panel.selected_work()
        on_works = self.works_panel.tab == WorksPanel.WORKS
        self.save_new_work_button.setVisible(attached)
        self.ingest_button.setVisible(attached)
        self.save_new_work_button.setEnabled(bool(category) and not (category or {}).get("deleted"))
        self.save_new_work_button.setToolTip(
            "Save the open scene as v001 of a new work here."
            if category
            else "Pick a category to save the scene into."
        )
        problem = ingest_problem(work, self.api.dcc) if work else ""
        self.ingest_button.setEnabled(bool(work) and on_works and not problem)
        if problem:
            tip = problem
        elif work:
            tip = "Save the open scene as the next version of the selected work."
        else:
            tip = "Pick a work to add the open scene to."
        self.ingest_button.setToolTip(tip)
        self.new_work_button.setEnabled(bool(category))

    def _formats(self: MainWindow, new_work: bool = False) -> tuple[list[str], str]:
        """The DCC's formats and the one picked first: the open work's format for its next
        version, the DCC's preferred format (Maya: .mb) for a new work."""
        formats = list((self.api.dcc or {}).get("formats") or [])
        ctx = {} if new_work else (self.dcc_state or {}).get("context") or {}
        default = ctx.get("file_format") or (formats[0] if formats else "")
        return formats, default

    def _scene_dialog(
        self: MainWindow,
        title: str,
        where: str,
        action: str,
        *,
        with_format: bool = True,
        with_name: bool = False,
        open_notes: list[dict[str, Any]] | None = None,
    ) -> FormDialog:
        dialog = FormDialog(self, title, where, action=action)
        dialog.background = self.background
        dialog.busy_text = f"{display_name((self.api.dcc or {}).get('name'))} is working..."
        if with_name:
            dialog.add_name(
                "name",
                "Name",
                placeholder="main, blocking, proxy...",
                what="work name",
                optional=True,
            )
        if with_format:
            formats, default = self._formats()
            if len(formats) > 1:
                dialog.add_choice("format", "File format", [(f, f) for f in formats], default)
            else:
                dialog.add_hint("format", default)
        dialog.add_notes("notes", "Notes", placeholder="What changed in this version?")
        dialog.require_notes("notes", self.notes_rule("work_version"))
        if open_notes:
            from tik_manager5_hub.views.send_review import OpenNotes

            dialog.open_notes = OpenNotes()
            dialog.add_widget(dialog.open_notes)
            dialog.open_notes.set_notes(open_notes)
        self._add_plan_card(dialog)
        return dialog

    def notes_rule(self: MainWindow, what: str) -> int:
        """The shortest notes the project requires on ``what`` (TM5-158); 0: optional."""
        try:
            return int(self.api.call("notes.rule", what=what).get("min_length") or 0)
        except HubError:  # an older sidecar: the engine still checks
            return 0

    def _add_plan_card(self: MainWindow, dialog: FormDialog) -> None:
        """Where the save or publish writes, shown live (TM5-158): a card under the fields
        that ``_show_plan`` fills from a dry run."""
        card = QFrame()
        card.setObjectName("plan_card")
        set_role(card, "card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(2)
        heading = QLabel("Writes")
        set_role(heading, "section")
        lay.addWidget(heading)
        text = _PlanLabel("")
        text.setObjectName("plan_text")
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(text)
        dialog.add_widget(card)
        dialog.plan_text = text
        dialog.plan_card = card

    def _show_plan(self: MainWindow, dialog: FormDialog, plan: dict[str, Any] | None) -> str:
        """Fill the dialog's plan card; the plan's problem, or ""."""
        text = getattr(dialog, "plan_text", None)
        card = getattr(dialog, "plan_card", None)
        if card is not None:
            card.setVisible(plan is not None)
        if plan is None:
            if text is not None:
                text.setText("")
            return ""
        if not plan.get("ok"):
            problem = str(plan.get("problem") or "It cannot be saved here.")
            if text is not None:
                text.setText(problem)
            return problem
        number = int(plan.get("number") or 0)
        if plan.get("file_name"):
            if "existing_work_id" in plan:
                what = (
                    f"v{number:03d}, the next version of the work {plan.get('work_name')}"
                    if plan.get("existing_work_id")
                    else f"v{number:03d} of a new work, {plan.get('work_name')}"
                )
            else:
                what = f"v{number:03d} of {plan.get('work_name')}"
            lines = [what, f"File: {plan.get('file_name')}", f"In: {_breakable(plan)}"]
        else:
            lines = [f"Publish version v{number:03d}", f"In: {_breakable(plan)}"]
        lines.append("The number is claimed when the files are written.")
        if text is not None:
            text.setText("\n".join(lines))
        return ""

    def _structure_pickers(self: MainWindow, dialog: FormDialog, category: dict[str, Any]):
        """Subproject, Task and Category pickers (TM5-158), starting at ``category``: the
        work goes where they point. Returns a function giving the chosen category id."""
        nodes = {n["id"]: n for n in self.nodes}

        def live(n: dict[str, Any]) -> bool:
            return not n.get("deleted") and n.get("status") != "omitted"

        tasks = [n for n in self.nodes if n["kind"] == "task" and live(n)]
        categories = [n for n in self.nodes if n["kind"] == "category" and live(n)]
        with_categories = {c["parent_id"] for c in categories}
        tasks = [t for t in tasks if t["id"] in with_categories]
        holders = sorted(
            {t["parent_id"] for t in tasks},
            key=lambda i: (
                self.breadcrumb(i).lower() if nodes.get(i, {}).get("kind") != "project" else ""
            ),
        )

        def holder_text(node_id: str) -> str:
            node = nodes.get(node_id) or {}
            return (
                "(the project root)" if node.get("kind") == "project" else self.breadcrumb(node_id)
            )

        task = nodes.get(category.get("parent_id") or "") or {}
        # One row: where the work goes reads left to right, as its folder does.
        dialog._label("Goes in")
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(2)
        boxes = []
        for column, (key, text) in enumerate(
            (("subproject", "Subproject"), ("task", "Task"), ("category", "Category"))
        ):
            caption = QLabel(text)
            set_role(caption, "muted")
            box = QComboBox()
            box.setObjectName(key)
            box.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            box.setMinimumContentsLength(8)
            box.currentIndexChanged.connect(dialog.recheck)
            grid.addWidget(caption, 0, column)
            grid.addWidget(box, 1, column)
            grid.setColumnStretch(column, 2 if key == "subproject" else 1)
            dialog.fields[key] = box
            boxes.append(box)
        dialog.body.addLayout(grid)
        sub, task_box, category_box = boxes
        for label, data in [(holder_text(h), h) for h in holders]:
            sub.addItem(label, data)
        start = sub.findData(task.get("parent_id"))
        sub.setCurrentIndex(max(0, start))

        def fill(box, items, current) -> None:
            box.blockSignals(True)
            box.clear()
            for label, data in items:
                box.addItem(label, data)
            index = box.findData(current)
            box.setCurrentIndex(index if index >= 0 else 0)
            box.blockSignals(False)

        def fill_categories(*_args) -> None:
            chosen = task_box.currentData()
            items = [
                (str(c.get("label", "")), c["id"]) for c in categories if c["parent_id"] == chosen
            ]
            fill(category_box, items, category["id"])
            dialog.recheck()

        def fill_tasks(*_args) -> None:
            chosen = sub.currentData()
            items = sorted(
                ((str(t.get("label", "")), t["id"]) for t in tasks if t["parent_id"] == chosen),
                key=lambda x: x[0].lower(),
            )
            fill(task_box, items, task.get("id"))
            fill_categories()

        sub.currentIndexChanged.connect(fill_tasks)
        task_box.currentIndexChanged.connect(fill_categories)
        fill_tasks()
        return lambda: category_box.currentData()

    def _after_scene_action(self: MainWindow, result: dict[str, Any], status: str) -> None:
        # A publish never moves the scene to another work: what the bar shows still names it.
        ctx = (self.dcc_state or {}).get("context") or {}
        self.refresh_dcc_state_later()
        published_work = result.get("work_id") or ctx.get("work_id")
        if result.get("publish_version_id") and published_work:
            self.reveal_work(published_work, result["publish_version_id"], tab=WorksPanel.PUBLISH)
        elif result.get("work_id"):
            self.reveal_work(result["work_id"], result.get("work_version_id"))
        self.set_status(result.get("message") or status)
        self.status_text.setToolTip(scene_details(result))

    def can_save_selection(self: MainWindow) -> bool:
        """The attached DCC can export its selection (TM5-150): only then is it offered."""
        return bool((self.api.dcc or {}).get("can_save_selection"))

    def export_selection_as_work(self: MainWindow, category: dict[str, Any] | None = None) -> None:
        """TM4's Export Selection as Work: what is selected becomes a new work here."""
        self.save_new_work(selection=True, category=category)

    def save_new_work(
        self: MainWindow, selection: bool = False, category: dict[str, Any] | None = None
    ) -> None:
        """TM4's Save New Work, with the subproject, task and category picked in the dialog
        (starting at ``category``, else the selected one) and the full folder and file name
        shown as the name is typed (TM5-158)."""
        category = category or self.selected_category()
        if category is None or not self.api.dcc:
            return
        if selection and not self.can_save_selection():
            return
        title = "Export Selection as Work" if selection else "Save New Work"
        # Save New Work sets the scene's fps and ranges itself; only the versions remain.
        if not run_preflight(self, "new_work", category["id"], skip_fixable=not selection):
            return
        dialog = FormDialog(
            self,
            title,
            "Where the work goes, and its name.",
            action="Export" if selection else "Save",
        )
        dialog.background = self.background
        dialog.busy_text = f"{display_name((self.api.dcc or {}).get('name'))} is working..."
        chosen = self._structure_pickers(dialog, category)
        dialog.add_name(
            "name", "Name", placeholder="main, blocking, proxy...", what="work name", optional=True
        )
        formats, default = self._formats(new_work=True)
        if len(formats) > 1:
            dialog.add_choice("format", "File format", [(f, f) for f in formats], default)
        else:
            dialog.add_hint("format", default)
        dialog.add_notes("notes", "Notes", placeholder="What changed in this version?")
        dialog.require_notes("notes", self.notes_rule("work_version"))
        if selection:
            dialog.add_hint(
                "about",
                "Only what is selected is saved, as the work's next version. The open scene "
                "keeps its name and any unsaved changes.",
            )
        self._add_plan_card(dialog)
        dcc = str((self.api.dcc or {}).get("name") or "")
        cache = self._plan_cache(dialog)

        def validate(d):
            category_id = chosen()
            if not category_id:
                self._show_plan(d, None)
                return "Pick a category."
            typed = d.fields["name"].text()
            if typed.strip() and name_problem(typed, "work name"):
                self._show_plan(d, None)
                return ""  # the name's own problem shows under it
            name = d.value("name").strip()
            fmt = d.value("format") or default or None
            key = (category_id, name, fmt)
            if cache.get("key") == key:
                return self._show_plan(d, cache["plan"])
            cache.clear()
            try:
                plan = self.api.call(
                    "work_versions.plan_new",
                    category_id=category_id,
                    name=name,
                    dcc=dcc,
                    file_format=fmt,
                )
            except HubError as exc:
                return self._show_plan(d, {"ok": False, "problem": exc.message})
            if plan.get("ok"):
                cache.update(key=key, plan=plan)
            return self._show_plan(d, plan)

        dialog.validate = validate
        dialog.apply = lambda d: _ok(
            self.api.call(
                "dcc.save_selection_as_work" if selection else "dcc.save_new_work",
                category_id=d.value("category"),
                name=d.value("name").strip(),
                notes=d.value("notes").strip(),
                file_format=d.value("format") or default,
            )
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            done = "Exported the selection" if selection else "Saved the new work"
            self._after_scene_action(dialog.result_value or {}, done)

    def _plan_next(self: MainWindow, dialog: FormDialog, work_id: str | None, default: str):
        """Show the next work version of ``work_id`` in the dialog as it changes."""
        cache = self._plan_cache(dialog)

        def validate(d) -> str:
            if not work_id:
                return ""
            fmt = d.value("format") if "format" in d.fields else default
            key = (work_id, fmt or default or None)
            if cache.get("key") == key:
                return self._show_plan(d, cache["plan"])
            cache.clear()
            try:
                plan = self.api.call("work_versions.plan_next", work_id=work_id, file_format=key[1])
            except HubError as exc:
                return self._show_plan(d, {"ok": False, "problem": exc.message})
            if plan.get("ok"):
                cache.update(key=key, plan=plan)
            return self._show_plan(d, plan)

        dialog.validate = validate

    def _plan_cache(self: MainWindow, dialog: FormDialog) -> dict[str, Any]:
        """Where a dialog keeps its last dry-run plan, so typing notes asks the sidecar
        nothing (the plan never depends on them). It empties when OK is pressed and when a
        problem shows, so the check before saving, and the one after a failed save, plan
        afresh with what other machines claimed meanwhile. A failed plan is never kept: its
        problem disables OK, so only the next keystroke can ask again (say after a restore)."""
        cache: dict[str, Any] = {}
        dialog.ok_button.pressed.connect(cache.clear)
        dialog.problem_shown.connect(lambda _text: cache.clear())
        return cache

    def increment_version(self: MainWindow) -> None:
        ctx = (self.dcc_state or {}).get("context")
        if not ctx:
            return
        if ctx.get("is_latest") is False and not confirm(
            self,
            "New version from an older one?",
            f"The open scene is v{int(ctx.get('number') or 0):03d}; "
            f"{ctx.get('latest_text', 'a newer version exists')}. New Version saves "
            "it as the next version on top, and records which version it came from.",
            action="Save anyway",
        ):
            return
        if not run_preflight(self, "increment"):
            return
        open_notes = self._open_notes_of(ctx.get("work_id"))
        dialog = self._scene_dialog(
            "New Version", str(ctx.get("label", "")), "Save", open_notes=open_notes
        )
        _formats, default = self._formats()
        self._plan_next(dialog, ctx.get("work_id"), default)
        dialog.apply = lambda d: _ok(
            self.api.call(
                "dcc.increment_version",
                notes=d.value("notes").strip(),
                file_format=d.value("format") or default,
            )
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            result = dialog.result_value or {}
            answered = dialog.open_notes.ticked() if open_notes else []
            problem = self._review_made(result.get("work_version_id"), answered)
            self._after_made(result, "Saved the next version", problem)

    def ingest_version(self: MainWindow, work: dict[str, Any] | None = None) -> None:
        """Save the open scene as the next version of ``work`` (the selected one unless
        given): TM4's Ingest Here."""
        work = work or self.works_panel.selected_work()
        if work is None or not self.api.dcc:
            return
        if not run_preflight(self, "ingest", work["id"]):
            return
        where = f"{self.breadcrumb(work['parent_id'])} / {work.get('label', '')}"
        dialog = self._scene_dialog("Ingest Version", where, "Save")
        _formats, default = self._formats()
        self._plan_next(dialog, work["id"], default)
        dialog.apply = lambda d: _ok(
            self.api.call(
                "dcc.ingest_version",
                work_id=work["id"],
                notes=d.value("notes").strip(),
                file_format=d.value("format") or default,
            )
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._after_scene_action(dialog.result_value or {}, "Saved the scene into the work")

    def check_scene(self: MainWindow) -> None:
        """Scene Checks from the DCC bar (TM5-153): what in the open scene differs from
        the project, with Fix and Apply Project Settings."""
        if not (self.dcc_state or {}).get("context"):
            return
        try:
            findings = self.ask_dcc("dcc.check", action="save")["findings"]
        except HubError as exc:
            self.fail(exc, "Could not check the scene")
            return

        def fix(keys):
            params = {} if keys is None else {"keys": keys}
            return str(_ok(self.ask_dcc("dcc.apply_project_settings", **params)).get("message"))

        dialog = PreflightDialog(
            self,
            findings,
            lambda: self.ask_dcc("dcc.check", action="save")["findings"],
            fix,
            action="",
            subtitle=""
            if findings
            else "Nothing differs. Apply Project Settings still sets the resolution too.",
        )
        dialog.fix_all.setEnabled(True)
        dialog.exec()
        self.refresh_dcc_state_later()

    def create_preview(self: MainWindow, sent_next: bool = False) -> bool:
        """TM4's Create Preview (TM5-152): playblast the open scene, with the cameras, frame
        range and resolution picked here, into a new preview of its work version.
        ``sent_next``: Send to Review asked for it and sends it, so the tick starts off,
        whatever it was last time, and is not remembered."""
        ctx = (self.dcc_state or {}).get("context")
        if not ctx:
            return False
        try:
            options = self.ask_dcc("dcc.preview_options")
        except HubError as exc:
            self.fail(exc, "Could not read the preview options")
            return False
        if not options.get("ok"):
            self.set_status(options.get("message") or "No preview can be made here.", error=True)
            return False
        name = display_name((self.api.dcc or {}).get("name"))
        dialog = FormDialog(self, "Create Preview", str(ctx.get("label", "")), action="Create")
        dialog.background = self.background
        dialog.busy_text = f"{name} is making the preview..."
        if options.get("modified"):
            dialog.add_hint(
                "unsaved",
                "The scene has unsaved changes. The preview shows them; it is kept with "
                f"{options.get('label', 'the open version')} as it was saved.",
            )
        cameras = PreviewCameras(options.get("cameras") or [], options.get("selected") or [])
        dialog.add_widget(cameras)
        cameras.changed.connect(dialog.recheck)

        def frame(value):
            return "" if value is None else f"{float(value):g}"

        dialog.add_text("start", "Start frame", frame(options.get("start_frame")))
        dialog.add_text("end", "End frame", frame(options.get("end_frame")))
        width, height = (list(options.get("resolution") or []) + [1920, 1080])[:2]
        dialog.add_text("resolution", "Resolution", f"{width}x{height}", "1920x1080")
        dialog.add_text("label", "Label", "", "blocking, for review, camera test...")
        remembered = "preview_send_to_review"
        dialog.add_check(
            "send_review", "Send to Review", not sent_next and self._ticked_last_time(remembered)
        )

        def read(d):
            start = _number(d.value("start"))
            end = _number(d.value("end"))
            size = _resolution(d.value("resolution"))
            return start, end, size

        # The cameras as last validated, read on the UI thread: ``apply`` runs on a worker
        # and must not touch the list widget (locked while it runs).
        picked: list[str] = []

        def validate(d):
            picked[:] = cameras.chosen()
            if cameras.listed and not picked:
                return "Pick at least one camera."
            start, end, size = read(d)
            if start is None or end is None:
                return "Type the first and last frame."
            if start > end:
                return "The start frame is after the end frame."
            if size is None:
                return "Type the resolution as width x height, like 1920x1080."
            return ""

        dialog.validate = validate

        def apply(d):
            start, end, size = read(d)
            label = d.value("label").strip()
            made = _ok(
                self.api.call(
                    "dcc.create_preview",
                    cameras=list(picked) or None,
                    start_frame=start,
                    end_frame=end,
                    resolution=list(size) if size else None,
                    label=label,
                )
            )
            if not d.value("send_review"):
                return made
            # What the DCC says it previewed: its scene may have changed since the dialog
            # opened, and someone else may have previewed the same version.
            version_id, preview_id = made.get("version_id"), made.get("preview_id")
            if not version_id or not preview_id:
                problem = "Not sent to review: update Tik Manager in this DCC."
                return dict(made, message="Made a preview.", review_problem=problem)
            # Refused, the preview stays: failing here would have the artist make it again.
            return dict(made, review_problem=self._send_preview(version_id, preview_id, label))

        dialog.apply = apply
        dialog.recheck()
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        if not sent_next:
            self._remember_tick(remembered, dialog.value("send_review"))
        result = dict(dialog.result_value or {}, work_id=ctx.get("work_id"))
        sent = "review_problem" in result  # the tick was on: sent, or refused with a reason
        self._after_made(result, "Made a preview", result.pop("review_problem", ""), sent)
        return True

    def add_previews_menu(self: MainWindow, menu: QMenu, version: dict[str, Any]) -> None:
        """A work version's previews (TM5-152), the newest first: each one plays, or opens
        its folder."""
        if not version.get("previews"):
            return
        try:
            found = self.api.call("records.previews", record_id=version["id"])["previews"]
        except HubError:
            return
        sub = menu.addMenu(f"Previews ({len(found)})")
        for preview in found:
            title = preview.get("label") or f"Preview {local_time(preview.get('at'))}"
            if preview.get("label"):
                title += f"  ({local_time(preview.get('at'))})"
            # Parented explicitly: a menu addMenu(str) returns is freed with its wrapper, and
            # ``entry`` is rebound on the next run.
            entry = QMenu(title, sub)
            sub.addMenu(entry)
            for movie in preview.get("movies") or []:
                path = movie.get("abs_path") or ""
                entry.addAction(
                    f"Play {os.path.basename(path)}", lambda p=path: self.view_file(p)
                ).setEnabled(bool(movie.get("exists")))
            for seq in preview.get("sequences") or []:
                path = seq.get("abs_first_file") or ""
                frames = f" ({seq.get('count')} frames)" if (seq.get("count") or 0) > 1 else ""
                entry.addAction(
                    f"View {os.path.basename(str(seq.get('pattern') or seq.get('name')))}{frames}",
                    lambda p=path: self.view_file(p),
                ).setEnabled(bool(seq.get("exists")))
            entry.addSeparator()
            folder = preview.get("folder") or ""
            entry.addAction("Open folder", lambda f=folder: self.reveal_path(f))
            if preview.get("modified"):
                note = entry.addAction("Made with unsaved changes in the scene")
                note.setEnabled(False)

    def publish_scene(self: MainWindow) -> None:
        ctx = (self.dcc_state or {}).get("context")
        if not ctx:
            return
        window = PublishWindow(self.api, self.background, parent=self)
        window.work_version_id = ctx.get("work_version_id")  # its folder shows (TM5-158)
        window.notes_min = self.notes_rule("publish")
        window.show_open_notes(self._open_notes_of(ctx.get("work_id")))
        remembered = "publish_send_to_review"
        window.send_review.setChecked(self._ticked_last_time(remembered))
        window.load()
        if window.exec() == QDialog.DialogCode.Accepted and window.result:
            send = window.send_review.isChecked()
            self._remember_tick(remembered, send)
            problem = self._review_made(
                window.result.get("publish_version_id"),
                window.open_notes.ticked() if window.open_notes else [],
                {"note": window.notes.toPlainText().strip()} if send else None,
            )
            self._after_made(window.result, "Published", problem, send)
        else:
            self.refresh_dcc_state_later()

    def show_scene_work(self: MainWindow) -> None:
        ctx = (self.dcc_state or {}).get("context")
        if ctx:
            self.reveal_work(ctx["work_id"], ctx.get("work_version_id"))

    def _settle_unsaved(self: MainWindow, question: str, verb: str = "Load") -> bool | None:
        """Before opening another scene (TM5-155): None to stop; else whether to drop the
        open scene's changes (``force``). With unsaved changes in a work version the artist
        picks New Version, then ``verb`` (the changes become the next version, never saved
        over one), Discard and ``verb``, or Cancel. An untitled scene, or one that is no
        work version, can only be discarded here: Save New Work keeps it."""
        self.refresh_dcc_state()
        state = self.dcc_state or {}
        if not state.get("modified"):
            return False
        ctx = state.get("context")
        dialog = FormDialog(self, "Unsaved Changes", question, action=f"New Version, then {verb}")
        if ctx:
            dialog.add_hint(
                "about",
                f"{ctx.get('work_name', 'The open scene')} v{int(ctx.get('number') or 0):03d} "
                "has unsaved changes. New "
                "Version saves them as the next version first; Discard drops them.",
            )
            dialog.add_choice_button("discard", f"Discard and {verb}", danger=True)
        else:
            dialog.add_hint(
                "about",
                "The open scene has unsaved changes and is not a work version yet. Cancel "
                "and use Save New Work to keep it, or discard the changes.",
            )
            dialog.ok_button.setText(f"Discard and {verb}")
            set_role(dialog.ok_button, "danger")
        if ctx:
            dialog.background = self.background
            dialog.busy_text = f"{display_name((self.api.dcc or {}).get('name'))} is saving..."
            # The main button only: Discard closes the dialog without running this.
            dialog.apply = lambda _d: _ok(
                self.api.call(
                    "dcc.increment_version", notes=f"Saved before: {question.rstrip('?')}"
                )
            )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        if ctx and not dialog.choice:
            self.set_status(str((dialog.result_value or {}).get("message") or "Saved"))
        return True

    def load_in_dcc(self: MainWindow, work: dict[str, Any], version: dict[str, Any]) -> None:
        name = display_name(self.api.dcc.get("name"))
        what = f"{work.get('label', '')} {version['number_text']}"
        force = self._settle_unsaved(f"Load {what} in {name}?")
        if force is None:
            return
        self.set_status(f"Loading {what} in {name}...")
        self.setCursor(Qt.CursorShape.BusyCursor)

        def done(result):
            self.unsetCursor()
            self.refresh_dcc_state_later()
            self.set_status(f"Loaded {what} in {name}")

        def failed(exc):
            self.unsetCursor()
            self.fail(exc, f"Could not load {what}")

        self.background.run(
            lambda: _ok(self.api.call("dcc.load", work_version_id=version["id"], force=force)),
            done,
            failed,
        )

    def can_work_from_publish(self: MainWindow, version: dict[str, Any] | None) -> bool:
        """A publish version can become a new work version in the attached DCC when the
        publishing work is that DCC's."""
        work = self.works_panel.selected_work() or {}
        return bool(
            version
            and version.get("kind") == "publish_version"
            and not version.get("deleted")
            and self.api.dcc
            and normalise_dcc(work.get("dcc")) == normalise_dcc(self.api.dcc.get("name"))
            and has_scene_for(version, self.api.dcc)
        )

    def work_from_publish(self: MainWindow, version: dict[str, Any]) -> None:
        """TM4's Load on a publish: open its source scene and save it at once as a new work
        version, here or in another work of the category (TM5-115)."""
        if not self.can_work_from_publish(version):
            return
        work = self.works_panel.selected_work() or {}
        name = display_name(self.api.dcc.get("name"))
        force = self._settle_unsaved(
            f"Open {work.get('label', '')} publish {version['number_text']} in {name}?", "Open"
        )
        if force is None:
            return
        dcc = normalise_dcc(work.get("dcc"))
        targets = [(f"{work.get('label', '')} (the publishing work)", work["id"])]
        for i in range(self.works_panel.works.count()):
            other = self.works_panel.works.item(i).data(ITEM_ROLE) or {}
            if other.get("id") != work["id"] and normalise_dcc(other.get("dcc")) == dcc:
                targets.append((str(other.get("label", "")), other["id"]))
        targets.append(("A new work in this category", "new"))
        dialog = FormDialog(
            self,
            "Work from Publish",
            f"{self.breadcrumb(work['parent_id'])} / {work.get('label', '')} "
            f"publish {version['number_text']}",
            action="Open and Save",
        )
        dialog.background = self.background
        dialog.busy_text = f"{name} is working..."
        dialog.add_hint(
            "hint",
            f"Opens the published scene in {name} and saves it straight away as a new work "
            "version, so the published file is never edited.",
        )
        dialog.add_choice("into", "Save into", targets, work["id"])
        dialog.add_text("name", "New work name", placeholder="fix, retake, variant...")
        dialog.add_notes(
            "notes", "Notes", placeholder=f"Work from publish {version['number_text']}"
        )

        def problem(d) -> str:
            if d.value("into") == "new" and not d.value("name").strip():
                return "Name the new work."
            return ""

        def apply(d):
            params: dict[str, Any] = {
                "publish_version_id": version["id"],
                "notes": d.value("notes").strip(),
                "force": force,
            }
            if d.value("into") == "new":
                params.update(category_id=work["parent_id"], name=d.value("name").strip())
            else:
                params["work_id"] = d.value("into")
            return _ok(self.api.call("dcc.work_from_publish", **params))

        dialog.validate = problem
        dialog.apply = apply
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._after_scene_action(dialog.result_value or {}, "Saved from the publish")

    def open_read_only(self: MainWindow, version: dict[str, Any]) -> None:
        """Open a publish version's scene element read-only in the attached DCC: a
        locked temporary copy, no work version, saving refused (TM5-166)."""
        if not self.can_work_from_publish(version):
            return
        work = self.works_panel.selected_work() or {}
        what = f"{work.get('label', '')} publish {version['number_text']}"
        force = self._settle_unsaved(f"Open {what} read-only?", "Open")
        if force is None:
            return
        self._dcc_action(
            "dcc.open_read_only",
            {"publish_version_id": version["id"], "force": force},
            f"Opening {what} read-only...",
            f"Could not open {what}",
        )

    def ingest_work_version(self: MainWindow, version: dict[str, Any], mode: str) -> None:
        """TM4's Import / Reference of a work version, after an explicit warning: it is
        tracked as an unprotected input (TM5-166)."""
        if not self.api.dcc:
            return
        work = self.works_panel.selected_work() or {}
        what = f"{work.get('label', '')} {version['number_text']}"
        if not confirm(
            self,
            f"{mode.title()} a Work Version",
            f"{mode.title()} {what}, unprotected?",
            "A work version is not protected like a publish: it can be saved over or "
            "deleted, and nothing checked it. The scene will list it as an unprotected "
            "input. Publish it first to bring it in safely.",
            action=f"{mode.title()} Anyway",
            danger=True,
        ):
            return
        self._dcc_action(
            "dcc.ingest_work_version",
            {"work_version_id": version["id"], "mode": mode, "accept_unsafe": True},
            f"{mode.title()}ing {what}...",
            f"Could not {mode} {what}",
        )

    def _dcc_action(self: MainWindow, method: str, params, busy: str, failure: str) -> None:
        self.set_status(busy)
        self.setCursor(Qt.CursorShape.BusyCursor)

        def done(result):
            self.unsetCursor()
            self.refresh_dcc_state_later()
            self.set_status(result.get("message") or "Done")

        def failed(exc):
            self.unsetCursor()
            self.fail(exc, failure)

        self.background.run(lambda: _ok(self.api.call(method, **params)), done, failed)

    def import_publish(self: MainWindow, version: dict[str, Any], reference: bool) -> None:
        """Import or Reference the publish version's entry element, with the ingestor last
        used for its role when it takes it (else the DCC picks the best match). When no
        ingestor of the DCC takes the entry (a Trigger rig publish's ``.tr`` in Maya), the
        first element one does take (its ``.mb`` rig) goes in instead."""
        if not version.get("folder") or not self.api.dcc:
            return
        mode = "reference" if reference else "import"

        def ranked(element: dict[str, Any]) -> list[dict[str, Any]]:
            return rank_ingestors(
                self.ingestors or [],
                str(element.get("role", "")),
                str(element.get("path", "")),
                mode,
                folder=bundle_extensions(element),
            )

        elements = list(version.get("elements") or [])
        entry = next((e for e in elements if e.get("entry")), None)
        if self.ingestors is not None and (entry is None or not ranked(entry)):
            entry = next(
                (e for e in elements if e.get("exists", True) is not False and ranked(e)),
                entry,
            )
        ingestor = None
        if entry is not None:
            preferred = self.settings.ingestors.get(str(entry.get("role", "")))
            if preferred in [e["name"] for e in ranked(entry)]:
                ingestor = preferred
        self.ingest_element(version, entry, ingestor, mode)

    def ingest_element(
        self: MainWindow,
        version: dict[str, Any],
        element: dict[str, Any] | None,
        ingestor: str | None,
        mode: str,
        follow: str | None = None,
    ) -> None:
        """Bring one element of a publish version into the attached DCC's scene with
        ``ingestor`` (None: the DCC's best match), and remember the choice for its role.
        ``follow`` (live / promoted) brings it in from that stable folder (TM5-114)."""
        if not self.api.dcc:
            return
        verb = "Reference" if mode == "reference" else "Import"
        label = (self.works_panel.selected_work() or {}).get("label", "")
        what = f"{label} publish {version['number_text']}"
        if element is not None and ingestor:
            self.settings.ingestors[str(element.get("role", ""))] = ingestor
            self.settings.save()
            self.details.preferred = dict(self.settings.ingestors)
        self.set_status(f"{verb}ing {what}...")
        self.setCursor(Qt.CursorShape.BusyCursor)

        def done(result):
            self.unsetCursor()
            self.refresh_dcc_state_later()
            self.set_status(f"{result.get('message') or verb + 'ed'} ({what})")

        def failed(exc):
            self.unsetCursor()
            self.fail(exc, f"Could not {verb.lower()} {what}")

        params = {"path": version.get("folder"), "publish_version_id": version["id"]}
        if element is not None:
            params["element"] = element.get("path") or element.get("role")
        if ingestor:
            params["ingestor"] = ingestor
        if follow:
            params["follow"] = follow
        self.background.run(lambda: _ok(self.api.call(f"dcc.{mode}", **params)), done, failed)

    def show_dependencies(self: MainWindow, version: dict[str, Any]) -> None:
        """What ``version`` used and who uses its work's publish (TM5-30). A publish
        version opens on "Used by", a work version on "Uses"."""
        from tik_manager5_hub.views.dependencies_dialog import DependenciesDialog

        work = self.works_panel.selected_work() or {}

        def go_to(node: dict[str, Any]) -> None:
            self.reveal(node["category_id"], node["work_id"])

        start = "down" if version.get("kind") == "publish_version" else "up"
        dialog = DependenciesDialog(
            self.api, self.background, work, version, go_to, start=start, parent=self
        )
        dialog.exec()

    def ingest_pieces(self: MainWindow, version: dict[str, Any], element: dict[str, Any]) -> None:
        """Bring chosen pieces of a bundle element in, each with its own ingestor (TM5-113)."""
        if not self.api.dcc:
            return
        dialog = BundleDialog(
            self.api,
            self.background,
            version,
            element,
            self.ingestors or [],
            display_name(self.api.dcc.get("name")),
            parent=self,
        )
        dialog.changed.connect(lambda *_: self.refresh_dcc_state_later())
        dialog.exec()

    def show_inventory(self: MainWindow) -> None:
        """The scene inventory of the attached DCC's open scene (TM5-112)."""
        if not self.api.dcc or not self.api.is_open:
            return
        dialog = InventoryDialog(self.api, self.background, parent=self)
        dialog.changed.connect(lambda *_: self.refresh_dcc_state_later())
        dialog.load()
        dialog.exec()
        self.refresh_dcc_state_later()

    def load_ingestors(self: MainWindow) -> None:
        """Ask the attached DCC once per project which ingestors it has; the details panel
        offers them per element ("Ingest with") when they arrive."""
        handle = self.api.handle
        if not self.api.dcc or not handle or getattr(self, "_ingestors_for", None) == handle:
            return
        self._ingestors_for = handle

        def done(result):
            if self.api.handle != handle:
                return
            self.ingestors = list(result.get("ingestors") or [])
            self.on_version_selected(self.works_panel.selected_version())

        def failed(_exc):
            self._ingestors_for = None  # ask again on the next selection

        self.background.run(lambda: self.api.raw("dcc.ingestors", handle=handle), done, failed)
