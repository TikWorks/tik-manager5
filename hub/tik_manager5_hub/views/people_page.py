"""Settings > Studio > People and Settings > Project > Access (TM5-123, TM5-124).

People: the studio's people (name, logins, email, role), Add person, Bind login, Set role,
Deactivate; the access mode with "who would lose what" before it changes; who joins as a
newcomer; and "Seen in this project, not in the studio" with Add as person and Bind to
existing person, so a team joins without anyone typing logins. Access: who holds which role
in the open project and below it ("Lead on Shots/SQ010").

Everything is the engine's: these pages only call ``principals.*``, ``grants.*`` and
``access.*``, and show the engine's refusal sentences. Nobody signs in and no password is
ever asked for.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5.engine.grants import CAPABILITY_WORDS, STUDIO_SCOPE
from tik_manager5_hub.api import HubError
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.dialogs import FormDialog, confirm
from tik_manager5_hub.views.settings_dialog import _Page

MODE_TEXT = {
    "open": "Open: nothing is refused, every change is still attributed",
    "guardrails": "Guardrails: prevents mistakes, not a lock",
    "enforced": "Enforced: only the studio's gateway or server writes",
}
NEWCOMER_TEXT = {
    "artist": "Everyone who can reach the studio folder joins as Artist",
    "observer": "Only people I add; others can look and ask for access",
}


def _table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    header = table.horizontalHeader()
    header.setStretchLastSection(True)
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.setMinimumHeight(170)
    return table


def _row(table: QTableWidget, values: list[str], data: Any) -> None:
    row = table.rowCount()
    table.insertRow(row)
    for column, value in enumerate(values):
        item = QTableWidgetItem(value)
        item.setData(Qt.ItemDataRole.UserRole, data)
        table.setItem(row, column, item)


def _selected(table: QTableWidget) -> Any:
    items = table.selectedItems()
    return items[0].data(Qt.ItemDataRole.UserRole) if items else None


def _buttons(*labels: str) -> tuple[QWidget, list[QPushButton]]:
    holder = QWidget()
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    made = []
    for label in labels:
        button = QPushButton(label)
        row.addWidget(button)
        made.append(button)
    row.addStretch(1)
    return holder, made


class RecoveryBanner(QFrame):
    """Red while an owner recovery waits for another owner's acknowledgement."""

    def __init__(self, page, recoveries: list[dict[str, Any]]):
        super().__init__()
        set_role(self, "banner")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        self.buttons: list[QPushButton] = []
        for grant in recoveries:
            info = grant.get("recovery") or {}
            line = QHBoxLayout()
            text = QLabel(
                f"{grant['name']} was made owner by {info.get('os_login')} on "
                f"{info.get('host')} (tik studio recover-owner): {info.get('reason')}"
            )
            text.setWordWrap(True)
            set_role(text, "danger")
            ack = QPushButton("Acknowledge")
            ack.clicked.connect(lambda _=False, g=grant["id"]: page.acknowledge(g))
            line.addWidget(text, 1)
            line.addWidget(ack)
            layout.addLayout(line)
            self.buttons.append(ack)


class PeoplePage(_Page):
    """The studio's people, the access mode and newcomers (Settings > Studio > People)."""

    def __init__(self, dialog, status: dict[str, Any]):
        super().__init__(
            "People",
            "Everyone who works in the studio's projects, bound to their OS logins, so the "
            "hub, tik and every DCC name the same person. No passwords: on a shared folder "
            "they would protect nothing.",
            status.get("folder", ""),
        )
        self.dialog = dialog
        self.status = status
        self.api = dialog.api
        self.people: list[dict[str, Any]] = []
        self.grants: dict[str, Any] = {}
        self.whoami: dict[str, Any] = {}
        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        self.seen_table: QTableWidget | None = None
        self.seen_buttons: tuple[QPushButton, ...] = ()
        self.fill_later = self._fill

    def _fill(self) -> None:
        """Read the people and grants and show them (on first show or search)."""
        self._load()
        can = self._can_manage()

        if self.grants.get("recoveries"):
            self.add(RecoveryBanner(self, self.grants["recoveries"]))

        who = QLabel(self._who_text())
        who.setWordWrap(True)
        self.add(who)
        managed = ", ".join(self._admins()) or "the studio's owners"
        if not can:
            note = QLabel(f"Managed by {managed}: read-only for you.")
            set_role(note, "muted")
            self.add(note)

        heading = QLabel("Access mode")
        set_role(heading, "section")
        self.add(heading)
        mode_row = QHBoxLayout()
        mode_row.setContentsMargins(0, 0, 0, 0)
        self.mode_combo = QComboBox()
        for mode, text in MODE_TEXT.items():
            self.mode_combo.addItem(text, mode)
        self.mode_combo.setCurrentIndex(max(0, self.mode_combo.findData(self.grants.get("mode"))))
        self.mode_combo.currentIndexChanged.connect(self._preview_mode)
        self.mode_button = QPushButton("Change mode...")
        self.mode_button.clicked.connect(self.change_mode)
        mode_row.addWidget(self.mode_combo, 1)
        mode_row.addWidget(self.mode_button)
        holder = QWidget()
        holder.setLayout(mode_row)
        self.add(holder)
        self.loss_label = QLabel("")
        self.loss_label.setWordWrap(True)
        set_role(self.loss_label, "muted")
        self.add(self.loss_label)

        newcomers = QHBoxLayout()
        newcomers.setContentsMargins(0, 0, 0, 0)
        newcomers.addWidget(QLabel("Newcomers"))
        self.newcomer_combo = QComboBox()
        for role, text in NEWCOMER_TEXT.items():
            self.newcomer_combo.addItem(text, role)
        current = self._setting("access", "newcomer_role") or "artist"
        self.newcomer_combo.setCurrentIndex(max(0, self.newcomer_combo.findData(current)))
        self.newcomer_combo.currentIndexChanged.connect(self.change_newcomers)
        newcomers.addWidget(self.newcomer_combo, 1)
        holder = QWidget()
        holder.setLayout(newcomers)
        self.add(holder)

        heading = QLabel("People")
        set_role(heading, "section")
        self.add(heading)
        self.table = _table(["Name", "Role", "Logins", "Email", "Status"])
        self._fill_people()
        self.add(self.table)
        row, (self.add_button, self.bind_button, self.role_button, self.deactivate_button) = (
            _buttons("Add person...", "Bind login...", "Set role...", "Deactivate")
        )
        self.add_button.clicked.connect(lambda: self.add_person())
        self.bind_button.clicked.connect(lambda: self.bind_login())
        self.role_button.clicked.connect(lambda: self.set_role())
        self.deactivate_button.clicked.connect(lambda: self.toggle_active())
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.add(row)
        self.add(self.problem)

        if self.api.is_open:
            self._add_seen()

        if not can:
            for widget in (
                *self.seen_buttons,
                self.mode_combo,
                self.mode_button,
                self.newcomer_combo,
                self.add_button,
                self.bind_button,
                self.role_button,
                self.deactivate_button,
            ):
                widget.setEnabled(False)
                widget.setToolTip(f"Needs Admin. Ask {managed}.")
        self._update_buttons()
        self.finish()

    # -- loading -------------------------------------------------------------------------
    def _call(self, method: str, **params: Any) -> Any:
        if "handle" in params and not params["handle"]:
            # handle=None: studio scope, on the studio this page shows (the open project's,
            # which can differ from the user's default studio).
            params.pop("handle")
            params.setdefault("folder", self.status.get("folder"))
        elif self.api.is_open and "handle" not in params and "folder" not in params:
            params["handle"] = self.api.handle
        if "handle" not in params and "folder" not in params:
            params["folder"] = self.status.get("folder")
        return self.api.raw(method, **params)

    def _studio_handle(self) -> str | None:
        """The handle that makes ``settings.set`` write the studio this page shows."""
        return self.api.handle if self.api.is_open else None

    def _load(self) -> None:
        try:
            self.people = self._call("principals.list", handle=None)["people"]
            self.grants = self._call("grants.list", handle=None)
            self.whoami = self.api.raw(
                "access.whoami", handle=self.api.handle if self.api.is_open else None
            )
        except HubError as exc:
            self.show_problem(exc.message)

    def _setting(self, section: str, key: str) -> Any:
        for item in self.dialog.resolved.get("items", []):
            if item.get("section") == section and item.get("key") == key:
                return (item.get("scopes") or {}).get("studio", item.get("value"))
        return None

    def _studio_roles(self) -> dict[str, str]:
        """person id -> the label of their studio-wide role."""
        out: dict[str, str] = {}
        for grant in self.grants.get("grants", []):
            if grant.get("scope_id") == STUDIO_SCOPE and grant.get("role"):
                out[grant["principal_id"]] = grant.get("role_label") or grant["role"]
        return out

    def _admins(self) -> list[str]:
        names = {p["id"]: p["name"] for p in self.people}
        owners = [names.get(o, o) for o in self.grants.get("owners", [])]
        return owners

    def _can_manage(self) -> bool:
        me = (self.whoami.get("principal") or {}).get("id")
        if self.grants.get("mode", "open") == "open":
            return True
        return self.whoami.get("role") in ("Owner", "Admin") or me in self.grants.get("owners", [])

    def _who_text(self) -> str:
        who = self.whoami
        if not who:
            return ""
        identity = who.get("identity") or {}
        how = {
            "person": "your login is bound to this person",
            "newcomer": "the studio does not know your login yet",
            "requested": "asked for by TIK_USER or --user, not your login",
        }.get(identity.get("source", ""), "")
        text = f"You are {who['principal']['name']}"
        if who.get("role"):
            text += f" ({who['role']})"
        if identity.get("login"):
            text += f", login {identity['login']} on {identity.get('host', '')}"
        return text + (f": {how}." if how else ".")

    def _fill_people(self) -> None:
        roles = self._studio_roles()
        member = self._setting("access", "member_role") or "artist"
        self.table.setRowCount(0)
        for person in self.people:
            role = roles.get(person["id"]) or f"{member.title()} (member)"
            status = "Active" if person.get("active") else "Inactive"
            if person.get("restricted"):
                status += ", restricted"
            _row(
                self.table,
                [
                    person["display_name"],
                    role,
                    ", ".join(person.get("logins") or []) or "-",
                    person.get("email") or "",
                    status,
                ],
                person,
            )

    def _add_seen(self) -> None:
        try:
            seen = self.api.call("principals.seen")["seen"]
        except HubError:
            return
        if not seen:
            return
        heading = QLabel(f"Seen in this project, not in {self.status.get('name', 'the studio')}")
        set_role(heading, "section")
        self.add(heading)
        self.seen_table = _table(["Login", "Machines", "Asked", "Records"])
        for entry in seen:
            _row(
                self.seen_table,
                [
                    entry["login"],
                    ", ".join(entry.get("hosts") or []),
                    entry.get("message") or ("Requested access" if entry.get("requested") else ""),
                    str(entry.get("records", 0)),
                ],
                entry,
            )
        self.seen_table.setMinimumHeight(110)
        self.add(self.seen_table)
        row, (add, bind) = _buttons("Add as person...", "Bind to existing person...")
        add.clicked.connect(self.add_seen)
        bind.clicked.connect(self.bind_seen)
        self.seen_buttons = (add, bind)
        self.add(row)

    def _update_buttons(self) -> None:
        person = _selected(self.table)
        if self.add_button.isEnabled() or self._can_manage():
            for button in (self.bind_button, self.role_button, self.deactivate_button):
                button.setEnabled(person is not None and self._can_manage())
        if person is not None:
            self.deactivate_button.setText("Deactivate" if person.get("active") else "Reactivate")

    def show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def reload(self) -> None:
        self.dialog.reload("studio/people")

    # -- actions -------------------------------------------------------------------------
    def _role_choices(self) -> list[tuple[str, str]]:
        roles = [r for r in self.grants.get("roles", []) if not r["name"].startswith("tik-")]
        return [(f"{r['label']}: {r['description']}", r["name"]) for r in roles]

    def add_person(self, login: str = "") -> bool:
        form = FormDialog(self, "Add person", "A person of the studio, bound to their OS login.")
        form.add_text("name", "Name", placeholder="Anil Yilmaz")
        form.add_text("login", "OS login", login, placeholder="anil, or STUDIOX\\anil")
        form.add_text("email", "Email (optional)")
        form.add_choice("role", "Role", self._role_choices(), "artist")
        form.validate = lambda f: "" if f.value("name").strip() else "Give their name."

        def apply(f):
            logins = [f.value("login").strip()] if f.value("login").strip() else []
            person = self._call(
                "principals.create",
                handle=None,
                name=f.value("name").strip(),
                logins=logins,
                email=f.value("email").strip(),
            )
            role = f.value("role")
            member = self._setting("access", "member_role") or "artist"
            if role and role != member:
                self._call("grants.set_role", handle=None, principal_id=person["id"], role=role)
            return person

        form.apply = apply
        if form.exec():
            self.reload()
            return True
        return False

    def bind_login(self, person: dict[str, Any] | None = None, login: str = "") -> bool:
        person = person or _selected(self.table)
        if person is None:
            return False
        form = FormDialog(
            self, "Bind login", f"This OS login acts as {person['name']} on every machine."
        )
        form.add_text("login", "OS login", login, placeholder="anil")
        form.validate = lambda f: "" if f.value("login").strip() else "Give the login."
        form.apply = lambda f: self._call(
            "principals.bind_login", handle=None, id=person["id"], login=f.value("login").strip()
        )
        if form.exec():
            self.reload()
            return True
        return False

    def set_role(self, person: dict[str, Any] | None = None) -> bool:
        person = person or _selected(self.table)
        if person is None:
            return False
        current = self._studio_roles().get(person["id"], "")
        form = FormDialog(
            self,
            "Set role",
            f"{person['name']}'s role in every project of the studio. A project or a part "
            "of one can give more (Settings > Project > Access).",
        )
        names = {r["label"]: r["name"] for r in self.grants.get("roles", [])}
        form.add_choice("role", "Role", self._role_choices(), names.get(current, "artist"))
        form.apply = lambda f: self._call(
            "grants.set_role", handle=None, principal_id=person["id"], role=f.value("role")
        )
        if form.exec():
            self.reload()
            return True
        return False

    def toggle_active(self, person: dict[str, Any] | None = None) -> bool:
        person = person or _selected(self.table)
        if person is None:
            return False
        if person.get("active"):
            ok = confirm(
                self,
                "Deactivate",
                f"Deactivate {person['name']}?",
                "They hold nothing anywhere any more; their work stays theirs and reads "
                f"'{person['name']} (inactive)'. You can reactivate them.",
                action="Deactivate",
                danger=True,
                apply=lambda _f: self._call("principals.deactivate", handle=None, id=person["id"]),
            )
        else:
            try:
                self._call("principals.deactivate", handle=None, id=person["id"], reactivate=True)
                ok = True
            except HubError as exc:
                self.show_problem(exc.message)
                ok = False
        if ok:
            self.reload()
        return ok

    def add_seen(self) -> bool:
        entry = _selected(self.seen_table) if self.seen_table is not None else None
        return self.add_person(entry["login"]) if entry else False

    def bind_seen(self) -> bool:
        entry = _selected(self.seen_table) if self.seen_table is not None else None
        if entry is None:
            return False
        form = FormDialog(
            self, "Bind to existing person", f"Login {entry['login']} acts as this person."
        )
        form.add_choice(
            "person", "Person", [(p["name"], p["id"]) for p in self.people if p.get("active")]
        )
        form.apply = lambda f: self._call(
            "principals.bind_login", handle=None, id=f.value("person"), login=entry["login"]
        )
        if form.exec():
            self.reload()
            return True
        return False

    def _preview_mode(self) -> list[dict[str, Any]]:
        mode = self.mode_combo.currentData()
        if mode == self.grants.get("mode"):
            self.loss_label.setText("")
            return []
        try:
            losses = self._call("access.preview", handle=None, mode=mode)["losses"]
        except HubError as exc:
            self.loss_label.setText(exc.message)
            return []
        if not losses:
            self.loss_label.setText("Nobody loses anything.")
        else:
            self.loss_label.setText(
                "Who would lose what: "
                + "; ".join(f"{x['name']}: {_words(x['lost'])}" for x in losses)
            )
        return losses

    def change_mode(self) -> bool:
        mode = self.mode_combo.currentData()
        if mode == self.grants.get("mode"):
            return False
        losses = self._preview_mode()
        detail = self.loss_label.text() if losses else "Nobody loses anything."
        ok = confirm(
            self,
            "Change access mode",
            f"Switch the studio to {MODE_TEXT[mode]}?",
            detail,
            action="Change mode",
            apply=lambda _f: self.api.raw(
                "settings.set",
                handle=self._studio_handle(),
                scope="studio",
                section="access",
                key="mode",
                value=mode,
            ),
        )
        if ok:
            self.reload()
        return ok

    def change_newcomers(self) -> None:
        try:
            self.api.raw(
                "settings.set",
                handle=self._studio_handle(),
                scope="studio",
                section="access",
                key="newcomer_role",
                value=self.newcomer_combo.currentData(),
            )
        except HubError as exc:
            self.show_problem(exc.message)

    def acknowledge(self, grant_id: str) -> bool:
        try:
            self._call("grants.acknowledge", handle=None, id=grant_id)
        except HubError as exc:
            self.show_problem(exc.message)
            return False
        self.reload()
        return True


class AccessPage(_Page):
    """Who holds which role in the open project, and below it (Settings > Project >
    Access): "Lead on Shots/SQ010", which TM4 could not express."""

    def __init__(self, dialog):
        super().__init__(
            "Access",
            "Roles in this project and its parts. A role here adds to what the studio gives "
            "everywhere; a lead on one sequence edits only that sequence.",
        )
        self.dialog = dialog
        self.api = dialog.api
        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        self.grants: dict[str, Any] = {"grants": [], "roles": []}
        self.whoami: dict[str, Any] = {}
        self.scopes: dict[str, str] = {}
        self.fill_later = self._fill

    def _fill(self) -> None:
        """Read the grants and the project's parts and show them (on first show or
        search)."""
        try:
            self.grants = self.api.call("grants.list")
            self.whoami = self.api.call("access.whoami")
            nodes = self.api.call("project.tree")["nodes"]
        except HubError as exc:
            self.grants, self.whoami, nodes = {"grants": [], "roles": []}, {}, []
            self.show_problem(exc.message)
        self.scopes = _scope_paths(nodes)
        mode = self.grants.get("mode", "open")
        label = QLabel(f"Access mode: {MODE_TEXT.get(mode, mode)}")
        label.setWordWrap(True)
        self.add(label)
        if self.whoami:
            role = self.whoami.get("role") or "no role"
            mine = QLabel(f"You: {self.whoami['principal']['name']} ({role})")
            set_role(mine, "muted")
            self.add(mine)
        self.table = _table(["Name", "Role", "Where"])
        for grant in self.grants.get("grants", []):
            where = (
                "Studio"
                if grant.get("where") == "Studio"
                else self.scopes.get(grant.get("scope_id"), grant.get("where", ""))
            )
            _row(self.table, [grant["name"], grant.get("role_label") or "", where], grant)
        self.add(self.table)
        row, (self.set_button, self.revoke_button) = _buttons("Set role...", "Revoke")
        self.set_button.clicked.connect(lambda: self.set_role())
        self.revoke_button.clicked.connect(lambda: self.revoke())
        self.add(row)
        self.add(self.problem)
        self.finish()

    def show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def set_role(self) -> bool:
        try:
            people = self.api.call("principals.list")["people"]
        except HubError as exc:
            self.show_problem(exc.message)
            return False
        form = FormDialog(self, "Set role", "Give a person a role in this project or a part of it.")
        form.add_choice(
            "person", "Person", [(p["name"], p["id"]) for p in people if p.get("active")]
        )
        roles = [r for r in self.grants.get("roles", []) if not r["name"].startswith("tik-")]
        form.add_choice("role", "Role", [(r["label"], r["name"]) for r in roles], "lead")
        form.add_choice("scope", "Where", [(path, sid) for sid, path in self.scopes.items()])
        form.apply = lambda f: self.api.call(
            "grants.set_role",
            principal_id=f.value("person"),
            role=f.value("role"),
            scope_id=f.value("scope"),
        )
        if form.exec():
            self.dialog.reload("project/access")
            return True
        return False

    def revoke(self) -> bool:
        grant = _selected(self.table)
        if grant is None:
            return False
        try:
            self.api.call("grants.revoke", id=grant["id"])
        except HubError as exc:
            self.show_problem(exc.message)
            return False
        self.dialog.reload("project/access")
        return True


def _words(capabilities: list[str]) -> str:
    return ", ".join(CAPABILITY_WORDS.get(c, c).lower() for c in capabilities)


def _scope_paths(nodes: list[dict[str, Any]]) -> dict[str, str]:
    """``{id: "Shots/SQ010"}`` for the project and its subprojects, tasks and categories,
    the project first ("Whole project")."""
    by_id = {n["id"]: n for n in nodes}
    out: dict[str, str] = {}

    def path(node: dict[str, Any]) -> str:
        parts = []
        while node is not None and node["kind"] != "project":
            parts.append(node["label"])
            node = by_id.get(node.get("parent_id") or "")
        return "/".join(reversed(parts))

    for node in nodes:
        if node["kind"] == "project":
            out[node["id"]] = "Whole project"
    for node in sorted(nodes, key=lambda n: path(n)):
        if node["kind"] in ("subproject", "task", "category"):
            out[node["id"]] = path(node)
    return out


class PluginApprovalPage(_Page):
    """Which studio and project plugin files may run (Settings > Studio > Plugin approval,
    TM5-125). Outside open mode an unapproved one is never imported."""

    def __init__(self, dialog, status: dict[str, Any]):
        super().__init__(
            "Plugin approval",
            "A studio or project plugin runs inside every artist's DCC, so outside access "
            "mode open only files an admin approved are loaded. A changed file needs "
            "approving again.",
            status.get("folder", ""),
        )
        self.dialog = dialog
        self.status = status
        self.api = dialog.api
        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        set_role(self.problem, "danger")
        self.problem.hide()
        self.found: dict[str, Any] = {"files": [], "required": False}
        self.fill_later = self._fill

    def _fill(self) -> None:
        """Read and hash the plugin files and show them (on first show or search)."""
        dialog = self.dialog
        try:
            self.found = self._call("studio.plugins")
        except HubError as exc:
            self.show_problem(exc.message)
        if not self.found.get("required"):
            note = QLabel("This studio is in access mode open: every plugin runs.")
            set_role(note, "muted")
            self.add(note)
        self.table = _table(["File", "From", "State", "sha256"])
        for entry in self.found.get("files", []):
            state = "Approved" if entry["approved"] else "Not approved"
            if entry.get("changed"):
                state = "Changed since approved"
            _row(
                self.table,
                [entry["file"], entry["scope"].title(), state, entry["sha256"][:12]],
                entry,
            )
        self.add(self.table)
        row, (self.approve_button, self.approve_all_button, self.revoke_button) = _buttons(
            "Approve", "Approve all", "Revoke"
        )
        self.approve_button.clicked.connect(lambda: self.approve())
        self.approve_all_button.clicked.connect(lambda: self.approve(everything=True))
        self.revoke_button.clicked.connect(lambda: self.revoke())
        self.add(row)
        self.add(self.problem)
        pending = [e for e in self.found.get("files", []) if not e["approved"]]
        self.approve_all_button.setEnabled(bool(pending))
        can = (dialog.resolved.get("can_write") or {}).get("studio", True)
        if not can:
            managed = ", ".join(((dialog.resolved.get("managed_by") or {}).get("studio") or [])[:3])
            for button in (self.approve_button, self.approve_all_button, self.revoke_button):
                button.setEnabled(False)
                button.setToolTip(f"Needs Admin. Ask {managed or 'the studio admins'}.")
        self.finish()

    def _call(self, method: str, **params: Any) -> Any:
        if self.api.is_open:
            params["handle"] = self.api.handle
        else:
            params["folder"] = self.status.get("folder")
        return self.api.raw(method, **params)

    def show_problem(self, text: str) -> None:
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def approve(self, entry: dict[str, Any] | None = None, *, everything: bool = False) -> bool:
        files = self.found.get("files", [])
        chosen = (
            [e for e in files if not e["approved"]]
            if everything
            else [x for x in [entry or _selected(self.table)] if x is not None]
        )
        if not chosen:
            return False
        try:
            self._call(
                "studio.approve_plugins",
                files=[{k: e[k] for k in ("sha256", "file", "scope")} for e in chosen],
            )
        except HubError as exc:
            self.show_problem(exc.message)
            return False
        self.dialog.reload("studio/plugin-approval")
        return True

    def revoke(self, entry: dict[str, Any] | None = None) -> bool:
        entry = entry or _selected(self.table)
        if entry is None or not entry.get("approved"):
            return False
        try:
            self._call("studio.approve_plugins", revoke=[entry["sha256"]])
        except HubError as exc:
            self.show_problem(exc.message)
            return False
        self.dialog.reload("studio/plugin-approval")
        return True
