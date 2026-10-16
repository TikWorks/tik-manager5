"""What the hub shows of local work (TM5-135, decision 0014).

TM4 showed every teammate a red sync warning for any healthy localized version, because it
checked the version's absolute local path on the viewer's own disk. Here everything shown
comes from records (``storage_state``) and, for the one selected version, ``locate``:

- a badge on version rows, in the details and a count in the tree and on work rows
  ("2 not sent"), each with a sentence as its tooltip, a legend, and a "Not sent" filter;
- "Anil's hub is open now" when the owner of an unsent version can be reached;
- Send to Studio, Send All, Ask to Send (the owner sees "Bob asked for v009 [Send]") and
  Mark as Lost, per version or for every version of a dead machine;
- the newest version this machine can open is picked by default, with a warning naming
  the newer one that is elsewhere; Open, Import and Reference say why they cannot run.

``LocalWorkActions`` is a mixin of the main window, next to ``VersionActions``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.api import HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.dialogs import FormDialog
from tik_manager5_hub.views.tree_panel import NODE_ROLE

if TYPE_CHECKING:
    from tik_manager5_hub.main_window import MainWindow

__all__ = ["LEGEND", "LocalWorkActions", "LegendDialog", "local_badge", "unreachable"]

#: Where a file is -> the badge's colours (theme roles).
COLOURS = {
    "origin": ("live", "live_soft"),
    "local": ("warning", "warning_soft"),
    "dirty": ("warning", "warning_soft"),
    "elsewhere": ("warning", "warning_soft"),
    "not_here_yet": ("contrast", "contrast_soft"),
    "lost": ("danger", "danger_soft"),
    "missing": ("danger", "danger_soft"),
}
#: The legend: badge, what it means. Mirrors ``tik_manager5.localization.storage.BADGES``.
LEGEND = (
    ("At studio", "origin", "Saved on a machine, then sent: the file is in the project folder."),
    ("Local (not sent)", "local", "Saved on this machine only. Send to Studio when it is needed."),
    ("Changed since sent", "dirty", "Saved again on this machine after it was sent."),
    (
        "On ANIL-PC (not sent)",
        "elsewhere",
        "Saved on another machine and not sent yet. Ask to Send asks its owner.",
    ),
    (
        "Not here yet",
        "not_here_yet",
        "Sent, but a synced folder has not copied it to this machine yet.",
    ),
    ("Lost", "lost", "Its file was declared lost (a dead disk): it can never be opened."),
    ("Missing", "missing", "Its file is not where it should be."),
)
#: Where nothing can be opened from this machine.
UNREACHABLE = ("elsewhere", "not_here_yet", "lost", "missing")
#: How often the hub says its project is open (seconds); presence goes stale after 3x.
HUB_HEARTBEAT_S = 60


def local_badge(state: dict[str, Any] | None) -> tuple[str, str, str] | None:
    """``(text, fg, bg)`` for a version's storage state, or None when there is nothing to
    say (a version saved at the studio)."""
    if not state:
        return None
    where = state.get("where")
    if where == "origin" and state.get("storage") != "local":
        return None
    fg, bg = COLOURS.get(str(where), ("contrast", "contrast_soft"))
    return str(state.get("badge") or where), fg, bg


def unreachable(version: dict[str, Any]) -> str:
    """Why this machine cannot open the version's file ("" when it can), from records or
    from the selected version's ``location``."""
    found = version.get("location") or {}
    if found.get("where") in UNREACHABLE:
        return str(found.get("reason") or "")
    state = version.get("storage") or {}
    if state.get("where") in ("elsewhere", "lost"):
        return str(state.get("tooltip") or state.get("badge") or "")
    return ""


def with_storage(version: dict[str, Any]) -> dict[str, Any]:
    """A version row with its storage badge and tooltip."""
    state = version.get("storage") or {}
    shown = local_badge(state)
    if shown is None:
        return version
    tip = str(state.get("tooltip") or "")
    asked = int(state.get("requests") or 0)
    if asked:
        tip += f" {asked} request{'s' if asked != 1 else ''} to send it."
    return {**version, "badges": [*version.get("badges", []), shown], "tooltip": tip.strip()}


class LegendDialog(QDialog):
    """What each location badge means."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Where files are")
        self.setMinimumWidth(520)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 18)
        title = QLabel("Where files are")
        set_role(title, "title")
        outer.addWidget(title)
        sub = QLabel(
            "Every version is a record at the studio; with Localization its file may be "
            "on one machine until it is sent. Nobody's local folder is ever shown."
        )
        sub.setWordWrap(True)
        set_role(sub, "muted")
        outer.addWidget(sub)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        for row, (text, where, meaning) in enumerate(LEGEND):
            pill = QLabel(text)
            set_role(pill, _pill_role(where))
            pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(pill, row, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            label = QLabel(meaning)
            label.setWordWrap(True)
            grid.addWidget(label, row, 1)
        grid.setColumnStretch(1, 1)
        outer.addLayout(grid)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        outer.addLayout(row)


def _pill_role(where: str) -> str:
    fg = COLOURS.get(where, ("contrast", ""))[0]
    return {"live": "badge-live", "danger": "badge-deleted", "warning": "badge-promoted"}.get(
        fg, "badge"
    )


class LocalWorkActions:
    """Local work in the main window (see the module docstring)."""

    # -- set up --------------------------------------------------------------------------

    def setup_local_work(self: MainWindow) -> None:
        self.local_overview: dict[str, Any] = {}
        self._local_token = 0
        self._hub_said_open_for = ""
        panel = self.works_panel
        self.send_all_button = panel.add_action(QPushButton("Send All"))
        self.send_all_button.setObjectName("send_all")
        self.send_all_button.setToolTip(
            "Send every version you saved on this machine and never sent to the studio"
        )
        self.send_all_button.clicked.connect(lambda: self.send_versions(None))
        self.send_all_button.hide()
        self.unsent_chip = QPushButton("Not sent")
        self.unsent_chip.setObjectName("unsent_chip")
        self.unsent_chip.setCheckable(True)
        set_role(self.unsent_chip, "chip")
        self.unsent_chip.setToolTip("Only works with versions not sent to the studio")
        self.unsent_chip.toggled.connect(lambda _on: panel._refilter_works())
        # In the header, by Send All: the filter row has no room to spare.
        panel.actions.insertWidget(0, self.unsent_chip)
        self.unsent_chip.hide()
        self.legend_button = QPushButton("?")
        self.legend_button.setObjectName("local_legend")
        self.legend_button.setToolTip("What the location badges mean")
        self.legend_button.clicked.connect(self.show_local_legend)
        panel.actions.insertWidget(1, self.legend_button)
        self.legend_button.hide()
        panel.extra_filter = self._local_filter
        # "Bob asked for v009 [Send]": requests waiting for this person.
        self.requests_banner = QFrame()
        self.requests_banner.setObjectName("send_requests")
        set_role(self.requests_banner, "banner")
        self.requests_layout = QVBoxLayout(self.requests_banner)
        self.requests_layout.setContentsMargins(12, 8, 12, 8)
        self.requests_layout.setSpacing(4)
        panel.layout().insertWidget(1, self.requests_banner)
        self.requests_banner.hide()
        # Local Files (TM5-136), in the header beside Settings.
        self.local_files_button = QPushButton("Local Files")
        self.local_files_button.setObjectName("local_files")
        self.local_files_button.setToolTip(
            "This machine's copies of the project's files: Make Available Locally, Free "
            "Local Space, Verify, the Unsent Work report"
        )
        set_role(self.local_files_button, "ghost")
        self.local_files_button.clicked.connect(self.show_local_files)
        header = self.settings_button.parentWidget().layout()
        header.insertWidget(header.indexOf(self.settings_button), self.local_files_button)
        self.local_files_button.hide()
        tree_menu = self.tree_panel.build_menu

        def build_tree_menu(node):
            menu = tree_menu(node)
            if node and self._local_enabled() and node.get("kind") != "project":
                menu.addSeparator()
                menu.addAction(
                    "Make Available Locally", lambda: self.make_available([node["id"]])
                ).setToolTip("Copy the newest version of every work below to this machine")
            return menu

        self.tree_panel.build_menu = build_tree_menu
        self.tree_panel.nodes_changed.connect(self.load_local_overview)
        self._hub_timer = QTimer(self, interval=HUB_HEARTBEAT_S * 1000)
        self._hub_timer.timeout.connect(self._hub_heartbeat)
        self._hub_timer.start()

    def _local_enabled(self: MainWindow) -> bool:
        overview = getattr(self, "local_overview", None) or {}
        return bool((overview.get("effective") or {}).get("enabled"))

    def show_local_files(self: MainWindow) -> None:
        from tik_manager5_hub.views.local_files_dialog import LocalFilesDialog

        labels = {n["id"]: str(n.get("label") or "") for n in self.works}
        dialog = LocalFilesDialog(self.api, self.background, labels, parent=self)
        self.local_files_dialog = dialog
        dialog.finished.connect(lambda _r: self.reload())
        dialog.open()

    def make_available(self: MainWindow, ids: list[str]) -> None:
        """Make Available Locally, off the UI thread."""
        api = self.api
        self.set_status("Copying to this machine...")

        def fetch():
            return api.call("local.pull", record_ids=ids)["results"]

        def show(results):
            failed = [r for r in results if not r.get("ok")]
            copied = [r for r in results if r.get("outcome") == "pulled"]
            if failed:
                self.set_status(failed[0]["message"], error=True)
            else:
                self.set_status(
                    f"{len(copied)} file{'s' if len(copied) != 1 else ''} copied to this machine."
                    if copied
                    else "Already on this machine."
                )
            self.reload()

        self._local_run(fetch, show, lambda exc: self.fail(exc, "Could not copy"))

    def build_work_menu(self: MainWindow, work: dict[str, Any]) -> QMenu:
        menu = super().build_work_menu(work)
        if self._local_enabled() and not work.get("deleted"):
            menu.addSeparator()
            menu.addAction(
                "Make Available Locally", lambda: self.make_available([work["id"]])
            ).setToolTip("Copy its newest work version and live publish to this machine")
        return menu

    def show_local_legend(self: MainWindow) -> None:
        dialog = LegendDialog(self)
        self.legend_dialog = dialog
        dialog.open()

    def _local_run(self: MainWindow, fetch, show, failed) -> None:
        """``background.run``, quietly doing nothing once the window is closing."""
        try:
            self.background.run(fetch, show, failed)
        except RuntimeError:  # the worker pool was shut down: the window is closing
            pass

    # -- the overview: counts, Send All, requests ---------------------------------------

    def _hub_heartbeat(self: MainWindow) -> None:
        if not self.api.is_open:
            return
        try:
            self.api.call("local.hub_heartbeat")
            self._hub_said_open_for = self.api.project_root
        except HubError:
            pass  # presence is advisory

    def load_local_overview(self: MainWindow) -> None:
        """Read the overview off the UI thread, then draw it."""
        if not self.api.is_open:
            return
        if self._hub_said_open_for != self.api.project_root:
            self._hub_heartbeat()
        self._local_token += 1
        token, api = self._local_token, self.api

        def fetch():
            return api.call("local.overview")

        def show(found):
            if token == self._local_token:
                self.show_local_overview(found)

        self._local_run(fetch, show, lambda _exc: None)

    def show_local_overview(self: MainWindow, found: dict[str, Any]) -> None:
        self.local_overview = found or {}
        counts = self.local_overview.get("counts") or {}
        enabled = bool((self.local_overview.get("effective") or {}).get("enabled"))
        shown = enabled or bool(counts)
        self.unsent_chip.setVisible(shown)
        self.legend_button.setVisible(shown)
        self.local_files_button.setVisible(shown)
        if not shown and self.unsent_chip.isChecked():
            self.unsent_chip.setChecked(False)
        mine = self.local_overview.get("mine_here") or []
        self.send_all_button.setText(f"Send All ({len(mine)})")
        self.send_all_button.setVisible(bool(mine))
        tree = self.tree_panel
        for node_id, item in tree._items.items():
            node = tree.nodes.get(node_id)
            if node is None:
                continue
            count = int(counts.get(node_id, 0))
            if int(node.get("unsent") or 0) != count:
                node["unsent"] = count
                item.setData(0, NODE_ROLE, node)
        tree.tree.viewport().update()
        self.apply_local_counts()
        self._show_requests(self.local_overview.get("requests") or [])

    def apply_local_counts(self: MainWindow) -> None:
        """Each work row's "N not sent", from the last overview (no call)."""
        counts = (getattr(self, "local_overview", None) or {}).get("counts") or {}

        def counted(work: dict[str, Any]) -> dict[str, Any]:
            count = int(counts.get(work["id"], 0))
            return work if int(work.get("unsent") or 0) == count else {**work, "unsent": count}

        panel = self.works_panel
        panel._all_works = [counted(w) for w in panel._all_works]
        panel.update_rows(panel.works, counted)

    def _local_filter(self: MainWindow, work: dict[str, Any]) -> bool:
        if not self.unsent_chip.isChecked():
            return True
        counts = (self.local_overview or {}).get("counts") or {}
        return bool(counts.get(work["id"]))

    def _show_requests(self: MainWindow, requests: list[dict[str, Any]]) -> None:
        layout = self.requests_layout
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
            elif item.layout() is not None:
                _clear(item.layout())
        works = {w["id"]: w for w in self.works}
        shown = requests[:3]
        for request in shown:
            row = QHBoxLayout()
            work = works.get(request.get("work_id")) or {}
            what = "publish " if request.get("kind") == "publish_version" else ""
            name = work.get("label") or "a work"
            text = f"{request.get('by')} asked for {name} {what}v{int(request['number']):03d}"
            if request.get("note"):
                text += f": “{request['note']}”"
            label = QLabel(text)
            label.setWordWrap(True)
            row.addWidget(label, 1)
            send = QPushButton("Send")
            send.setObjectName(f"send_request:{request['record_id']}")
            set_role(send, "small")
            send.clicked.connect(lambda _=False, r=request: self.send_versions([r["record_id"]]))
            row.addWidget(send)
            layout.addLayout(row)
        if len(requests) > len(shown):
            more = QLabel(f"and {len(requests) - len(shown)} more")
            set_role(more, "muted")
            layout.addWidget(more)
        self.requests_banner.setVisible(bool(requests))

    # -- version rows and details -----------------------------------------------------

    def local_versions(
        self: MainWindow, versions: list[dict[str, Any]], select: str | None
    ) -> tuple[list[dict[str, Any]], str | None]:
        """Badges on the rows; with nothing asked for, the newest version this machine can
        open is selected (a newer one may be on another machine, not sent)."""
        versions = [with_storage(v) for v in versions]
        if select or not versions or versions[0].get("kind") != "work_version":
            return versions, select
        newest = versions[0]
        if not unreachable(newest):
            return versions, select
        reachable = next((v for v in versions if not unreachable(v)), None)
        if reachable is None:
            return versions, select
        state = newest.get("storage") or {}
        where = (
            f"is on {state.get('host')}, not sent yet"
            if state.get("where") == "elsewhere"
            else f"is {str(state.get('badge') or 'not here').lower()}"
        )
        self.set_status(
            f"{newest['number_text']} {where}; {reachable['number_text']} is the newest "
            "you can open."
        )
        newer = [v for v in versions if v["number"] > reachable["number"]]
        reachable = {**reachable, "newer_elsewhere": [v["number_text"] for v in newer]}
        versions = [reachable if v["id"] == reachable["id"] else v for v in versions]
        return versions, reachable["id"]

    def show_local_state(self: MainWindow, version: dict[str, Any] | None) -> None:
        """The selected version's location in the details, with what can be done; Open,
        Import and Reference say why they cannot run when the file is out of reach."""
        if version is None:
            return
        state = version.get("storage") or {}
        if local_badge(state) is None and not version.get("newer_elsewhere"):
            return
        api, version_id = self.api, version["id"]

        def fetch():
            return api.call("local.locate", record_id=version_id)

        def show(found):
            selected = self.works_panel.selected_version()
            if selected is None or selected.get("id") != version_id:
                return
            self._local_card({**selected, "location": found})

        self._local_card(version)
        self._local_run(fetch, show, lambda _exc: None)

    def _local_card(self: MainWindow, version: dict[str, Any]) -> None:
        details = self.details
        old = details.findChild(QFrame, "local_state")
        if old is not None:
            old.setParent(None)
            old.deleteLater()
        state = version.get("storage") or {}
        found = version.get("location") or {}
        where = found.get("where") or state.get("where")
        card = QFrame()
        card.setObjectName("local_state")
        role = "banner" if where != "origin" or found.get("dirty") else "card"
        set_role(card, "error" if where in ("lost", "missing") else role)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(6)
        reason = str(found.get("reason") or state.get("tooltip") or "")
        if state.get("hub_open") and where == "elsewhere":
            reason += f" {state.get('owner')}'s hub is open now."
        if version.get("newer_elsewhere"):
            reason = (
                f"Newer: {', '.join(version['newer_elsewhere'])}, not on this machine. " + reason
            )
        text = QLabel(reason.strip())
        text.setObjectName("local_reason")
        text.setWordWrap(True)
        layout.addWidget(text)
        row = QHBoxLayout()
        row.setSpacing(6)
        for key, label, tip in self._local_choices(version, where, found, state):
            button = QPushButton(label)
            button.setObjectName(f"local:{key}")
            set_role(button, "small")
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, k=key: self.local_action(k, version))
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        # Under the number, its badges and the author line.
        details.body.insertWidget(min(5, details.body.count()), card)
        why = unreachable(version)
        if why:
            for label in details.findChildren(QLabel):
                if label.text() == "The scene file is missing on disk.":
                    label.setText("Not on this machine: see above.")
                    set_role(label, "muted")
            for button in details.findChildren(QPushButton):
                text = button.text()
                if text.startswith(("Open", "Load", "Import", "Reference", "Publish Snapshot")):
                    if text == "Open folder":
                        continue
                    button.setEnabled(False)
                    button.setToolTip(why)

    def _local_choices(self, version, where, found, state) -> list[tuple[str, str, str]]:
        me = str((self.api.project or {}).get("actor") or "").split("@", 1)[0]
        mine = state.get("owner") == me
        out = []
        if where == "local" and state.get("unsent"):
            out.append(("send", "Send to Studio", "Copy it to the project folder, verified"))
        elif where == "origin" and found.get("dirty"):
            out.append(("send", "Send Again", "Replace the studio's copy with this newer save"))
        if where == "elsewhere":
            out.append(("ask", "Ask to Send...", f"Ask {state.get('owner')} to send it"))
        if where in ("elsewhere", "missing") and state.get("unsent"):
            out.append(("lost", "Mark as Lost...", "Its file is gone for good"))
            if where == "elsewhere" and state.get("host") and not mine:
                out.append(
                    (
                        "host_lost",
                        f"{state['host']} is gone...",
                        f"Mark every version only on {state['host']} as lost",
                    )
                )
        return out

    # -- menus and guards -------------------------------------------------------------

    def build_version_menu(self: MainWindow, version: dict[str, Any]) -> QMenu:
        menu = super().build_version_menu(version)
        why = unreachable(version)
        if why:
            menu.setToolTipsVisible(True)
            for action in menu.actions():
                text = action.text()
                if text.startswith(("Open in", "Load in", "Import", "Reference", "Publish S")):
                    action.setEnabled(False)
                    action.setToolTip(why)
        state = version.get("storage") or {}
        choices = self._local_choices(version, state.get("where"), {}, state)
        if self._local_enabled() and state.get("where", "origin") == "origin":
            choices.append(("pull", "Make Available Locally", "Copy it from the studio, verified"))
        if choices:
            menu.addSeparator()
            for key, label, tip in choices:
                action = menu.addAction(label, lambda k=key: self.local_action(k, version))
                action.setToolTip(tip)
        return menu

    def open_version(self: MainWindow, version: dict[str, Any] | None) -> None:
        why = unreachable(version or {})
        if why:
            self.set_status(why, error=True)
            return
        super().open_version(version)

    def import_publish(self: MainWindow, version: dict[str, Any], reference: bool) -> None:
        why = unreachable(version or {})
        if why:
            self.set_status(why, error=True)
            return
        super().import_publish(version, reference)

    # -- actions ----------------------------------------------------------------------

    def local_action(self: MainWindow, key: str, version: dict[str, Any]) -> None:
        if key == "send":
            self.send_versions([version["id"]])
        elif key == "ask":
            self.ask_to_send(version)
        elif key == "lost":
            self.mark_lost(version)
        elif key == "pull":
            self.make_available([version["id"]])
        elif key == "host_lost":
            self.mark_host_lost(str((version.get("storage") or {}).get("host") or ""))

    def send_versions(self: MainWindow, record_ids: list[str] | None) -> None:
        """Send to Studio (``None``: Send All), off the UI thread."""
        api = self.api
        self.set_status("Sending to the studio...")
        self.send_all_button.setEnabled(False)

        def fetch():
            if record_ids is None:
                return api.call("local.send", all=True)["results"]
            return api.call("local.send", record_ids=record_ids)["results"]

        def show(results):
            self.send_all_button.setEnabled(True)
            failed = [r for r in results if not r.get("ok")]
            if failed:
                self.set_status(failed[0]["message"], error=True)
            elif results:
                self.set_status(
                    results[0]["message"] if len(results) == 1 else f"Sent {len(results)} versions."
                )
            else:
                self.set_status("Nothing to send.")
            self.reload()

        def failed(exc):
            self.send_all_button.setEnabled(True)
            self.fail(exc, "Could not send")

        self._local_run(fetch, show, failed)

    def ask_to_send(self: MainWindow, version: dict[str, Any]) -> None:
        state = version.get("storage") or {}
        dialog = FormDialog(
            self,
            "Ask to Send",
            f"{version.get('number_text', '')} is on {state.get('host') or 'another machine'}. "
            f"{state.get('owner')} sees your request in their hub and can send it.",
            action="Ask",
        )
        dialog.add_text("note", "Note", placeholder="What you need it for (optional)")
        dialog.apply = lambda d: self.api.call(
            "local.request_send", record_id=version["id"], note=d.value("note").strip()
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.set_status(f"Asked {state.get('owner')} to send {version.get('number_text')}.")
            self.reload()

    def mark_lost(self: MainWindow, version: dict[str, Any]) -> None:
        dialog = FormDialog(
            self,
            "Mark as Lost",
            f"{version.get('number_text', '')} will be shown as lost to everyone and can never "
            "be opened or sent. Its record stays.",
            action="Mark as Lost",
            danger=True,
        )
        dialog.add_text("reason", "Reason", placeholder="The disk died, deleted by mistake...")
        dialog.apply = lambda d: self.api.call(
            "local.mark_lost", record_id=version["id"], reason=d.value("reason").strip()
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.set_status(f"Marked {version.get('number_text')} as lost.")
            self.reload()

    def mark_host_lost(self: MainWindow, host: str) -> None:
        dialog = FormDialog(
            self,
            f"{host} is gone",
            f"Every version saved on {host} and never sent will be shown as lost and can "
            "never be opened or sent. Use this for a dead workstation.",
            action="Mark All as Lost",
            danger=True,
        )
        dialog.add_text("reason", "Reason", placeholder=f"{host}'s disk died")
        dialog.apply = lambda d: self.api.call(
            "local.mark_host_lost", host=host, reason=d.value("reason").strip()
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            count = len((dialog.result_value or {}).get("annotations") or [])
            self.set_status(f"Marked {count} version{'s' if count != 1 else ''} on {host} lost.")
            self.reload()


def _clear(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().deleteLater()
        elif item.layout() is not None:
            _clear(item.layout())
