"""Purge Deleted Files (TM5-148): reclaim disk from deleted items.

A delete hides a record and leaves its files, so it can always be undone. TM4's Purge
Project Purgatory emptied its purgatory folder; here an owner sees what is deleted (oldest
first, who deleted it, why, and how big it is from the records' own manifests), ticks what
to purge, and the engine removes those files and records each one's hash. Purged items
can no longer be restored.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.dialogs import confirm
from tik_manager5_hub.views.display import human_size, local_time

__all__ = ["PurgeDialog"]

_ID_ROLE = Qt.ItemDataRole.UserRole + 1


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


class PurgeDialog(QDialog):
    """``purged`` fires after files were removed."""

    purged = Signal()

    def __init__(self, api: HubApi, parent: QWidget | None = None):
        super().__init__(parent)
        self.api = api
        self.items: list[dict[str, Any]] = []
        self.setWindowTitle("Purge Deleted Files")
        self.setMinimumSize(760, 460)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        title = QLabel("Purge Deleted Files")
        set_role(title, "title")
        outer.addWidget(title)
        intro = QLabel(
            "Deleted items keep their files so they can be restored. Purging removes the "
            "files of the ticked items for good and records what went; they can no longer "
            "be restored."
        )
        intro.setWordWrap(True)
        set_role(intro, "muted")
        outer.addWidget(intro)

        row = QHBoxLayout()
        row.addWidget(QLabel("Deleted more than"))
        self.older_than = QSpinBox()
        self.older_than.setRange(0, 3650)
        self.older_than.setSuffix(" days ago")
        self.older_than.setSpecialValueText("any time")
        # A plan stats every deleted version's files, so typed digits and held arrows
        # settle first: one plan for the value the owner stops on.
        self.older_than.setKeyboardTracking(False)
        self._reload = QTimer(self)
        self._reload.setSingleShot(True)
        self._reload.setInterval(400)
        self._reload.timeout.connect(self.load)
        row.addWidget(self.older_than)
        row.addStretch(1)
        outer.addLayout(row)

        self.list = QTreeWidget()
        self.list.setColumnCount(4)
        self.list.setHeaderLabels(["Deleted item", "Deleted by", "Why", "Size"])
        self.list.setRootIsDecorated(False)
        self.list.setColumnWidth(0, 320)
        self.list.setColumnWidth(1, 160)
        self.list.setColumnWidth(2, 140)
        outer.addWidget(self.list, 1)
        self.summary = QLabel("")
        set_role(self.summary, "muted")
        outer.addWidget(self.summary)
        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        outer.addWidget(self.problem)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        self.purge_button = QPushButton("Purge...")
        set_role(self.purge_button, "danger")
        self.purge_button.clicked.connect(self.purge)
        buttons.addWidget(close)
        buttons.addWidget(self.purge_button)
        outer.addLayout(buttons)

        self.older_than.valueChanged.connect(lambda _v: self._reload.start())
        self.list.itemChanged.connect(lambda *_a: self._update_summary())

    def days(self) -> int | None:
        return self.older_than.value() or None

    def load(self) -> bool:
        self._reload.stop()
        try:
            found = self.api.call("purge.plan", older_than_days=self.days())
        except HubError as exc:
            self.show_problem(exc.message)
            self.items = []
            self.list.clear()
            self._update_summary()
            return False
        self.show_problem("")
        self.items = found["items"]
        self.list.blockSignals(True)
        self.list.clear()
        for entry in self.items:
            when = local_time(entry.get("deleted_at"))
            item = QTreeWidgetItem(
                [
                    f"{entry['path']}  ({entry['kind'].replace('_', ' ')})",
                    f"{entry.get('deleted_by') or '?'}, {when}",
                    entry.get("reason") or "",
                    human_size(entry.get("size") or 0),
                ]
            )
            item.setData(0, _ID_ROLE, entry["record_id"])
            item.setCheckState(0, Qt.CheckState.Checked)
            item.setToolTip(0, "\n".join(f["path"] for f in entry.get("files") or []))
            self.list.addTopLevelItem(item)
        self.list.blockSignals(False)
        self._update_summary()
        return True

    def checked(self) -> list[dict[str, Any]]:
        out = []
        for row in range(self.list.topLevelItemCount()):
            item = self.list.topLevelItem(row)
            if item.checkState(0) == Qt.CheckState.Checked:
                record_id = item.data(0, _ID_ROLE)
                out.extend(e for e in self.items if e["record_id"] == record_id)
        return out

    def _update_summary(self) -> None:
        chosen = self.checked()
        if not self.items:
            self.summary.setText("Nothing deleted to purge.")
        else:
            size = human_size(sum(e.get("size") or 0 for e in chosen))
            self.summary.setText(
                f"{len(chosen)} of {len(self.items)} deleted items ticked, {size} to free."
            )
        self.purge_button.setEnabled(bool(chosen))

    def show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def done(self, result: int) -> None:
        self._reload.stop()  # a closed dialog plans nothing (main_window keeps it alive)
        super().done(result)

    def purge(self) -> bool:
        # Typed digits are not committed until Enter or focus-out; a click on Purge
        # need not take focus, so commit them here. A cutoff whose plan has not run yet
        # is planned and shown, never purged unseen (a new plan ticks every item again).
        self.older_than.interpretText()
        if self._reload.isActive():
            self._reload.stop()
            if self.load() and self.items:
                self.summary.setText(
                    f"{self.summary.text()} The cutoff changed: review the list, then purge."
                )
            return False
        chosen = self.checked()
        if not chosen:
            return False
        size = human_size(sum(e.get("size") or 0 for e in chosen))
        files = sum(len(e.get("files") or []) for e in chosen)
        if not confirm(
            self,
            "Purge deleted files",
            f"Remove {_count(files, 'file')} ({size}) from disk for good?",
            "The records stay and say what was removed, with each file's hash; these items "
            "can no longer be restored.",
            action="Purge",
            danger=True,
        ):
            return False
        try:
            result = self.api.call(
                "purge.run",
                record_ids=[e["record_id"] for e in chosen],
                older_than_days=self.days(),
            )
        except HubError as exc:
            self.show_problem(exc.message)
            return False
        self.load()
        gone = f" {len(result['missing'])} were already gone." if result["missing"] else ""
        self.summary.setText(
            f"Purged {_count(len(result['purged']), 'item')}, {human_size(result['freed'])} "
            f"freed.{gone}"
        )
        failed = result.get("failed") or []
        if failed:
            paths = ", ".join(f["path"] for f in failed)
            self.show_problem(
                f"{_count(len(failed), 'file')} could not be removed (in use, or outside the "
                f"project): {paths}. Close what holds them and purge again, or remove them by hand."
            )
        self.purged.emit()
        return True
