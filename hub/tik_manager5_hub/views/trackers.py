"""Production trackers in the hub: link the project to Kitsu, ftrack or Flow, and sync it.

Settings > Project > Production Tracker picks the tracker, its server and the tracker project,
and what a publish posts there. Signing in happens on that page (Connect, or Sign in with
browser for a Flow site behind SSO) and stays on this computer: the session it opens, never
the password, in the OS secret store (TM5-146); Sign out forgets it. The project only
records which server and tracker project it is linked to. Like every other setting, the
link is written on Apply or OK (``tracker.link`` / ``tracker.unlink``), and Cancel throws
the change away.

Sync with <tracker> shows a dry run first: what would be created, linked or updated, and what
was noticed and left alone. Apply writes it; nothing is ever deleted
(docs/decisions/0005-production-trackers.md, 0008-ftrack-and-flow.md).

Every call that reaches the tracker's server runs off the UI thread.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEventLoop, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.settings_dialog import _Page

__all__ = ["TRACKER_TEXT", "SyncDialog", "TrackerPage", "pulled_text", "tracker_tooltip"]

#: What each tracker calls its login, and what a publish posts there.
TRACKER_TEXT: dict[str, dict[str, Any]] = {
    "kitsu": {
        "help": "Link this project to a Kitsu production. Sync then brings its asset types, "
        "assets, episodes, sequences, shots and tasks in as subprojects, tasks and "
        "categories, and each publish posts a comment to its Kitsu task.",
        "server": "https://kitsu.example.com",
        "fields": ("Email", "Password"),
        "token": False,
        "where": "Use the login you use on the Kitsu website.",
        "env": "TIK_KITSU_LOGIN / TIK_KITSU_PASSWORD",
        "post": "Post a comment to the category's Kitsu task",
    },
    "ftrack": {
        "help": "Link this project to an ftrack project. Sync then brings its asset builds, "
        "episodes, sequences, shots and tasks in as subprojects, tasks and categories, and "
        "each publish posts a version and a note to its ftrack task.",
        "server": "https://studio.ftrackapp.com",
        "fields": ("API user", "API key"),
        "token": True,
        "where": "Your API key is under My Account > Security settings in ftrack.",
        "env": "TIK_FTRACK_API_USER / TIK_FTRACK_API_KEY",
        "post": "Post a version and a note to the category's ftrack task",
    },
    "flow": {
        "help": "Link this project to a Flow Production Tracking (ShotGrid) project. Sync "
        "then brings its assets, episodes, sequences, shots and tasks in as subprojects, "
        "tasks and categories, and each publish posts a version to its Flow task.",
        "server": "https://studio.shotgrid.autodesk.com",
        "fields": ("Login", "Password"),
        "script_fields": ("Script name", "Script key"),
        "token": False,
        "where": "A studio usually gives the pipeline a script (Admin > Scripts in Flow); "
        "a person can log in with their own login and password instead.",
        "env": "TIK_FLOW_SCRIPT_NAME / TIK_FLOW_SCRIPT_KEY",
        "post": "Post a version to the category's Flow task",
    },
}

_ENTITY_WORDS = {
    "asset_type": ("asset type", "asset types"),
    "asset": ("asset", "assets"),
    "episode": ("episode", "episodes"),
    "sequence": ("sequence", "sequences"),
    "shot": ("shot", "shots"),
    "task": ("task", "tasks"),
}

_OP_WORDS = {"create": "+  new", "link": "⇄  link", "update": "✎  update"}

_FINDING_WORDS = {
    "missing": "gone",
    "canceled": "cancelled",
    "deleted_here": "deleted here",
    "moved": "moved",
    "taken": "name taken",
    "linked_elsewhere": "linked elsewhere",
    "duplicate": "duplicate",
    "failed": "failed",
}


def pulled_text(label: str, pulled: dict[str, int]) -> str:
    """ "Read from Kitsu: 3 asset types, 5 assets, 2 sequences" ("" when nothing was read)."""
    parts = []
    for entity, count in pulled.items():
        one, many = _ENTITY_WORDS.get(entity, (entity.replace("_", " "),) * 2)
        parts.append(f"{count} {one if count == 1 else many}")
    return f"Read from {label}: {', '.join(parts)}" if parts else ""


def tracker_tooltip(node: dict[str, Any]) -> str:
    """ "Linked to Kitsu asset “Hero”" for each tracker a tree node is linked to."""
    lines = []
    for link in node.get("trackers") or []:
        entity = str(link.get("entity", "")).replace("_", " ")
        name = link.get("name") or link.get("id", "")
        lines.append(f"Linked to {link.get('label', '')} {entity} “{name}”".strip())
    return "\n".join(lines)


#: ``_show_login`` without the caller's ``tracker.credentials``: it reads them itself.
_UNSET: Any = object()


def _run(background, fn: Callable[[], Any], done, failed) -> None:
    """``background.run`` when there is one; inline otherwise (a DCC-less script)."""
    if background is not None:
        background.run(fn, done, failed)
        return
    try:
        result = fn()
    except BaseException as exc:
        failed(exc)
        return
    done(result)


def _message(exc: BaseException) -> str:
    return exc.message if isinstance(exc, HubError) else str(exc)


def _section(text: str) -> QLabel:
    label = QLabel(text.upper())
    set_role(label, "section")
    return label


def _muted(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    set_role(label, "muted")
    return label


# Settings > Project > Production Tracker ---------------------------------------------------
class TrackerPage(_Page):
    """Which tracker, server and tracker project the project is linked to.

    ``dialog`` is the Settings window: its Apply calls ``apply()`` when ``has_changes``.
    A rebuilt page gets the ``tracker`` the old one showed and what its Connect ``found``
    and who it ``connected`` as.
    """

    def __init__(
        self,
        dialog,
        where: str = "",
        tracker: str = "",
        found: dict[str, list[dict[str, Any]]] | None = None,
        connected: dict[str, dict[str, Any]] | None = None,
    ):
        super().__init__(
            "Production Tracker",
            "Link this project to Kitsu, ftrack or Flow Production Tracking. The link is "
            "saved for everyone in the project; your login stays on this computer.",
            where,
        )
        self.dialog = dialog
        self.api: HubApi = dialog.api
        self.background = getattr(dialog, "background", None)
        self.trackers: list[dict[str, Any]] = []
        self.links: dict[str, dict[str, Any]] = {}
        #: Tracker projects Connect found, per tracker.
        self.found: dict[str, list[dict[str, Any]]] = found if found is not None else {}
        self.connected: dict[str, dict[str, Any]] = connected if connected is not None else {}
        self.unlinking: set[str] = set()
        self.busy = False
        self._filling = False

        self.choice = QButtonGroup(self)
        self.choice_row = QHBoxLayout()
        self.choice_row.setSpacing(18)
        self.buttons: dict[str, QRadioButton] = {}
        holder = QWidget()
        holder.setLayout(self.choice_row)
        self.add(_section("Production tracker"))
        self.add(holder)
        self.help = _muted()
        self.add(self.help)

        self.server_title = _section("Server")
        self.add(self.server_title)
        self.server = QLineEdit()
        self.server.textEdited.connect(self._server_edited)
        self.add(self.server)

        self.add(_section("Login"))
        self.login_text = QLabel("")
        self.login_text.setWordWrap(True)
        self.add(self.login_text)
        self.flow_mode = QComboBox()
        self.flow_mode.addItem("Log in as a script", "script")
        self.flow_mode.addItem("Log in as a person", "person")
        self.flow_mode.currentIndexChanged.connect(lambda _i: self._update_fields())
        self.add(self.flow_mode)
        fields = QHBoxLayout()
        fields.setSpacing(8)
        self.login_field = QLineEdit()
        self.secret_field = QLineEdit()
        self.secret_field.setEchoMode(QLineEdit.EchoMode.Password)
        self.secret_field.returnPressed.connect(self.connect_tracker)
        fields.addWidget(self.login_field)
        fields.addWidget(self.secret_field)
        self.fields_box = QWidget()
        self.fields_box.setLayout(fields)
        fields.setContentsMargins(0, 0, 0, 0)
        self.add(self.fields_box)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        self.connect_button = QPushButton("Connect")
        self.connect_button.clicked.connect(self.connect_tracker)
        self.other_login = QPushButton("Use another login")
        set_role(self.other_login, "ghost")
        self.other_login.clicked.connect(self.show_login_fields)
        self.web_button = QPushButton("Sign in with browser")
        self.web_button.setToolTip(
            "For a Flow site that signs people in through the browser (SSO, Autodesk "
            "Identity): approve Tik Manager in the page that opens."
        )
        self.web_button.clicked.connect(self.web_sign_in)
        self.sign_out_button = QPushButton("Sign out")
        set_role(self.sign_out_button, "ghost")
        self.sign_out_button.setToolTip("Forget this computer's session for this server")
        self.sign_out_button.clicked.connect(self.sign_out)
        actions.addWidget(self.connect_button)
        actions.addWidget(self.web_button)
        actions.addWidget(self.other_login)
        actions.addStretch(1)
        actions.addWidget(self.sign_out_button)
        #: The browser sign-in being waited for: {url, request_id, until}.
        self.web_request: dict[str, Any] | None = None
        self.web_timer = QTimer(self)
        self.web_timer.setInterval(2000)
        self.web_timer.timeout.connect(self.poll_web)
        row = QWidget()
        row.setLayout(actions)
        self.add(row)
        self.login_hint = _muted()
        self.add(self.login_hint)

        self.project_title = _section("Tracker project")
        self.add(self.project_title)
        self.project = QComboBox()
        self.project.currentIndexChanged.connect(lambda _i: self._changed())
        self.add(self.project)

        self.add(_section("On publish"))
        self.push = QCheckBox("")
        self.push.setChecked(True)
        self.push.toggled.connect(self._push_toggled)
        self.add(self.push)
        self.publish_status = QLineEdit()
        self.publish_status.setPlaceholderText(
            "Status to set, e.g. Waiting For Approval (empty keeps the task's status)"
        )
        self.publish_status.textEdited.connect(lambda _t: self._changed())
        self.add(self.publish_status)

        self.state = QFrame()
        set_role(self.state, "banner")
        state = QVBoxLayout(self.state)
        state.setContentsMargins(12, 8, 12, 8)
        self.state_text = QLabel("")
        self.state_text.setWordWrap(True)
        state.addWidget(self.state_text)
        self.add(self.state)
        links = QHBoxLayout()
        links.setContentsMargins(0, 0, 0, 0)
        self.sync_button = QPushButton("Sync...")
        self.sync_button.clicked.connect(self.open_sync)
        self.post_button = QPushButton("Post waiting publishes")
        self.post_button.clicked.connect(self.post_pending)
        self.unlink_button = QPushButton("Unlink")
        self.unlink_button.clicked.connect(self.toggle_unlink)
        links.addWidget(self.sync_button)
        links.addWidget(self.post_button)
        links.addStretch(1)
        links.addWidget(self.unlink_button)
        row = QWidget()
        row.setLayout(links)
        self.add(row)
        self.finish()
        self.load(tracker)

    # -- data ----------------------------------------------------------------------------

    def load(self, tracker: str = "") -> None:
        """Read the project's links (no network) and show ``tracker``, the linked one or
        Kitsu."""
        try:
            status = self.api.raw("tracker.status", handle=self.api.handle)
        except HubError as exc:
            self.dialog.show_problem(f"Could not read the tracker links: {exc.message}")
            status = {"trackers": [], "links": []}
        self.trackers = status["trackers"]
        self.links = {link["tracker"]: link for link in status["links"]}
        for button in self.buttons.values():
            self.choice.removeButton(button)
            button.deleteLater()
        while self.choice_row.count():
            self.choice_row.takeAt(0)
        self.buttons = {}
        for info in self.trackers:
            label = "Flow Production Tracking" if info["name"] == "flow" else info["label"]
            button = QRadioButton(label)
            button.toggled.connect(lambda on, n=info["name"]: on and self.show_tracker(n))
            self.choice.addButton(button)
            self.choice_row.addWidget(button)
            self.buttons[info["name"]] = button
        self.choice_row.addStretch(1)
        names = [t["name"] for t in self.trackers]
        pick = tracker if tracker in names else next(iter(self.links), names[0] if names else "")
        if pick:
            # A new button, so this toggles it and its handler shows the tracker once.
            self.buttons[pick].setChecked(True)

    @property
    def tracker(self) -> str:
        return next((n for n, b in self.buttons.items() if b.isChecked()), "")

    def label(self, name: str = "") -> str:
        name = name or self.tracker
        return next((t["label"] for t in self.trackers if t["name"] == name), name)

    def show_tracker(self, name: str) -> None:
        """Fill the page from ``name``'s link, or empty for a tracker not linked yet."""
        self._filling = True
        text = TRACKER_TEXT.get(name, TRACKER_TEXT["kitsu"])
        label = self.label(name)
        link = self.links.get(name)
        self.help.setText(text["help"])
        self.server_title.setText(f"{label} server".upper())
        self.project_title.setText(f"{label} project".upper())
        self.server.setPlaceholderText(text["server"])
        self.server.setText(link["url"] if link else "")
        self.push.setText(text["post"])
        self.push.setChecked(link["push_on_publish"] if link else True)
        self.publish_status.setText(link["publish_status"] if link else "")
        self.login_hint.setText(self._hint_text())
        self._fill_projects()
        self._filling = False
        self._show_login()
        self._update_fields()
        self._update_state()

    def _hint_text(self, creds: dict[str, Any] | None = None) -> str:
        text = TRACKER_TEXT.get(self.tracker, TRACKER_TEXT["kitsu"])
        kept = str((creds or {}).get("secret_store") or "")
        return (
            "Signing in keeps a session on this computer, never your password, and nothing "
            f"in the project. {kept + ' ' if kept else ''}A launcher can set {text['env']} "
            f"instead. {text['where']}"
        )

    def _fill_projects(self) -> None:
        name = self.tracker
        link = self.links.get(name)
        self.project.blockSignals(True)
        self.project.clear()
        found = self.found.get(name)
        if found:
            self.project.addItem("Pick a project...", None)
            for project in found:
                status = f"  ({project['status']})" if project.get("status") else ""
                self.project.addItem(f"{project['name']}{status}", project["id"])
            if link is not None:
                index = self.project.findData(link["project_id"])
                self.project.setCurrentIndex(max(index, 0))
        elif link is not None:
            self.project.addItem(link["project_name"] or link["project_id"], link["project_id"])
        else:
            self.project.addItem("Connect to see the projects", None)
        self.project.setEnabled(bool(found))
        self.project.blockSignals(False)

    def _credentials(self) -> dict[str, Any] | None:
        url = self.server.text().strip()
        if not url:
            return None
        try:
            return self.api.raw("tracker.credentials", tracker=self.tracker, url=url)
        except HubError:
            return None

    def _show_login(self, error: str = "", creds: Any = _UNSET) -> None:
        """Say who this computer logs in as, or that it needs a login (no network).
        ``creds``: ``tracker.credentials`` for the server shown, when the caller has it."""
        name = self.tracker
        label = self.label(name)
        user = self.connected.get(name)
        if creds is _UNSET:
            creds = self._credentials()
        self.login_hint.setText(self._hint_text(creds))
        kept = bool(creds and creds.get("found") and creds.get("store"))
        self.sign_out_button.setVisible(kept and not self.busy)
        self.web_button.setVisible(name == "flow")
        if error:
            self.login_text.setText(error)
            set_role(self.login_text, "danger")
            self.fields_box.show()
            return
        set_role(self.login_text, "")
        if user is not None:
            count = len(self.found.get(name, []))
            where = user["credentials"].get("source", "")
            saved = f" Login from {where}." if where else ""
            self.login_text.setText(
                f"Connected as {user['user']['name']}"
                + (f" ({user['user']['login']})" if user["user"].get("login") else "")
                + f". {count} project{'s' if count != 1 else ''} on this server.{saved}"
            )
            self.fields_box.hide()
            self.other_login.show()
            return
        if creds and creds.get("found"):
            who = creds.get("login") or "a token"
            self.login_text.setText(
                f"This computer has a {label} login for {who} ({creds.get('source', '')}). "
                f"Connect to see the projects."
            )
            self.fields_box.hide()
            self.other_login.show()
        else:
            first, second = self._field_names()
            self.login_text.setText(
                f"Not connected. Enter the {label} server address and your "
                f"{first.lower()} and {second.lower()}, then Connect."
            )
            self.fields_box.show()
            self.other_login.hide()

    def _field_names(self) -> tuple[str, str]:
        text = TRACKER_TEXT.get(self.tracker, TRACKER_TEXT["kitsu"])
        if self.tracker == "flow" and self.flow_mode.currentData() == "script":
            return text["script_fields"]
        return text["fields"]

    def _update_fields(self) -> None:
        first, second = self._field_names()
        self.login_field.setPlaceholderText(first)
        self.secret_field.setPlaceholderText(second)
        self.flow_mode.setVisible(self.tracker == "flow" and self.fields_box.isVisibleTo(self))

    def show_login_fields(self) -> None:
        self.fields_box.show()
        self.other_login.hide()
        self._update_fields()
        self.login_field.setFocus()

    def _server_edited(self, _text: str) -> None:
        self.found.pop(self.tracker, None)
        self.connected.pop(self.tracker, None)
        self._fill_projects()
        self._show_login()
        self._update_fields()
        self._changed()

    # -- connect -------------------------------------------------------------------------

    def _login_params(self) -> dict[str, Any] | None:
        """``tracker.login`` params for what was typed (None: use the saved login)."""
        login = self.login_field.text().strip()
        secret = self.secret_field.text()
        if not self.fields_box.isVisibleTo(self) or not (login or secret):
            return None
        token = TRACKER_TEXT.get(self.tracker, {}).get("token", False)
        if self.tracker == "flow" and self.flow_mode.currentData() == "script":
            token = True
        return {
            "login": login,
            "password": "" if token else secret,
            "token": secret if token else "",
        }

    def connect_tracker(self) -> None:
        """Log in (with what was typed, or this computer's login) and list the projects,
        off the UI thread."""
        name, url = self.tracker, self.server.text().strip()
        if not url:
            self._show_login(f"Enter the {self.label(name)} server address first.")
            return
        typed = self._login_params()
        api = self.api

        def work():
            if typed is not None:
                api.raw("tracker.login", tracker=name, url=url, remember=True, **typed)
            return api.raw("tracker.projects", tracker=name, url=url)

        def done(result):
            self._set_busy(False)
            self.secret_field.clear()
            if self.server.text().strip() != url:
                # The address changed while connecting: these projects are another
                # server's, and must not be listed (or linked) under the new one.
                if self.tracker == name:
                    self._show_login()
                    self._update_fields()
                return
            creds = api.raw("tracker.credentials", tracker=name, url=url)
            self.found[name] = result["projects"]
            self.connected[name] = {"user": result["user"], "credentials": creds}
            if self.tracker == name:
                self._fill_projects()
                self._show_login(creds=creds)
                self._update_fields()
                self._changed()

        def failed(exc):
            self._set_busy(False)
            self.connected.pop(name, None)
            if self.tracker == name:
                self._show_login(_message(exc))
                self._update_fields()

        self._set_busy(True)
        self.login_text.setText(f"Connecting to {url}...")
        set_role(self.login_text, "muted")
        _run(self.background, work, done, failed)

    def sign_out(self) -> None:
        """Forget this computer's session for the server (and the secret store's copy)."""
        name, url = self.tracker, self.server.text().strip()
        if not url:
            return
        try:
            self.api.raw("tracker.logout", tracker=name, url=url)
        except HubError as exc:
            self._show_login(_message(exc))
            return
        self.found.pop(name, None)
        self.connected.pop(name, None)
        self._fill_projects()
        self._show_login()
        self._update_fields()
        set_role(self.login_text, "muted")
        self.login_text.setText(
            f"Signed out of {self.label(name)} on this computer. " + self.login_text.text()
        )

    def web_sign_in(self) -> None:
        """Flow's browser sign-in: open the approval page, then poll until the person
        approved it (or five minutes passed), then Connect with the session it gave."""
        name, url = self.tracker, self.server.text().strip()
        if not url:
            self._show_login(f"Enter the {self.label(name)} server address first.")
            return
        api = self.api

        def done(started):
            self._set_busy(False)
            self.web_request = {**started, "tracker": name, "until": time.monotonic() + 300}
            self.web_button.setEnabled(False)
            self.web_button.setText("Waiting for the browser...")
            self.fields_box.hide()
            self.flow_mode.hide()
            set_role(self.login_text, "muted")
            self.login_text.setText(
                "Approve Tik Manager in the browser page that opened, then come back here. "
                f"(It did not open? Go to {started['browser_url']})"
            )
            QDesktopServices.openUrl(QUrl(started["browser_url"]))
            self.web_timer.start()

        def failed(exc):
            self._set_busy(False)
            self._show_login(_message(exc))

        self._set_busy(True)
        self.login_text.setText(f"Starting a browser sign-in at {url}...")
        set_role(self.login_text, "muted")
        _run(
            self.background,
            lambda: api.raw("tracker.web_login", tracker=name, url=url),
            done,
            failed,
        )

    def poll_web(self) -> None:
        """One look at the browser sign-in (the timer calls it every two seconds)."""
        request = self.web_request
        if request is None or getattr(self, "_polling", False):
            return
        if time.monotonic() > request["until"]:
            self._end_web("Nobody approved the browser sign-in in time. Try again.")
            return
        api = self.api
        self._polling = True

        def done(result):
            self._polling = False
            if result.get("state") != "signed_in":
                return
            self._end_web("")
            self.fields_box.hide()
            self.connect_tracker()

        def failed(exc):
            self._polling = False
            self._end_web(_message(exc))

        _run(
            self.background,
            lambda: api.raw(
                "tracker.web_login_poll",
                tracker=request["tracker"],
                url=request["url"],
                request_id=request["request_id"],
            ),
            done,
            failed,
        )

    def _end_web(self, error: str) -> None:
        self.web_timer.stop()
        self.web_request = None
        self.web_button.setEnabled(True)
        self.web_button.setText("Sign in with browser")
        if error:
            self._show_login(error)

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.connect_button.setEnabled(not busy)
        self.web_button.setEnabled(not busy and self.web_request is None)
        self.sign_out_button.setEnabled(not busy)
        self.server.setEnabled(not busy)
        for button in self.buttons.values():
            button.setEnabled(not busy)

    def wait(self, timeout: float = 15.0) -> bool:
        """Process events until Connect has answered (tests and scripted use)."""
        return _wait(lambda: not self.busy, timeout)

    def select_project(self, name: str) -> None:
        for i in range(self.project.count()):
            if self.project.itemText(i).split("  (")[0] == name:
                self.project.setCurrentIndex(i)
                return
        raise KeyError(name)

    # -- changes -------------------------------------------------------------------------

    def _push_toggled(self, on: bool) -> None:
        self.publish_status.setEnabled(on)
        self._changed()

    def toggle_unlink(self) -> None:
        name = self.tracker
        if name in self.unlinking:
            self.unlinking.discard(name)
        elif name in self.links:
            self.unlinking.add(name)
        self._changed()

    def wanted(self) -> dict[str, Any] | None:
        """The link the page shows for the current tracker, when it differs from the
        stored one (None: nothing to write)."""
        name = self.tracker
        if name in self.unlinking:
            return None
        project_id = self.project.currentData()
        url = self.server.text().strip()
        if not project_id or not url:
            return None
        want = {
            "tracker": name,
            "url": url,
            "project_id": project_id,
            "push_on_publish": self.push.isChecked(),
            "publish_status": self.publish_status.text().strip(),
        }
        link = self.links.get(name)

        def same(a: dict[str, Any]) -> tuple:
            return (
                str(a["url"]).rstrip("/"),
                str(a["project_id"]),
                bool(a["push_on_publish"]),
                a["publish_status"].casefold(),
            )

        return None if link is not None and same(link) == same(want) else want

    @property
    def has_changes(self) -> bool:
        return bool(self.unlinking) or self.wanted() is not None

    def draft(self) -> dict[str, Any]:
        """What the page shows for the current tracker, unsaved picks included, for
        ``restore`` on a rebuilt page."""
        return {
            "server": self.server.text(),
            "project_id": self.project.currentData(),
            "push": self.push.isChecked(),
            "publish_status": self.publish_status.text(),
            "unlinking": set(self.unlinking),
        }

    def restore(self, draft: dict[str, Any]) -> None:
        """Show ``draft`` (from ``draft()`` of the page this one replaces) again."""
        self._filling = True
        self.server.setText(draft["server"])
        self.push.setChecked(draft["push"])
        self.publish_status.setText(draft["publish_status"])
        index = self.project.findData(draft["project_id"])
        if draft["project_id"] and index >= 0:
            self.project.setCurrentIndex(index)
        self._filling = False
        self.unlinking = set(draft["unlinking"])
        self._update_state()

    def _changed(self) -> None:
        if self._filling:
            return
        self._update_state()
        self.dialog._update_buttons()

    def _update_state(self) -> None:
        name = self.tracker
        label = self.label(name)
        link = self.links.get(name)
        want = self.wanted()
        if name in self.unlinking:
            text = (
                f"Will unlink from {label} on Apply. Linked subprojects, tasks and categories "
                f"keep their links, so linking again finds them."
            )
        elif want is not None:
            project = self.project.currentText().split("  (")[0]
            text = f"Will link to {label} project “{project}” on Apply."
            if link is not None:
                text = (
                    f"Will save the {label} link to “{project}” on Apply."
                    if link["project_id"] == want["project_id"]
                    else f"Will move the link from “{link['project_name']}” to "
                    f"“{project}” on Apply."
                )
        elif link is not None:
            linked = link.get("linked", {})
            counts = ", ".join(
                f"{linked.get(kind, 0)} {kind if linked.get(kind, 0) == 1 else plural}"
                for kind, plural in (
                    ("subproject", "subprojects"),
                    ("task", "tasks"),
                    ("category", "categories"),
                )
            )
            text = f"Linked to {label} project “{link['project_name']}”: {counts}."
            waiting = link.get("pending_pushes", 0)
            if waiting:
                text += (
                    f" {waiting} publish{'es' if waiting != 1 else ''} "
                    f"{'wait' if waiting != 1 else 'waits'} to be posted."
                )
        else:
            text = f"Not linked. Connect, pick a {label} project and Apply."
        self.state_text.setText(text)
        stored = link is not None and want is None and name not in self.unlinking
        self.sync_button.setText(f"Sync with {label}...")
        self.sync_button.setVisible(stored)
        self.post_button.setVisible(stored and bool(link.get("pending_pushes")))
        self.unlink_button.setVisible(link is not None)
        self.unlink_button.setText("Keep the link" if name in self.unlinking else "Unlink")
        self.publish_status.setEnabled(self.push.isChecked())

    def apply(self) -> str:
        """Write the link changes; "" when all were written, else what went wrong."""
        try:
            for name in sorted(self.unlinking):
                self.api.raw("tracker.unlink", handle=self.api.handle, tracker=name)
            self.unlinking.clear()
            want = self.wanted()
            if want is not None:
                self.api.raw("tracker.link", handle=self.api.handle, **want)
        except HubError as exc:
            self.load(self.tracker)
            return exc.message
        self.load(self.tracker)
        return ""

    # -- linked project actions ----------------------------------------------------------

    def open_sync(self) -> None:
        dialog = SyncDialog(self.api, self.tracker, self.label(), self.background, parent=self)
        dialog.start()
        dialog.exec()
        if dialog.synced:
            self.load(self.tracker)
            self.dialog.synced = True

    def post_pending(self) -> None:
        name, api = self.tracker, self.api

        def done(result):
            self._set_busy(False)
            outcomes = result["outcomes"]
            posted = sum(1 for o in outcomes if o.get("state") == "posted")
            self.load(name)
            self.state_text.setText(
                self.state_text.text()
                + f" Posted {posted} of {len(outcomes)} waiting publish"
                + ("es." if len(outcomes) != 1 else ".")
            )

        def failed(exc):
            self._set_busy(False)
            self.dialog.show_problem(_message(exc))

        self._set_busy(True)
        _run(
            self.background,
            lambda: api.raw("tracker.push", handle=api.handle, tracker=name),
            done,
            failed,
        )


def _wait(ready: Callable[[], bool], timeout: float) -> bool:
    app = QApplication.instance()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if ready():
            return True
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
        time.sleep(0.002)
    return ready()


# Sync with <tracker> -----------------------------------------------------------------------
class SyncDialog(QDialog):
    """A dry run of ``tracker.sync``, then Apply. ``synced`` is True once changes were
    written; ``result`` is the last answer."""

    def __init__(self, api: HubApi, tracker: str, label: str, background=None, parent=None):
        super().__init__(parent)
        self.api = api
        self.tracker = tracker
        self.label = label
        self.background = background
        self.result_data: dict[str, Any] | None = None
        self.synced = False
        self.busy = False
        #: Apply's write is running: the dialog stays open until it answers.
        self.writing = False
        self.setWindowTitle(f"Sync with {label}")
        self.setModal(True)
        self.resize(760, 640)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(10)
        title = QLabel(f"Sync with {label}")
        set_role(title, "title")
        layout.addWidget(title)
        self.summary = QLabel(f"Reading the {label} project...")
        self.summary.setWordWrap(True)
        font = self.summary.font()
        font.setBold(True)
        self.summary.setFont(font)
        layout.addWidget(self.summary)
        self.pulled = _muted()
        layout.addWidget(self.pulled)
        self.changes = QTreeWidget()
        self.changes.setColumnCount(3)
        self.changes.setHeaderLabels(["", "What", "Why"])
        self.changes.setRootIsDecorated(False)
        self.changes.setUniformRowHeights(True)
        self.changes.setAlternatingRowColors(True)
        header = self.changes.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        self.changes.setColumnWidth(1, 300)
        layout.addWidget(self.changes, 1)
        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        layout.addWidget(self.problem)
        footer = QHBoxLayout()
        footer.addStretch(1)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)
        self.apply_button = QPushButton("Apply")
        set_role(self.apply_button, "primary")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply)
        footer.addWidget(self.cancel_button)
        footer.addWidget(self.apply_button)
        layout.addLayout(footer)

    # -- running -------------------------------------------------------------------------

    def _call(self, dry_run: bool, done) -> None:
        api, tracker = self.api, self.tracker

        def finished(result):
            self.busy = False
            self._writing(False)
            done(result)

        def failed(exc):
            self.busy = False
            self._writing(False)
            self.show_problem(_message(exc))
            self.summary.setText(f"Could not sync with {self.label}.")
            self.apply_button.setEnabled(False)

        self.busy = True
        self.apply_button.setEnabled(False)
        _run(
            self.background,
            lambda: api.raw("tracker.sync", handle=api.handle, tracker=tracker, dry_run=dry_run),
            finished,
            failed,
        )

    def start(self) -> None:
        """Run the dry run; the preview fills in when it answers."""
        self.show_problem("")
        self._call(True, self.show_plan)

    def apply(self) -> None:
        self.show_problem("")
        self.summary.setText(f"Writing the changes from {self.label}...")
        self._writing(True)
        self._call(False, self._applied)

    def _writing(self, on: bool) -> None:
        self.writing = on
        self.cancel_button.setEnabled(not on)

    def reject(self) -> None:
        # Cancel, Esc and the close box wait for Apply's write: it cannot be taken back,
        # and closing early would hide that the project changed.
        if self.writing:
            return
        super().reject()

    def wait(self, timeout: float = 20.0) -> bool:
        return _wait(lambda: not self.busy, timeout)

    def show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    # -- showing -------------------------------------------------------------------------

    def show_plan(self, plan: dict[str, Any]) -> None:
        self.result_data = plan
        counts = plan.get("counts", {})
        total = sum(counts.values())
        project = plan.get("link", {}).get("project_name", "")
        source = f"From {self.label} project “{project}”"
        if total:
            self.summary.setText(
                f"{source}: {counts.get('create', 0)} new, {counts.get('link', 0)} to link, "
                f"{counts.get('update', 0)} to update. Nothing is written until you Apply."
            )
        else:
            self.summary.setText(
                f"{source}: this project is in step with it. Nothing to create, link or update."
            )
        self.pulled.setText(pulled_text(self.label, plan.get("pulled", {})))
        self._fill(plan)
        self.apply_button.setText(f"Apply {total} change{'s' if total != 1 else ''}")
        self.apply_button.setVisible(bool(total))
        self.apply_button.setEnabled(bool(total))
        self.cancel_button.setText("Cancel" if total else "Close")

    def _fill(self, plan: dict[str, Any]) -> None:
        self.changes.clear()
        changes = plan.get("changes", [])
        findings = plan.get("findings", [])
        items = []
        if changes:
            items.append(self._group(f"Changes ({len(changes)})"))
        for change in changes:
            item = QTreeWidgetItem(
                [_OP_WORDS.get(change["op"], change["op"]), change["path"], change["detail"]]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, change)
            item.setToolTip(1, change["path"])
            item.setToolTip(2, change["detail"])
            items.append(item)
        if findings:
            items.append(self._group(f"Left alone ({len(findings)}): nothing is deleted"))
        for finding in findings:
            item = QTreeWidgetItem(
                [
                    "⚠  " + _FINDING_WORDS.get(finding["code"], finding["code"]),
                    finding["path"],
                    finding["message"],
                ]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, finding)
            item.setToolTip(2, finding["message"])
            items.append(item)
        self.changes.addTopLevelItems(items)

    def _group(self, text: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem(["", text.upper(), ""])
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        font = item.font(1)
        font.setBold(True)
        item.setFont(1, font)
        return item

    def _applied(self, result: dict[str, Any]) -> None:
        self.result_data = result
        self.synced = result.get("applied", 0) > 0
        failed = result.get("failed", [])
        if failed:
            lines = "\n".join(f"{f['path']}: {f['message']}" for f in failed)
            self.show_problem(
                f"Applied {result.get('applied', 0)} changes; {len(failed)} failed:\n{lines}"
            )
            self.summary.setText(f"Synced with {self.label}, with problems.")
            self.apply_button.hide()
            self.cancel_button.setText("Close")
            return
        self.accept()

    def status_text(self) -> str:
        """The hub's status line after a sync."""
        result = self.result_data or {}
        applied = result.get("applied", 0)
        return f"Synced with {self.label}: {applied} change{'s' if applied != 1 else ''} applied"
