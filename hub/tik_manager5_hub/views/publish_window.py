"""The publish window: TM4's Publish Scene, with its validators and extracts, in the hub
(TM5-103, decision 0012).

Opened from the DCC's bar, it shows what the publish will do before anything runs
(``dcc.publish_plan``): the work, about which publish version it becomes, one row per
check and one per extract. The artist runs the checks, fixes or selects what they found,
ignores an ignorable failure with a reason, switches optional extracts off, sets their
values for this publish, writes the notes and publishes. The publish runs as a job in the
DCC (``dcc.publish_start``) and the rows follow it live (``dcc.publish_progress``); a
failure stays in its row with its message and detail, never in a popup.

A workflow file (an advanced publish, decision 0019) may run one plugin in several steps,
so a row stands for a step: ``checks``, ``reasons`` and the extracts' choices are kept by
the step's id where the plan gives one, else by the plugin's name, and go back to the DCC
that way.

Better than TM4: a check's result is tied to the saved scene it ran on, so a result from
before a save shows as stale; an ignore needs a reason, and every result is recorded on
the publish version.

For a project linked to a production tracker (TM5-144), a row under the notes names the
tracker task the publish posts to, with its status at the last sync, and a "Status to"
choice: the statuses the studio lets artists set, the link's default first selected, or
"Leave as is". The thumbnail and preview movie go up with the post.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub import theme
from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.category_publish import _SettingsForm

if TYPE_CHECKING:
    from tik_manager5_hub.views.send_review import OpenNotes

#: How a check's state reads in its row, and its colour role.
STATES = {
    "idle": ("Not run", "muted"),
    "running": ("Running...", "muted"),
    "ok": ("Passed", "live"),
    "warning": ("Warning", "warning"),
    "failed": ("Failed", "danger"),
    "ignored": ("Ignored", "warning"),
    "stale": ("Scene changed", "muted"),
    "unavailable": ("Not in this DCC", "muted"),
    "skipped": ("Skipped", "muted"),
    "not_run": ("Did not run", "muted"),
}

POLL_MS = 250


def _unsaved_text(plan: dict[str, Any]) -> str:
    """Where a publish keeps the scene's unsaved changes (decisions 0017 and 0018)."""
    if plan.get("saves_over", True):
        return (
            f"The scene has unsaved changes: they are saved over v{plan['work_version']:03d} first."
        )
    return (
        f"The scene has unsaved changes, and v{plan['work_version']:03d} cannot be saved over: "
        "they are saved as a new work version first."
    )


def _state_text(state: str, message: str) -> str:
    """An extract's state with why, in one cell. A message may start with the state itself
    (``Skipped: USD did not run.``): it is said once."""
    text = STATES.get(state, (state, ""))[0]
    if not message or message.startswith(f"{text}: "):
        return message or text
    return f"{text}: {message}"


def _key(entry: dict[str, Any]) -> str:
    """What a check or an extract of the plan goes by: its step, else its plugin."""
    return str(entry.get("step") or entry["plugin"])


def _names(entries: list[dict[str, Any]]) -> dict[str, str]:
    """The name to show for each check or extract, by its key: its label, with the step's
    id when several steps of its plugin share the label."""
    shared = Counter((entry["plugin"], entry["label"]) for entry in entries)
    return {
        _key(e): f"{e['label']} ({_key(e)})" if shared[e["plugin"], e["label"]] > 1 else e["label"]
        for e in entries
    }


class PublishWindow(QDialog):
    """``api`` is attached to the DCC's sidecar; ``background`` runs the calls. On success
    ``result`` holds the publish's DccResult and the dialog is accepted."""

    def __init__(self, api: HubApi, background, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Publish")
        self.resize(1100, 820)
        self.api = api
        self.background = background
        self.plan: dict[str, Any] = {}
        self.checks: dict[str, dict[str, Any]] = {}
        self.check_names: dict[str, str] = {}
        self.reasons: dict[str, str] = {}
        self.scene_hash: str | None = None
        self.result: dict[str, Any] | None = None
        self.events: list[dict[str, Any]] = []
        #: Asks the artist why a check may be ignored; returns "" for no answer.
        self.ask_reason: Callable[[str], str] = self._ask_reason
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._poll)
        #: The work's open review notes to tick (TM5-200); None when it has none.
        self.open_notes: OpenNotes | None = None
        self._extract_values: dict[str, dict] = {}
        #: The extracts the artist switched off, by key. Kept while a plan skips one by its
        #: condition, whose box is then off without the artist.
        self._off: set[str] = set()
        self._shown_extract: str | None = None

        outer = QVBoxLayout(self)
        self.header = QLabel("Reading what this publish will do...")
        set_role(self.header, "title")
        self.header.setWordWrap(True)
        self.subheader = QLabel("")
        set_role(self.subheader, "muted")
        self.subheader.setWordWrap(True)
        outer.addWidget(self.header)
        outer.addWidget(self.subheader)

        split = QSplitter(Qt.Orientation.Vertical)
        outer.addWidget(split, 1)

        checks_box = QWidget()
        checks_layout = QVBoxLayout(checks_box)
        checks_layout.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        title = QLabel("Validations")
        set_role(title, "section")
        bar.addWidget(title)
        bar.addStretch(1)
        self.validate_button = QPushButton("Validate All")
        self.validate_button.clicked.connect(lambda: self.validate())
        self.fix_all_button = QPushButton("Fix All")
        self.fix_all_button.setToolTip("Run the Fix of every failed check that has one.")
        self.fix_all_button.clicked.connect(self.fix_all)
        bar.addWidget(self.validate_button)
        bar.addWidget(self.fix_all_button)
        checks_layout.addLayout(bar)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Check", "State", "What it found", "", "Ignore"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._show_check_detail)
        checks_layout.addWidget(self.table, 1)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        set_role(self.detail, "muted")
        checks_layout.addWidget(self.detail)
        split.addWidget(checks_box)

        extracts_box = QWidget()
        extracts_layout = QHBoxLayout(extracts_box)
        extracts_layout.setContentsMargins(0, 0, 0, 0)
        left = QVBoxLayout()
        title = QLabel("Extracts")
        set_role(title, "section")
        left.addWidget(title)
        self.extracts = QTableWidget(0, 3)
        self.extracts.setHorizontalHeaderLabels(["Extract", "Writes", "State"])
        self.extracts.verticalHeader().hide()
        self.extracts.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.extracts.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        eheader = self.extracts.horizontalHeader()
        eheader.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        eheader.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.extracts.itemSelectionChanged.connect(self._show_extract_settings)
        left.addWidget(self.extracts, 1)
        extracts_layout.addLayout(left, 3)
        self.form = _SettingsForm()
        self.form.setTitle("Settings for this publish")
        extracts_layout.addWidget(self.form, 2)
        split.addWidget(extracts_box)

        notes_box = QWidget()
        notes_layout = QVBoxLayout(notes_box)
        notes_layout.setContentsMargins(0, 0, 0, 0)
        title = QLabel("Notes")
        set_role(title, "section")
        notes_layout.addWidget(title)
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText("What is in this publish? (required)")
        self.notes.textChanged.connect(self._update_buttons)
        notes_layout.addWidget(self.notes, 1)
        #: One row per linked tracker: (name, its status combo).
        self.tracker_rows: dict[str, QComboBox] = {}
        self.trackers_box = QVBoxLayout()
        notes_layout.addLayout(self.trackers_box)
        split.addWidget(notes_box)
        split.setSizes([360, 220, 120])

        self._outer = outer
        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        outer.addWidget(self.problem)
        footer = QHBoxLayout()
        self.status = QLabel("")
        set_role(self.status, "muted")
        self.status.setWordWrap(True)
        footer.addWidget(self.status, 1)
        self.send_review = QCheckBox("Send to Review")
        self.send_review.setObjectName("send_to_review")
        self.send_review.setToolTip("Send the publish version for review, with these notes")
        footer.addWidget(self.send_review)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.reject)
        self.publish_button = QPushButton("Publish")
        set_role(self.publish_button, "primary")
        self.publish_button.clicked.connect(self.publish)
        footer.addWidget(self.close_button)
        footer.addWidget(self.publish_button)
        outer.addLayout(footer)
        self._busy = False
        self._update_buttons()

    def show_open_notes(self, notes: list[dict[str, Any]]) -> None:
        """List the work's open review notes, for the ones this publish answers."""
        if not notes:
            return
        from tik_manager5_hub.views.send_review import OpenNotes

        self.open_notes = OpenNotes()
        self._outer.insertWidget(self._outer.indexOf(self.problem), self.open_notes)
        self.open_notes.set_notes(notes)

    # -- calls -----------------------------------------------------------------------------

    def _call(
        self,
        method: str,
        done: Callable[[Any], None],
        on_failed: Callable[[], None] | None = None,
        **params: Any,
    ) -> None:
        self._set_busy(True)

        def finished(result: Any) -> None:
            self._set_busy(False)
            done(result)

        def failed(exc: BaseException) -> None:
            if on_failed is not None:
                on_failed()  # before the busy redraw, so the rows draw what it put back
            self._set_busy(False)
            self.show_problem(exc.message if isinstance(exc, HubError) else str(exc))

        self.background.run(lambda: self.api.call(method, **params), finished, failed)

    def _set_busy(self, busy: bool) -> None:
        changed = busy != self._busy
        self._busy = busy
        if changed and self.checks:
            self._fill_checks()  # the rows' Run, Fix, Select and Ignore follow the flag
        self._update_buttons()

    def load(self) -> None:
        """Read the plan: what this publish will do."""
        self._call("dcc.publish_plan", self.show_plan)

    def show_plan(self, plan: dict[str, Any]) -> None:
        self.plan = plan
        if not plan.get("ok"):
            self.header.setText("Nothing to publish")
            self.show_problem(plan.get("message") or "The scene is not a work version.")
            # The previous plan's checks and buttons must not stay usable.
            self.checks = {}
            self._fill_checks()
            self._update_buttons()
            return
        self.header.setText(
            f"Publish {plan['work_name']}  ·  {plan['category']}  ·  about publish version "
            f"v{plan['expected_number']:03d}"
        )
        sub = f"From work version v{plan['work_version']:03d}. "
        sub += "The number is claimed when the files are written."
        if plan.get("modified"):
            sub += " " + _unsaved_text(plan)
        if plan.get("details"):
            sub += "\n" + "\n".join(plan["details"])
        folder = self._folder_text()
        if folder:
            sub += "\n" + folder
        self.subheader.setText(sub)
        validations = plan.get("validations") or []
        self.checks = {_key(c): dict(c) for c in validations}
        self.check_names = _names(validations)
        for key, check in self.checks.items():
            if check["state"] == "skipped":  # its condition does not hold: nothing to ignore
                self.reasons.pop(key, None)
        self._fill_checks()
        self._fill_trackers(plan.get("trackers") or [])
        # Read again after a failed publish: the extracts turned off and the values set for
        # this publish stay, as the notes, the reasons and the tracker choice do.
        self._keep_extract_values()
        kept = self._extract_values
        self._shown_extract = None  # clearing the rows must not save the form again
        self.extracts.setRowCount(0)
        extracts = plan.get("extracts") or []
        planned = {_key(e) for e in extracts}
        names = _names(extracts)
        self._extract_values = {k: v for k, v in kept.items() if k in planned}
        self._off &= planned
        for extract in extracts:
            key = _key(extract)
            self._add_extract(dict(extract, label=names[key]), checked=key not in self._off)
        if self.extracts.rowCount():
            self.extracts.selectRow(0)
        self._update_buttons()

    def _folder_text(self) -> str:
        """Where the publish version goes (TM5-158), from the engine's dry run."""
        work_version_id = getattr(self, "work_version_id", None)
        if not work_version_id:
            return ""
        try:
            found = self.api.call("publish_versions.plan", work_version_id=work_version_id)
        except Exception:  # noqa: BLE001 - only a preview
            return ""
        return f"Writes to {found['abs_folder']}" if found.get("ok") else ""

    def _restore(self, before: dict[str, str]) -> None:
        """Put back the states a failed call marked running: nothing ran."""
        for name, state in before.items():
            check = self.checks.get(name)
            if check is not None and check.get("state") == "running":
                check["state"] = state

    def _states(self, names: list[str]) -> dict[str, str]:
        return {n: self.checks[n].get("state") for n in names if n in self.checks}

    def validate(self, plugin: str | None = None) -> None:
        names = [plugin] if plugin else list(self.checks)
        before = self._states(names)
        for name in names:
            check = self.checks.get(name)
            if check is not None and check.get("state") != "unavailable":
                check["state"] = "running"
        if self._busy:
            self._fill_checks()  # once, not once per check
        # Else _call's _set_busy(True) redraws the rows, disabled.
        params: dict[str, Any] = {"plugin": plugin} if plugin else {}
        self._call("dcc.validate", self._checked, on_failed=lambda: self._restore(before), **params)

    def _checked(self, result: dict[str, Any]) -> None:
        if result.get("scene_hash"):
            if self.scene_hash and result["scene_hash"] != self.scene_hash:
                # The scene was saved since the other checks ran: they say nothing now.
                for check in self.checks.values():
                    if check["state"] in ("ok", "warning", "failed"):
                        check["state"] = "stale"
            self.scene_hash = result["scene_hash"]
        for check in result.get("checks") or []:
            key = _key(check)
            self.checks[key] = dict(self.checks.get(key, {}), **check)
            if check["state"] != "failed":
                self.reasons.pop(key, None)
        self._fill_checks()
        self.status.setText(result.get("message") or "")
        self._update_buttons()

    def fix(self, plugin: str) -> None:
        before = self._states([plugin])
        self._set_state(plugin, "running")
        self._call("dcc.fix", self._checked, on_failed=lambda: self._restore(before), plugin=plugin)

    def fix_all(self) -> None:
        names = [n for n, c in self.checks.items() if c["state"] == "failed" and c["fixable"]]
        if not names:
            return

        def step(result: dict[str, Any] | None = None) -> None:
            if result is not None:
                self._checked(result)
            if names:
                name = names.pop(0)
                before = self._states([name])
                self._set_state(name, "running")
                self._call("dcc.fix", step, on_failed=lambda: self._restore(before), plugin=name)

        step()

    def select(self, plugin: str) -> None:
        self._call(
            "dcc.select", lambda r: self.status.setText(r.get("message") or ""), plugin=plugin
        )

    # -- ignore ----------------------------------------------------------------------------

    def _ask_reason(self, label: str) -> str:
        text, ok = QInputDialog.getText(
            self, "Ignore a check", f"Why may {label} be ignored for this publish?"
        )
        return text.strip() if ok else ""

    def set_ignored(self, plugin: str, on: bool) -> None:
        if on:
            reason = self.ask_reason(self._check_name(plugin))
            if not reason:
                self._fill_checks()  # no reason: the box goes back off
                return
            self.reasons[plugin] = reason
        else:
            self.reasons.pop(plugin, None)
        self._fill_checks()
        self._update_buttons()

    # -- publish ---------------------------------------------------------------------------

    def blocking(self) -> list[str]:
        """The checks that stop the publish: failed and not ignored."""
        return [
            self._check_name(n)
            for n, c in self.checks.items()
            if c["state"] == "failed" and n not in self.reasons
        ]

    def options(self) -> dict[str, Any]:
        self._keep_extract_values()
        skipped = self._skipped_extracts()
        settings = {k: v for k, v in self._extract_values.items() if v and k not in skipped}
        out = {
            "notes": self.notes.toPlainText().strip(),
            "ignore": dict(self.reasons),
            "skip": self._switched_off(),
            "settings": settings,
        }
        if self.tracker_rows:
            out["tracker"] = {
                name: str(combo.currentData() or "") for name, combo in self.tracker_rows.items()
            }
        return out

    def _fill_trackers(self, choices: list[dict[str, Any]]) -> None:
        """A row per linked tracker: the task and its status, and the Status to choice
        (kept when the plan is read again)."""
        kept = {name: combo.currentData() for name, combo in self.tracker_rows.items()}
        while self.trackers_box.count():
            item = self.trackers_box.takeAt(0)
            layout = item.layout()
            while layout is not None and layout.count():
                widget = layout.takeAt(0).widget()
                if widget is not None:
                    widget.deleteLater()
        self.tracker_rows = {}
        for choice in choices:
            row = QHBoxLayout()
            now = f" (now {choice['status']})" if choice.get("status") else ""
            label = QLabel(f"{choice['label']} task {choice['task']}{now}. Status to:")
            label.setToolTip(
                "The publish posts its notes, thumbnail and preview to this task on "
                f"{choice['label']} and moves it to the status picked here."
            )
            combo = QComboBox()
            combo.addItem("Leave as is", "")
            for status in choice.get("statuses") or []:
                combo.addItem(status, status)
            if not choice.get("statuses"):
                combo.setToolTip(
                    f"No statuses known yet: sync with {choice['label']} once to pick one."
                )
            wanted = kept.get(choice["tracker"], choice.get("default") or "")
            combo.setCurrentIndex(max(combo.findData(wanted), 0))
            row.addWidget(label)
            row.addWidget(combo)
            row.addStretch(1)
            self.trackers_box.addLayout(row)
            self.tracker_rows[choice["tracker"]] = combo

    def publish(self) -> None:
        options = self.options()
        if not options["notes"]:
            self.show_problem("Write what is in this publish first.")
            return
        blocking = self.blocking()
        if blocking:
            self.show_problem(
                f"{', '.join(blocking)} failed. Fix it, or ignore it with a reason, to publish."
            )
            return
        planned = {_key(extract) for extract in self._planned_extracts()}
        refused = self.form.problems(planned - set(options["skip"]) - self._skipped_extracts())
        if refused:
            self.form.show_problems()
            self.show_problem(" ".join(refused))
            return
        self.show_problem("")
        self.events = []
        self.status.setText("Publishing...")

        def started(answer: dict[str, Any]) -> None:
            self._timer.start()
            self._set_busy(True)

        self._call("dcc.publish_start", started, **options)

    def _poll(self) -> None:
        try:
            state = self.api.call("dcc.publish_progress", since=len(self.events))
            changed = False
            for event in state.get("events") or []:
                self.events.append(event)
                changed = self._show_event(event, refresh=False) or changed
            if changed:
                self._fill_checks()  # once per batch, not once per event
            ended = not state.get("running") and state.get("result") is not None
        except Exception as exc:  # noqa: BLE001 - a bad answer must not keep polling forever
            self._timer.stop()
            self._set_busy(False)
            self.show_problem(exc.message if isinstance(exc, HubError) else str(exc))
            return
        if ended:
            self._timer.stop()
            self._set_busy(False)
            self._finished(state["result"])

    def _show_event(self, event: dict[str, Any], refresh: bool = True) -> bool:
        """Show one progress event; True when it changed a check. With ``refresh`` off
        the checks table is left for the caller to redraw once."""
        name, state = event.get("plugin", ""), event.get("state", "")
        changed = False
        checks = {key: check.get("plugin") for key, check in self.checks.items()}
        key = self._event_key(event, checks) if event.get("kind") == "validator" else None
        if key is not None:
            check = self.checks[key]
            check["state"] = "ignored" if event.get("ignored") else state
            if "message" in event:
                check["message"] = event["message"]
                check["detail"] = event.get("detail", "")
            changed = True
            if refresh:
                self._fill_checks()
        elif event.get("kind") == "extractor":
            items = [self.extracts.item(row, 1) for row in range(self.extracts.rowCount())]
            extracts = {
                item.data(Qt.ItemDataRole.UserRole): item.data(Qt.ItemDataRole.UserRole + 1)
                for item in items
            }
            key = self._event_key(event, {k: e["plugin"] for k, e in extracts.items()})
            if key is not None:
                row = self._extract_row(key)
                message = event.get("message") or ""
                item = QTableWidgetItem(
                    _state_text(state, "" if state in ("ok", "running") else message)
                )
                item.setToolTip(event.get("detail") or message)
                if state == "skipped":
                    item.setForeground(QColor(theme.current()["muted"]))
                self.extracts.setItem(row, 2, item)
        self.status.setText(f"{name}: {STATES.get(state, (state, ''))[0]}")
        return changed

    @staticmethod
    def _event_key(event: dict[str, Any], plugins: dict[str, str]) -> str | None:
        """Which of the rows ``{key: plugin}`` a step's event is about: the step's own, else
        the plugin's (a category's checks are named by plugin)."""
        for key in (event.get("step"), event.get("plugin")):
            if key in plugins and plugins[key] == event.get("plugin"):
                return key
        return None

    def _check_name(self, key: str) -> str:
        return self.check_names.get(key) or self.checks[key]["label"]

    def _finished(self, result: dict[str, Any]) -> None:
        self.result = result
        lines = [str(d) for d in result.get("details") or [] if d]
        if result.get("ok"):
            self.status.setText(result.get("message") or "Published.")
            self.accept()
            return
        self.show_problem("\n".join([result.get("message") or "The publish failed."] + lines))
        self.load()  # the expected number and the checks' states move on

    # -- rows ------------------------------------------------------------------------------

    def _fill_checks(self) -> None:
        selected = self._selected_check()
        self.table.setRowCount(0)
        for name, check in self.checks.items():
            row = self.table.rowCount()
            self.table.insertRow(row)
            label = QTableWidgetItem(self._check_name(name))
            label.setData(Qt.ItemDataRole.UserRole, name)
            label.setToolTip(check.get("description") or check["label"])
            self.table.setItem(row, 0, label)
            state = (
                "ignored" if name in self.reasons and check["state"] == "failed" else check["state"]
            )
            text, role = STATES.get(state, (state, "muted"))
            badge = QLabel(text)
            set_role(badge, role)
            self.table.setCellWidget(row, 1, badge)
            message = check.get("message") or ""
            if name in self.reasons:
                message += f"  (ignored: {self.reasons[name]})"
            found = QTableWidgetItem(message)
            if state == "skipped":
                found.setForeground(QColor(theme.current()["muted"]))
            self.table.setItem(row, 2, found)
            actions = QWidget()
            layout = QHBoxLayout(actions)
            layout.setContentsMargins(2, 0, 2, 0)
            for title, slot, enabled in (
                ("Run", lambda _=False, n=name: self.validate(n), state != "unavailable"),
                (
                    "Fix",
                    lambda _=False, n=name: self.fix(n),
                    state == "failed" and check["fixable"],
                ),
                (
                    "Select",
                    lambda _=False, n=name: self.select(n),
                    check["state"] in ("failed", "warning") and check["selectable"],
                ),
            ):
                button = QPushButton(title)
                set_role(button, "small")
                button.setEnabled(enabled and not self._busy)
                button.clicked.connect(slot)
                layout.addWidget(button)
            self.table.setCellWidget(row, 3, actions)
            ignore = QCheckBox()
            ignore.setChecked(name in self.reasons)
            ignore.setEnabled(check["ignorable"] and check["state"] == "failed" and not self._busy)
            if not check["ignorable"]:
                ignore.setToolTip("This check cannot be ignored.")
            ignore.toggled.connect(lambda on, n=name: self.set_ignored(n, on))
            holder = QWidget()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            hl.addWidget(ignore)
            self.table.setCellWidget(row, 4, holder)
            if name == selected:
                self.table.selectRow(row)

    def _selected_check(self) -> str | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        return self.table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)

    def _show_check_detail(self) -> None:
        name = self._selected_check()
        check = self.checks.get(name or "")
        if not check:
            self.detail.setText("")
            return
        parts = [check.get("description") or ""]
        if check.get("items"):
            shown = ", ".join(check["items"][:20])
            more = len(check["items"]) - 20
            parts.append("Found: " + shown + (f" and {more} more" if more > 0 else ""))
        if check.get("detail"):
            parts.append(check["detail"])
        self.detail.setText("\n".join(p for p in parts if p))

    def _set_state(self, plugin: str, state: str) -> None:
        if plugin in self.checks:
            self.checks[plugin]["state"] = state
            self._fill_checks()

    def _add_extract(self, extract: dict[str, Any], checked: bool = True) -> None:
        row = self.extracts.rowCount()
        self.extracts.insertRow(row)
        key = _key(extract)
        optional = bool(extract.get("optional"))
        skipped = extract.get("state") == "skipped"  # its condition does not hold
        message = extract.get("message") or ""
        box = QCheckBox(extract["label"])
        box.setChecked(not skipped and (checked or not optional))  # a required one is always on
        box.setEnabled(optional and not skipped)
        box.toggled.connect(lambda on: self._set_switched_off(key, not on))
        note = "" if optional else "\nEvery publish of this category writes it."
        if skipped:
            note = f"\n{message}"
        box.setToolTip((extract.get("description") or "") + note)
        holder = QWidget()
        hl = QHBoxLayout(holder)
        hl.setContentsMargins(6, 0, 6, 0)
        hl.addWidget(box)
        self.extracts.setCellWidget(row, 0, holder)
        writes = QTableWidgetItem(", ".join(extract.get("outputs") or []) or "-")
        writes.setData(Qt.ItemDataRole.UserRole, key)
        writes.setData(Qt.ItemDataRole.UserRole + 1, extract)
        self.extracts.setItem(row, 1, writes)
        state = QTableWidgetItem(_state_text("skipped", message) if skipped else STATES["idle"][0])
        if skipped:
            state.setToolTip(message)
            state.setForeground(QColor(theme.current()["muted"]))
        self.extracts.setItem(row, 2, state)

    def _planned_extracts(self) -> list[dict[str, Any]]:
        """The rows' extracts, as the plan gave them."""
        return [
            self.extracts.item(row, 1).data(Qt.ItemDataRole.UserRole + 1)
            for row in range(self.extracts.rowCount())
        ]

    def _skipped_extracts(self) -> set[str]:
        """The extracts whose condition does not hold: the publish skips them by itself."""
        return {_key(e) for e in self._planned_extracts() if e.get("state") == "skipped"}

    def _set_switched_off(self, key: str, off: bool) -> None:
        """The artist's click on an extract's box."""
        if off:
            self._off.add(key)
        else:
            self._off.discard(key)

    def _switched_off(self) -> list[str]:
        """The extracts to leave out of this publish because the artist switched them off, by
        their key. One its condition skips is not among them."""
        skipped = self._skipped_extracts()
        return [
            key
            for row, key in enumerate(map(_key, self._planned_extracts()))
            if key not in skipped
            and not self.extracts.cellWidget(row, 0).findChild(QCheckBox).isChecked()
        ]

    def _extract_row(self, key: str) -> int:
        for row in range(self.extracts.rowCount()):
            if self.extracts.item(row, 1).data(Qt.ItemDataRole.UserRole) == key:
                return row
        return -1

    def _keep_extract_values(self) -> None:
        if self._shown_extract is not None:
            self._extract_values[self._shown_extract] = self.form.values()

    def _show_extract_settings(self) -> None:
        self._keep_extract_values()
        rows = self.extracts.selectionModel().selectedRows()
        if not rows:
            self._shown_extract = None
            self.form.setEnabled(True)
            self.form.show_plugin(None, "", {})
            return
        extract = self.extracts.item(rows[0].row(), 1).data(Qt.ItemDataRole.UserRole + 1)
        self._shown_extract = key = _key(extract)
        plugin = {
            "name": key,  # keeps the form's refused values apart
            "label": extract["label"],
            "settings": extract.get("settings") or {},
        }
        # The fields show this category's values as their defaults, and where each value
        # that is not the plugin's own default came from (TM5-169).
        _with_defaults(plugin["settings"], extract.get("values") or {})
        _with_sources(plugin["settings"], extract.get("sources") or {})
        self.form.show_plugin(
            plugin, self.plan.get("category", ""), self._extract_values.get(key, {})
        )
        # A value could make a condition on it hold, and the row says it is skipped.
        self.form.setEnabled(extract.get("state") != "skipped")

    # -- state -----------------------------------------------------------------------------

    def show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def _update_buttons(self) -> None:
        ready = bool(self.plan.get("ok")) and not self._busy
        self.validate_button.setEnabled(ready and bool(self.checks))
        fixable = any(c["state"] == "failed" and c["fixable"] for c in self.checks.values())
        self.fix_all_button.setEnabled(ready and fixable)
        shortest = max(1, int(getattr(self, "notes_min", 0) or 0))  # TM5-158
        self.publish_button.setEnabled(ready and len(self.notes.toPlainText().strip()) >= shortest)

    def reject(self) -> None:
        """Close, Esc and the window's X ask first while a publish runs in the DCC: closing
        stops the polling, and the hub would never hear how the publish ended."""
        if self._timer.isActive() and not _close_while_publishing(self):
            return
        super().reject()

    def done(self, code: int) -> None:  # noqa: D401 - Qt's name
        self._timer.stop()
        super().done(code)


def _close_while_publishing(parent: QWidget) -> bool:
    """Ask before closing on a publish still running in the DCC; True to close anyway."""
    answer = QMessageBox.question(
        parent,
        "Close while publishing?",
        "The publish is still running in the DCC. Close anyway? The hub will not show how it ends.",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


def _with_defaults(schema: dict[str, Any], values: dict[str, Any]) -> None:
    """Show ``values`` (the category's) as each field's default."""
    for key, spec in schema.items():
        if "group" in spec:
            _with_defaults(spec["group"], values.get(key) or {})
        elif key in values:
            spec["default"] = values[key]


def source_text(source: dict[str, Any]) -> str:
    """``from SH010's start_frame`` for a value's source (TM5-169)."""
    kind = source.get("source")
    if kind == "metadata":
        where = source.get("from") or "the metadata"
        return f"from {where}'s {source.get('key', '')}".rstrip()
    return {
        "studio": "studio setting",
        "project": "project setting",
        "category": "category setting",
        "workflow": "workflow setting",
        "artist": "set for this publish",
    }.get(str(kind), str(kind or ""))


def _with_sources(schema: dict[str, Any], sources: dict[str, Any], prefix: str = "") -> None:
    """Put each value's source on its field (``spec["source"]``), and say which metadata
    a bound setting follows when nothing sets it yet."""
    for key, spec in schema.items():
        dotted = f"{prefix}{key}"
        if "group" in spec:
            _with_sources(spec["group"], sources, f"{dotted}.")
        elif dotted in sources:
            spec["source"] = source_text(sources[dotted])
        elif spec.get("from_metadata"):
            spec["source"] = f"follows {spec['from_metadata']} metadata"
