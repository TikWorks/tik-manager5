"""Local Files (TM5-136, decision 0014): this machine's copies of the project's files.

Three tabs:

- **On this machine**: every local copy, where its version stands (Local (not sent), At
  studio, ...), its size and when it was last used; Verify re-hashes them, Relink finds
  them again after the Local Cache Folder moved.
- **Free Local Space**: the plan first, every copy with what would happen and why; only
  copies the studio holds byte for byte are ticked. A deleted, never-sent version can be
  ticked too, and its loss is recorded. Nothing goes without Remove.
- **Unsent Work**: per artist and machine, what was never sent (for leads).

Every call runs off the UI thread (``Background``); hashing a cache can take a while.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.display import human_size, local_time

__all__ = ["LocalFilesDialog"]

PATH_ROLE = Qt.ItemDataRole.UserRole + 1


def _mb(size: int | float | None) -> str:
    return human_size(int(size or 0))


class LocalFilesDialog(QDialog):
    def __init__(
        self,
        api: HubApi,
        background,
        labels: dict[str, str] | None = None,
        parent=None,
        *,
        limit_gb: float = 0,
    ):
        """``limit_gb`` is the artist's Cache limit setting, where Free Local Space starts."""
        super().__init__(parent)
        self.api = api
        self.background = background
        #: Work id -> its label, for the rows.
        self.labels = dict(labels or {})
        self.setWindowTitle("Local Files")
        self.setMinimumSize(760, 520)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 18)
        outer.setSpacing(10)
        title = QLabel("Local Files")
        set_role(title, "title")
        outer.addWidget(title)
        self.where = QLabel("")
        self.where.setWordWrap(True)
        set_role(self.where, "muted")
        outer.addWidget(self.where)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)
        self.tabs.addTab(self._here_tab(), "On this machine")
        self.tabs.addTab(self._clean_tab(), "Free Local Space")
        self.tabs.addTab(self._report_tab(), "Unsent Work")
        self.status = QLabel("")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        row = QHBoxLayout()
        row.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        outer.addLayout(row)
        self.limit.setValue(float(limit_gb or 0))
        self.tabs.currentChanged.connect(self._tab_changed)
        self.load_files()

    # -- building ------------------------------------------------------------------------

    def _tree(self, headers: list[str]) -> QTreeWidget:
        tree = QTreeWidget()
        tree.setHeaderLabels(headers)
        tree.setRootIsDecorated(False)
        tree.setUniformRowHeights(True)
        header = tree.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, len(headers)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        return tree

    def _here_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.files = self._tree(["Version", "Where", "Size", "State"])
        layout.addWidget(self.files, 1)
        row = QHBoxLayout()
        self.verify_button = QPushButton("Verify")
        self.verify_button.setToolTip("Re-hash every local copy against its sha256")
        self.verify_button.clicked.connect(self.verify)
        self.relink_button = QPushButton("Relink")
        self.relink_button.setToolTip(
            "After moving the Local Cache Folder in Settings > Localization: find the copies again"
        )
        self.relink_button.clicked.connect(self.relink)
        row.addWidget(self.verify_button)
        row.addWidget(self.relink_button)
        row.addStretch(1)
        layout.addLayout(row)
        return page

    def _clean_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        hint = QLabel(
            "Only copies the studio holds byte for byte (both hashed) are ticked. Copies only "
            "on this machine, saved again since their send, or open in an application stay."
        )
        hint.setWordWrap(True)
        set_role(hint, "muted")
        layout.addWidget(hint)
        options = QHBoxLayout()
        self.limit = QDoubleSpinBox()
        self.limit.setRange(0, 100000)
        self.limit.setDecimals(1)
        self.limit.setSuffix(" GB")
        self.limit.setSpecialValueText("No limit")
        self.limit.setToolTip("Keep the most recently used copies, up to this size")
        self.include_lost = QCheckBox("Also deleted versions never sent (recorded as lost)")
        self.include_lost.setObjectName("include_deleted_unsent")
        self.plan_button = QPushButton("List")
        self.plan_button.clicked.connect(lambda: self.load_plan())
        options.addWidget(QLabel("Keep up to"))
        options.addWidget(self.limit)
        options.addWidget(self.include_lost, 1)
        options.addWidget(self.plan_button)
        layout.addLayout(options)
        self.plan = self._tree(["Version", "What happens", "Size"])
        self.plan.itemChanged.connect(lambda *_a: self._count())
        layout.addWidget(self.plan, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.remove_button = QPushButton("Remove")
        self.remove_button.setObjectName("remove_local")
        set_role(self.remove_button, "danger")
        self.remove_button.setEnabled(False)
        self.remove_button.clicked.connect(self.remove)
        row.addWidget(self.remove_button)
        layout.addLayout(row)
        return page

    def _report_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.report = self._tree(["Artist and machine", "Versions", "Oldest"])
        layout.addWidget(self.report, 1)
        return page

    def _tab_changed(self, index: int) -> None:
        if index == 1 and not self.plan.topLevelItemCount():
            self.load_plan()
        elif index == 2:
            self.load_report()

    # -- calls ---------------------------------------------------------------------------

    def _run(self, busy: str, fetch, show) -> None:
        """``fetch`` off the UI thread, then ``show``; ``busy`` ("" for a quiet refresh)
        is said meanwhile."""
        if busy:
            self.status.setText(busy)

        def failed(exc):
            message = exc.message if isinstance(exc, HubError) else str(exc)
            self.status.setText(message)

        def done(result):
            if busy and self.status.text() == busy:
                self.status.setText("")
            show(result)

        try:
            self.background.run(fetch, done, failed)
        except RuntimeError:  # the hub is closing
            pass

    def _label(self, row: dict[str, Any]) -> str:
        work = self.labels.get(str(row.get("work_id") or "")) or str(row.get("work_name") or "")
        number = int(row.get("number") or 0)
        what = "publish " if row.get("kind") == "publish_version" else ""
        role = f" {row['role']}" if row.get("role") else ""
        base = f"{work} {what}v{number:03d}{role}".strip()
        return base or str(row.get("rel_path") or "")

    def load_files(self, busy: str = "Reading...") -> None:
        def show(found):
            self.where.setText(
                f"Local Cache Folder: {found.get('folder')}"
                + (f"\nThis project: {found['area']}" if found.get("area") else "")
            )
            self.files.clear()
            for row in found.get("files") or []:
                item = QTreeWidgetItem(
                    [
                        self._label(row),
                        str(row.get("badge") or ""),
                        _mb(row.get("size")),
                        str(row.get("state") or ""),
                    ]
                )
                item.setToolTip(0, str(row.get("path") or ""))
                self.files.addTopLevelItem(item)

        self._run(busy, lambda: self.api.call("local.files"), show)

    def verify(self) -> None:
        def show(found):
            problems = found.get("problems") or []
            self.status.setText(
                "\n".join(p["problem"] for p in problems) or "Every local copy is intact."
            )
            set_role(self.status, "danger" if problems else "")

        self._run(
            "Verifying (hashing every local copy)...", lambda: self.api.call("local.verify"), show
        )

    def relink(self) -> None:
        def show(found):
            self.load_files("")
            self.status.setText(f"Found {found.get('found', 0)} local copies.")

        self._run("Looking for local copies...", lambda: self.api.call("local.relink"), show)

    def _options(self) -> dict[str, Any]:
        limit = self.limit.value()
        return {
            "limit_gb": limit if limit > 0 else None,
            "include_deleted_unsent": self.include_lost.isChecked(),
        }

    def load_plan(self, busy: str = "Checking every copy against the studio...") -> None:
        options = self._options()

        def show(found):
            self.plan.blockSignals(True)
            self.plan.clear()
            for row in found.get("items") or []:
                item = QTreeWidgetItem(
                    [self._label(row), str(row.get("reason") or ""), _mb(row.get("size"))]
                )
                item.setData(0, PATH_ROLE, row)
                if row.get("action") != "keep":
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(0, Qt.CheckState.Checked)
                else:
                    item.setDisabled(True)
                item.setToolTip(1, str(row.get("reason") or ""))
                self.plan.addTopLevelItem(item)
            self.plan.blockSignals(False)
            self._count()

        self._run(busy, lambda: self.api.call("local.clean", dry_run=True, **options), show)

    def _chosen(self) -> list[dict[str, Any]]:
        out = []
        for i in range(self.plan.topLevelItemCount()):
            item = self.plan.topLevelItem(i)
            row = item.data(0, PATH_ROLE) or {}
            if row.get("action") != "keep" and item.checkState(0) == Qt.CheckState.Checked:
                out.append(row)
        return out

    def _count(self) -> None:
        chosen = self._chosen()
        size = sum(int(r.get("size") or 0) for r in chosen)
        self.remove_button.setText(f"Remove {len(chosen)} ({_mb(size)})" if chosen else "Remove")
        self.remove_button.setEnabled(bool(chosen))

    def remove(self) -> None:
        chosen = self._chosen()
        options = self._options()
        paths = [r["path"] for r in chosen]

        def show(found):
            removed = found.get("items") or []
            size = sum(int(r.get("size") or 0) for r in removed)
            self.load_plan("")
            self.load_files("")
            self.status.setText(f"Removed {len(removed)} copies, {_mb(size)} freed.")

        self._run(
            "Removing...",
            lambda: self.api.call("local.clean", dry_run=False, paths=paths, **options),
            show,
        )

    def load_report(self) -> None:
        def show(found):
            self.report.clear()
            for group in found.get("groups") or []:
                versions = group.get("versions") or []
                item = QTreeWidgetItem(
                    [
                        f"{group.get('owner')} on {group.get('host')}",
                        str(len(versions)),
                        local_time(group.get("oldest")),
                    ]
                )
                for version in versions:
                    asked = int(version.get("requests") or 0)
                    child = QTreeWidgetItem(
                        [
                            self._label({**version, "work_id": version.get("work_id")}),
                            f"{asked} asked" if asked else "",
                            "",
                        ]
                    )
                    item.addChild(child)
                self.report.addTopLevelItem(item)
                item.setExpanded(True)
            if not self.report.topLevelItemCount():
                self.report.addTopLevelItem(QTreeWidgetItem(["Nothing is waiting to be sent."]))

        self._run("Reading...", lambda: self.api.call("local.report"), show)
