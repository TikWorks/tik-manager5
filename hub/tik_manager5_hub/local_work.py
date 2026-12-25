"""What the hub shows of local work (TM5-135, decision 0014).

TM4 showed every teammate a red sync warning for any healthy localized version, because it
checked the version's absolute local path on the viewer's own disk. Here everything shown
comes from records (``storage_state``) and, for the one selected version, ``locate``:

- a badge on version rows, in the details and a count in the tree and on work rows
  ("2 not sent"), each with a sentence as its tooltip, a legend, and a "Not sent" filter;
- "Adam's hub is open now" when the owner of an unsent version can be reached;
- Send to Studio, Send All, Ask to Send (the owner sees "Bob asked for v009 [Send]") and
  Mark as Lost, per version or for every version of a dead machine;
- the newest version this machine can open is picked by default, with a warning naming
  the newer one that is elsewhere; Open, Import and Reference say why they cannot run.

The transfer queue (TM5-137): the status bar says "This machine only: 7 versions, 2.1 GB,
oldest 4 days [Send All]" (amber a day before ``max_unsent_days``, red after); Send All
queues the sends and the bar shows their progress while the sidecar's worker runs them.
Every half minute the hub asks the sidecar to work the queue (auto-send latest, retries,
what a closed DCC left), and once nobody has used the hub for ``send_when_idle_minutes`` it
queues every unsent version of this person's.

In ZBrush, which runs no Python while idle, files are moved by the hub's own engine
(``HubApi.local``, TM5-182): no timer here asks the DCC anything. It is only asked to read
the project again once something was sent.

``LocalWorkActions`` is a mixin of the main window, next to ``VersionActions``.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
)

from tik_manager5_hub.status import BADGES, badge, badges_tooltip
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.details_parts import lay_out_now
from tik_manager5_hub.views.dialogs import FormDialog
from tik_manager5_hub.views.display import human_size
from tik_manager5_hub.views.tree_panel import NODE_ROLE

if TYPE_CHECKING:
    from tik_manager5_hub.main_window import MainWindow

__all__ = ["LOCATION_KEYS", "LocalWorkActions", "local_badge", "local_key", "unreachable"]

#: The location badges' keys in ``tik_manager5_hub.status.BADGES``.
LOCATION_KEYS = ("at_studio", "local", "dirty", "elsewhere", "not_here_yet", "lost", "missing")
#: Where nothing can be opened from this machine.
UNREACHABLE = ("elsewhere", "not_here_yet", "lost", "missing")
#: How often the hub works the transfer queue (seconds), and polls a running one (ms).
QUEUE_EVERY_S = 30
JOBS_POLL_MS = 1000
#: How often the hub says its project is open (seconds); presence goes stale after 3x.
HUB_HEARTBEAT_S = 60


def local_key(state: dict[str, Any] | None) -> str | None:
    """The ``tik_manager5_hub.status.BADGES`` key of a version's storage state, or None when
    there is nothing to say (a version saved at the studio)."""
    if not state:
        return None
    where = str(state.get("where") or "")
    if where == "origin" and state.get("storage") != "local":
        return None
    if state.get("dirty"):
        return "dirty"
    if where == "origin":
        return "at_studio"
    return where if where in BADGES else "missing"


def local_badge(state: dict[str, Any] | None) -> tuple[str, str, str] | None:
    """``(text, fg, bg)`` for a version's storage state, in the hub's one set of badge
    tones (TM5-173), or None when there is nothing to say."""
    key = local_key(state)
    if key is None:
        return None
    return badge(key, str((state or {}).get("badge") or "") or None)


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
    key = local_key(state)
    if key is None:
        return version
    tip = str(state.get("tooltip") or "")
    asked = int(state.get("requests") or 0)
    if asked:
        tip += f" {asked} request{'s' if asked != 1 else ''} to send it."
    keys = [k for k in version.get("badge_keys") or [] if k not in LOCATION_KEYS] + [key]
    words = {**(version.get("badge_words") or {}), key: str(state.get("badge") or "")}
    badges = [b for b in version.get("badges", []) if b[0] not in {w for w in words.values()}]
    return {
        **version,
        "badge_keys": keys,
        "badge_words": words,
        "badges": [*badges, local_badge(state)],
        "badge_tip": badges_tooltip(keys),
        "tooltip": tip.strip(),
    }


class LocalWorkActions:
    """Local work in the main window (see the module docstring)."""

    # -- set up --------------------------------------------------------------------------

    def setup_local_work(self: MainWindow) -> None:
        self.local_overview: dict[str, Any] = {}
        self._local_token = 0
        self._local_epoch = 0  # bumped only when a project's local work is forgotten
        self._hub_said_open_for = ""
        panel = self.works_panel
        # The status bar (TM5-137): "This machine only: 7 versions, 2.1 GB, oldest 4 days
        # [Send All]", and the transfers' progress.
        self.local_bar = QFrame()
        self.local_bar.setObjectName("local_bar")
        bar = QHBoxLayout(self.local_bar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(8)
        self.local_bar_text = QLabel("")
        self.local_bar_text.setObjectName("local_bar_text")
        bar.addWidget(self.local_bar_text)
        self.send_all_button = QPushButton("Send All")
        self.send_all_button.setObjectName("send_all")
        self.send_all_button.setToolTip(
            "Send every version you saved on this machine and never sent to the studio, in "
            "the background"
        )
        self.send_all_button.clicked.connect(lambda: self.send_versions(None))
        bar.addWidget(self.send_all_button)
        self.statusBar().addPermanentWidget(self.local_bar)
        self.local_bar.hide()
        self.send_all_button.hide()
        self.local_jobs: dict[str, Any] = {}
        self._queue_was_running = False
        self._jobs_sent: set[int] = set()  # the jobs whose send the window already shows
        self._last_input = time.monotonic()
        self._input_watch = _InputWatch(self)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self._input_watch)
        # One more filter in the works' filter menu (a checkable action).
        self.unsent_chip = panel.filters.add_option(
            "unsent", "Not sent", "Only works with versions not sent to the studio"
        )
        self.unsent_chip.setObjectName("unsent_chip")
        self.unsent_chip.setVisible(False)
        self.legend_button = QPushButton("?")
        self.legend_button.setObjectName("local_legend")
        self.legend_button.setToolTip("What the location badges mean")
        self.legend_button.clicked.connect(self.show_local_legend)
        panel.actions.insertWidget(0, self.legend_button)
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
        self.corner_layout.insertWidget(0, self.local_files_button)
        self.local_files_button.hide()
        tree_menu = self.tree_panel.build_menu

        def build_tree_menu(node):
            menu = tree_menu(node)
            no_record = ("project", "group", "review")  # the project, a heading, a queue row
            if node and self._local_enabled() and node.get("kind") not in no_record:
                menu.addSeparator()
                menu.addAction(
                    "Make Available Locally", lambda: self.make_available([node["id"]])
                ).setToolTip("Copy the newest version of every work below to this machine")
            return menu

        self.tree_panel.build_menu = build_tree_menu
        self.tree_panel.nodes_changed.connect(self.load_local_overview)
        self._hub_timer = QTimer(self, interval=HUB_HEARTBEAT_S * 1000)
        self._hub_timer.timeout.connect(self._hub_heartbeat_tick)
        self._hub_timer.start()
        # The transfer queue: worked every half minute; progress polled while it runs.
        self._queue_timer = QTimer(self, interval=QUEUE_EVERY_S * 1000)
        self._queue_timer.timeout.connect(self.run_local_queue)
        self._queue_timer.start()
        self._jobs_timer = QTimer(self, interval=JOBS_POLL_MS)
        self._jobs_timer.timeout.connect(self.load_local_jobs)

    def _local_enabled(self: MainWindow) -> bool:
        overview = getattr(self, "local_overview", None) or {}
        return bool((overview.get("effective") or {}).get("enabled"))

    def _files_api(self: MainWindow) -> Any:
        """What an action on this machine's files runs on: ``HubApi.local``, or with
        localization off the window's own API, never a second engine."""
        return self.api.local if self._local_enabled() else self.api

    def reload_after_transfer(self: MainWindow) -> None:
        """``reload`` once files were sent. Sent by the hub's own engine, their records are
        news to the DCC's, which may answer from a read a moment old: it reads them first."""
        api, epoch = self.api, self._local_epoch
        if api.local is api:
            self.reload()
            return

        def show(_result):
            if epoch == self._local_epoch:
                self.reload()

        self._local_run(lambda: api.call("project.refresh"), show, lambda _exc: None)

    def show_local_files(self: MainWindow) -> None:
        from tik_manager5_hub.views.local_files_dialog import LocalFilesDialog

        labels = {n["id"]: str(n.get("label") or "") for n in self.works}
        limit = (self.local_overview.get("effective") or {}).get("cache_limit_gb") or 0
        dialog = LocalFilesDialog(
            self._files_api(), self.background, labels, parent=self, limit_gb=limit
        )
        dialog.finished.connect(lambda _r: self.reload_after_transfer())
        dialog.open()

    def make_available(self: MainWindow, ids: list[str], with_dependencies: bool = False) -> None:
        """Make Available Locally, off the UI thread; ``with_dependencies`` also copies
        every version they depend on (TM5-175)."""
        api = self._files_api()
        self.set_status("Copying to this machine...")

        def fetch():
            params = {"record_ids": ids}
            if with_dependencies:
                params["with_dependencies"] = True
            return api.call("local.pull", **params)["results"]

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
        # Help > Colours and Badges: the one place colours and badges are explained.
        self.legend_dialog = self.show_legend(exec_dialog=False)

    def _local_run(self: MainWindow, fetch, show, failed) -> None:
        """``background.run``, quietly doing nothing once the window is closing."""
        try:
            self.background.run(fetch, show, failed)
        except RuntimeError:  # the worker pool was shut down: the window is closing
            pass

    # -- the overview: counts, Send All, requests ---------------------------------------

    def _hub_heartbeat_tick(self: MainWindow) -> None:
        # In ZBrush the open project says the hub is open, and the beat is not repeated:
        # each one would wake ZBrush and stall it a moment.
        if not getattr(self.api, "wakes_dcc", False):
            self._hub_heartbeat()

    def _hub_heartbeat(self: MainWindow) -> None:
        # Off the UI thread: the note is a few file writes, each a wait on a NAS.
        if not self.api.is_open:
            return
        api, root = self.api, self.api.project_root
        self._hub_said_open_for = root

        def beat():
            api.call("local.hub_heartbeat")

        def failed(_exc):
            if self._hub_said_open_for == root:
                self._hub_said_open_for = ""  # presence is advisory: try again next time

        self._local_run(beat, lambda _result: None, failed)

    def load_local_overview(self: MainWindow) -> None:
        """Read the overview off the UI thread, then draw it."""
        if not self.api.is_open:
            return
        if not getattr(self, "_first_view_shown", True):
            self.after_first_view(self.load_local_overview)  # the versions are read first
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

    def reset_local_work(self: MainWindow) -> None:
        """Forget the closed project's local work: its counts, Send All and requests must
        not stay on the start page or act on the next project (whose overview may fail)."""
        self._local_token += 1  # an overview still on its way is the old project's
        self._local_epoch += 1  # and so is a transfers poll
        self.local_overview, self.local_jobs = {}, {}
        self._queue_was_running = False
        self._jobs_sent = set()
        self._hub_said_open_for = ""
        self._jobs_timer.stop()
        self.local_bar.hide()
        self.send_all_button.setText("Send All")
        self.send_all_button.setEnabled(True)
        self.send_all_button.hide()
        if self.unsent_chip.isChecked():
            self.unsent_chip.setChecked(False)
        self.unsent_chip.setVisible(False)
        self.legend_button.setVisible(False)
        self.local_files_button.setVisible(False)
        self._show_requests([])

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
        self.show_local_bar()
        if (self.local_overview.get("jobs") or {}).get("pending") and enabled:
            self.run_local_queue()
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
        # Every work of the tree: self.works holds only the selected node's.
        works = {n["id"]: n for n in self.nodes if n.get("kind") == "work"}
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
        if not versions or versions[0].get("kind") != "work_version":
            return versions, select
        newest = versions[0]
        if not unreachable(newest):
            return versions, select
        reachable = next((v for v in versions if not unreachable(v)), None)
        if reachable is None:
            return versions, select
        newer = [v for v in versions if v["number"] > reachable["number"]]
        reachable = {**reachable, "newer_elsewhere": [v["number_text"] for v in newer]}
        versions = [reachable if v["id"] == reachable["id"] else v for v in versions]
        if select:  # a version asked for, or the user's pick kept over a reload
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
        return versions, reachable["id"]

    def show_local_state(self: MainWindow, version: dict[str, Any] | None) -> None:
        """The selected version's location in the details, with what can be done; Open,
        Import and Reference say why they cannot run when the file is out of reach."""
        if version is None:
            return
        # The answer is kept for redraws of the same selection in the same list (files
        # checked, presence, ingestors): each locate refreshes under the project lock. A
        # new selection or a new list of versions asks again.
        key = (self._versions_token, version["id"])
        memo = getattr(self, "_located", None)
        state = version.get("storage") or {}
        last = None  # what was found before the versions were read again, until the new answer
        if memo is not None and memo[0] != key:
            if memo[0][1] == version["id"] and memo[2] == state:
                last = memo[1]
            memo = self._located = None
        if local_badge(state) is None and not version.get("newer_elsewhere"):
            return
        if memo is not None:
            # None: the first answer is on its way and draws the card again.
            self._local_card(version if memo[1] is None else {**version, "location": memo[1]})
            return
        api, version_id = self.api, version["id"]
        self._located = (key, last, state)

        def fetch():
            return api.call("local.locate", record_id=version_id)

        def show(found):
            if (getattr(self, "_located", None) or (None,))[0] == key:
                self._located = (key, found, state)
            selected = self.works_panel.selected_version()
            if selected is None or selected.get("id") != version_id:
                return
            self._local_card({**selected, "location": found})

        def failed(_exc):
            if (getattr(self, "_located", None) or (None,))[0] == key:
                self._located = None  # the next redraw asks again

        self._local_card(version if last is None else {**version, "location": last})
        self._local_run(fetch, show, failed)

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
        for key, label, tip in self._local_choices(where, found, state):
            button = QPushButton(label)
            button.setObjectName(f"local:{key}")
            set_role(button, "small")
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, k=key: self.local_action(k, version))
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        # A notice like the others, directly under the version's main buttons.
        details.notices.insertWidget(0, card)
        why = unreachable(version)
        if why:
            details.disable_unreachable(why)
        lay_out_now(details.content)

    def _local_choices(self: MainWindow, where, found, state) -> list[tuple[str, str, str]]:
        me = self.me_id()  # a login may hold '@' itself (akutlu@studio.local)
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
                if text.startswith(
                    ("Open in", "Load in", "Import", "Reference", "Publish S", "For testing")
                ):
                    action.setEnabled(False)
                    action.setToolTip(why)
        state = version.get("storage") or {}
        choices = self._local_choices(state.get("where"), {}, state)
        if self._local_enabled() and state.get("where", "origin") == "origin":
            choices.append(("pull", "Make Available Locally", "Copy it from the studio, verified"))
            choices.append(
                (
                    "pull_deps",
                    "Make Available Locally with Dependencies",
                    "Copy it and every version it depends on from the studio, verified",
                )
            )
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
        elif key == "pull_deps":
            self.make_available([version["id"]], with_dependencies=True)
        elif key == "host_lost":
            self.mark_host_lost(str((version.get("storage") or {}).get("host") or ""))

    # -- the transfer queue (TM5-137) ----------------------------------------------------

    def idle_minutes(self: MainWindow) -> float:
        return (time.monotonic() - self._last_input) / 60.0

    def run_local_queue(self: MainWindow) -> None:
        """Ask the sidecar to work the queue (auto-send latest, retries, what a closed DCC
        left; with Send when idle, everything of this person's once the hub is idle)."""
        if not self.api.is_open or not self._local_enabled():
            return
        wait = int((self.local_overview.get("effective") or {}).get("send_when_idle_minutes") or 0)
        idle = bool(wait) and self.idle_minutes() >= wait
        api = self.api.local  # a timer calls this: never through a DCC that must be woken

        def fetch():
            return api.call("local.run_queue", idle=idle)

        def show(found):
            if found.get("running") or found.get("queued"):
                self.load_local_jobs()

        self._local_run(fetch, show, lambda _exc: None)

    def load_local_jobs(self: MainWindow) -> None:
        """Poll the transfers while they run; the bar shows their progress."""
        if not self.api.is_open:
            self._jobs_timer.stop()
            return
        # Not _local_token: a newer overview must not drop this poll, only a reset may.
        epoch, api = self._local_epoch, self.api.local

        def fetch():
            return api.call("local.jobs")

        def show(found):
            if epoch == self._local_epoch:
                self.show_local_jobs(found)

        def failed(_exc):
            if epoch == self._local_epoch:
                self._jobs_timer.stop()

        self._local_run(fetch, show, failed)

    def show_local_jobs(self: MainWindow, found: dict[str, Any]) -> None:
        self.local_jobs = found or {}
        running = bool(self.local_jobs.get("running"))
        if running and not self._jobs_timer.isActive():
            self._jobs_timer.start()
        if not running:
            self._jobs_timer.stop()
        results = self.local_jobs.get("results") or []
        # A DCC that must be woken is, once, when something was sent (it cannot say so
        # itself, as others do), and not each time a send is tried while the share is down.
        wakes = self.api.wakes_dcc
        sent = {r["job"] for r in results if r.get("ok")} if wakes else set()
        news = sent - self._jobs_sent
        if not running and (self._queue_was_running or news):
            self._jobs_sent = sent
            failed = [r for r in results[-20:] if not r.get("ok") and r.get("state") == "failed"]
            if failed:
                self.set_status(failed[-1]["message"], error=True)
            else:
                self.set_status("Sending finished.")
            if news or not wakes:
                self.reload_after_transfer()
        self._queue_was_running = running
        if summary := self.local_jobs.get("summary"):
            self.local_overview = {**self.local_overview, "summary": summary}
        self.show_local_bar()

    def show_local_bar(self: MainWindow) -> None:
        """The status bar's local work: unsent count, size and age, or the progress."""
        summary = (self.local_overview or {}).get("summary") or {}
        jobs = self.local_jobs or {}
        progress = jobs.get("progress") or {}
        pending = [j for j in jobs.get("jobs") or [] if j.get("state") in ("queued", "running")]
        count = int(summary.get("count") or 0)
        if jobs.get("running") and pending:
            done = int(progress.get("done") or 0)
            total = int(progress.get("total") or 0)
            percent = f" {min(100, int(100 * done / total))}%" if total else ""
            self.local_bar_text.setText(f"Sending to the studio:{percent} ({len(pending)} to go)")
            set_role(self.local_bar_text, "")
            self.local_bar_text.setToolTip(
                f"{human_size(done)} of {human_size(total)}" if total else ""
            )
            self.send_all_button.setEnabled(False)
            self.local_bar.show()
            return
        self.send_all_button.setEnabled(True)
        if not count:
            self.local_bar.hide()
            return
        days = float(summary.get("oldest_days") or 0)
        age = "today" if days < 1 else f"{int(days)} day{'s' if int(days) != 1 else ''}"
        text = (
            f"This machine only: {count} version{'s' if count != 1 else ''}, "
            f"{human_size(int(summary.get('size') or 0))}, oldest {age}"
        )
        level = summary.get("level")
        limit = int(summary.get("max_unsent_days") or 0)
        tip = "Versions you saved on this machine and never sent. A dead disk loses them."
        if level == "over":
            tip = f"Older than {limit} days: send them now. " + tip
        elif level == "approaching":
            tip = f"Close to {limit} days unsent. " + tip
        self.local_bar_text.setText(text)
        self.local_bar_text.setToolTip(tip)
        set_role(
            self.local_bar_text,
            {"over": "danger", "approaching": "warning"}.get(str(level), "muted"),
        )
        self.local_bar.show()

    def send_versions(self: MainWindow, record_ids: list[str] | None) -> None:
        """Send to Studio, off the UI thread. ``None``: Send All, through the transfer
        queue, with its progress in the status bar."""
        api = self._files_api()
        if record_ids is None:
            mine = list(self.local_overview.get("mine_here") or [])
            if not mine:
                self.set_status("Nothing to send.")
                return
            self.set_status(f"Sending {len(mine)} version{'s' if len(mine) != 1 else ''}...")
            self._queue_was_running = True

            def queue():
                return api.call("local.queue", record_ids=mine)

            self._local_run(
                queue,
                lambda _found: self.load_local_jobs(),
                lambda exc: self.fail(exc, "Could not send"),
            )
            return
        self.set_status("Sending to the studio...")
        self.send_all_button.setEnabled(False)

        def fetch():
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
            self.reload_after_transfer()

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


class _InputWatch(QObject):
    """Notes the last time anyone used the hub (Send when idle)."""

    INPUT = (
        QEvent.Type.KeyPress,
        QEvent.Type.MouseButtonPress,
        QEvent.Type.MouseMove,
        QEvent.Type.Wheel,
    )

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def eventFilter(self, _obj, event):  # noqa: N802 - Qt override
        if event.type() in self.INPUT:
            self.window._last_input = time.monotonic()
        return False


def _clear(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().deleteLater()
        elif item.layout() is not None:
            _clear(item.layout())
