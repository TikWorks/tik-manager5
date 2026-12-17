"""Purge Deleted Files (TM5-148): reclaim disk from deleted items.

A delete hides a record and leaves its files, so it can always be undone. TM4's Purge
Project Purgatory emptied its purgatory folder; here an owner sees what is deleted (oldest
first, who deleted it, why, and how big it is from the records' own manifests), ticks what
to purge, and the engine removes those files and records each one's hash. Purged items
can no longer be restored.

Delete Permanently (``DeletePermanentlyDialog``) is the same purge for one work or a few
versions, straight from their right-click menu: the files and their sizes, a warning when
the publish version is LIVE or other works still use it (TM5-175), the name typed to
confirm, then delete and purge at once. An artist clears their own unpublished saves; the
rest is an owner's.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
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
from tik_manager5_hub.views.dialogs import FormDialog, confirm
from tik_manager5_hub.views.display import human_size, local_time

__all__ = ["DeletePermanentlyDialog", "PurgeDialog", "used_text"]

_ID_ROLE = Qt.ItemDataRole.UserRole + 1


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def used_text(used_by: list[dict[str, Any]], limit: int = 6) -> str:
    """Who still uses it, one per line: "SH010/anim/.../v007 (its latest), uses v003"."""
    lines = []
    for user in used_by[:limit]:
        latest = " (its latest)" if user.get("current") else ""
        lines.append(f"{user['path']}{latest}, uses {user['uses'].rsplit('/', 1)[-1]}")
    if len(used_by) > limit:
        lines.append(f"and {len(used_by) - limit} more")
    return "\n".join(lines)


def _notice(role: str, title: str, text: str) -> QFrame:
    card = QFrame()
    set_role(card, role)
    lay = QVBoxLayout(card)
    lay.setContentsMargins(10, 8, 10, 8)
    heading = QLabel(title)
    set_role(heading, "strong")
    lay.addWidget(heading)
    body = QLabel(text)
    body.setWordWrap(True)
    lay.addWidget(body)
    return card


class DeletePermanentlyDialog(FormDialog):
    """Delete Permanently for ``record_ids`` (a work, or work or publish versions of one
    work). ``load`` asks the engine what would go; False when it refused (``problem``)."""

    def __init__(self, api: HubApi, record_ids: list[str], what: str, typed: str, parent=None):
        super().__init__(
            parent,
            "Delete Permanently",
            f"Remove the files of {what} from disk for good?",
            action="Delete Permanently",
            danger=True,
        )
        self.api = api
        self.record_ids = list(record_ids)
        self.what = what
        self.typed = typed
        self.items: list[dict[str, Any]] = []
        self.refusal = ""
        self.setMinimumWidth(560)

    def load(self) -> bool:
        try:
            found = self.api.call("purge.preview", record_ids=self.record_ids)
        except HubError as exc:
            self.refusal = exc.message
            return False
        self.items = found["items"]
        # The warnings first, where they cannot be missed; then the files (the list
        # scrolls itself) and what goes.
        for entry in self.items:
            for live in entry.get("live") or []:
                after = (
                    "LIVE moves back to one of the publish versions left."
                    if live.get("others")
                    else "No publish version is left: the publish has no LIVE version after this."
                )
                self.add_widget(
                    _notice(
                        "notice-warning",
                        f"{live['number']} is the LIVE publish version",
                        f"{after} Anything that loads LIVE picks up that change.",
                    )
                )
        used = [u for i in self.items for u in i.get("used_by") or []]
        if used:
            self.add_widget(
                _notice(
                    "notice-danger",
                    f"Still used by {_count(len(used), 'version')}",
                    used_text(used) + "\nTheir scenes will no longer find these files.",
                )
            )
        size = sum(i.get("size") or 0 for i in self.items)
        files = [f for i in self.items for f in i.get("files") or []]
        listing = QTreeWidget()
        listing.setColumnCount(2)
        listing.setHeaderLabels(["Files", "Size"])
        listing.setColumnWidth(0, 400)
        # Long paths keep their file names: the middle is elided, the path is the tooltip.
        listing.setMinimumHeight(90)
        listing.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        for entry in self.items:
            top = QTreeWidgetItem(
                [
                    f"{entry['path']}  ({entry['kind'].replace('_', ' ')})",
                    human_size(entry.get("size") or 0),
                ]
            )
            top.setToolTip(0, entry["path"])
            for f in entry.get("files") or []:
                name = f["path"] + ("/" if f.get("folder") else "")
                row = QTreeWidgetItem([name, human_size(f.get("size") or 0)])
                row.setToolTip(0, name)
                top.addChild(row)
            listing.addTopLevelItem(top)
            top.setExpanded(len(self.items) == 1)
        self.add_widget(listing)
        self.listing = listing
        text = (
            f"{_count(len(files), 'file')}, {human_size(size)} freed. The record stays and "
            "says what was removed, with each file's hash; it can no longer be restored."
            if files
            else "Its files are already gone from disk. It will be deleted and cannot be restored."
        )
        if any(i.get("kind") not in ("work_version", "publish_version") for i in self.items):
            text += " It leaves the tree, and its name is free for a new one."
        summary = QLabel(text)
        summary.setWordWrap(True)
        set_role(summary, "muted")
        self.add_widget(summary)
        if used:
            self.add_check("allow_used", "Delete anyway: I know these versions lose these files")
        if any(not i.get("deleted") for i in self.items):
            self.add_text("reason", "Why", "", "Optional, kept with the delete")
        self.add_text("typed", "Type its name to confirm", "", self.typed)
        self.validate = self._problem
        self.apply = self._run
        self.recheck()
        # Only the file list gives way on a short screen: wrapped warnings never overlap.
        natural = self.sizeHint().height()
        self.setMinimumHeight(natural - max(0, listing.sizeHint().height() - 90))
        return True

    def _problem(self, _dialog=None) -> str:
        if "allow_used" in self.fields and not self.value("allow_used"):
            return "Other versions still use it: tick Delete anyway first."
        if self.value("typed").strip() != self.typed:
            return f"Type {self.typed} to delete it permanently."
        return ""

    def _run(self, _dialog=None) -> dict[str, Any]:
        return self.api.call(
            "purge.delete_permanently",
            record_ids=self.record_ids,
            reason=(self.value("reason").strip() if "reason" in self.fields else ""),
            allow_used="allow_used" in self.fields and bool(self.value("allow_used")),
        )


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
            "be restored. Items other versions still use are not ticked: their scenes would "
            "lose these files."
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
        self.list.setColumnCount(5)
        self.list.setHeaderLabels(["Deleted item", "Deleted by", "Why", "Size", "Still used by"])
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
                    _count(len(entry["used_by"]), "version") if entry.get("used_by") else "",
                ]
            )
            item.setData(0, _ID_ROLE, entry["record_id"])
            # Still used downstream (TM5-175): never ticked for the owner, only by them.
            used = bool(entry.get("used_by"))
            item.setCheckState(0, Qt.CheckState.Unchecked if used else Qt.CheckState.Checked)
            item.setToolTip(0, "\n".join(f["path"] for f in entry.get("files") or []))
            if used:
                item.setToolTip(4, used_text(entry["used_by"], limit=20))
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
        used = [u for e in chosen for u in e.get("used_by") or []]
        warning = (
            f" {_count(len(used), 'version')} still use ticked items and will no longer find "
            f"their files:\n{used_text(used)}"
            if used
            else ""
        )
        if not confirm(
            self,
            "Purge deleted files",
            f"Remove {_count(files, 'file')} ({size}) from disk for good?",
            "The records stay and say what was removed, with each file's hash; these items "
            "can no longer be restored." + warning,
            action="Purge",
            danger=True,
        ):
            return False
        try:
            result = self.api.call(
                "purge.run",
                record_ids=[e["record_id"] for e in chosen],
                older_than_days=self.days(),
                allow_used=bool(used),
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
