"""The person chip, Settings > Studio > People, Settings > Project > Access, read-only
settings pages and greyed-out actions (TM5-123, TM5-124)."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QLabel

from tik_manager5.engine import identity as identity_module
from tik_manager5.engine.settings import UserSettings
from tik_manager5_hub.views.settings_dialog import SettingsDialog


@pytest.fixture
def login(monkeypatch):
    state = {"login": "arda"}
    monkeypatch.setattr(identity_module, "os_login", lambda: state["login"])
    return state


@pytest.fixture
def studio_world(window, tmp_path, login):
    """Studio X in guardrails, founded by Arda's login; a project with Shots/SQ010."""
    folder = tmp_path / "x_common"
    folder.mkdir()
    window.api.raw("studio.init", folder=str(folder), name="Studio X")
    UserSettings.load().set("general", "studio_folder", str(folder))
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    created = window.api.raw("project.create", parent_folder=str(jobs), name="Show")
    root = created["project_root"]
    window.open_project(root)
    window.settle()
    project_id = created["project"]["id"]
    shots = window.api.call(
        "create.subproject", parent_id=project_id, name="Shots", subproject_type="sequence"
    )
    window.api.call(
        "create.subproject", parent_id=shots["id"], name="SQ010", subproject_type="sequence"
    )
    window.reload()
    window.settle()
    return {"folder": folder, "root": root, "project_id": project_id, "shots": shots}


def _dialog(qtbot, window, page=""):
    dialog = SettingsDialog(window.api, window.settings, parent=window, page=page)
    qtbot.addWidget(dialog)
    return dialog


def test_person_chip_and_people_page(qtbot, window, studio_world, login, dialogs):
    chip = window.person_chip
    chip.load(window.api)
    assert chip.text() == "arda · Owner · Guardrails"
    assert "prevents mistakes, not a lock" in chip.toolTip()

    dialog = _dialog(qtbot, window, "studio/people")
    page = dialog.pages["studio/people"]
    assert page.table.rowCount() == 1 and page.table.item(0, 1).text() == "Owner"
    # Clicking the button opens the dialog (clicked passes checked=False, which once
    # reached the login field and failed silently).
    dialogs.answers = [{"name": "Adam Young", "login": "adam", "role": "lead"}]
    page.add_button.click()
    assert dialogs.answers == []
    page = dialog.pages["studio/people"]
    rows = {page.table.item(r, 0).text(): r for r in range(page.table.rowCount())}
    assert page.table.item(rows["Adam Young"], 1).text() == "Lead"
    assert page.table.item(rows["Adam Young"], 2).text() == "adam"

    # The mode change says who would lose what first.
    page.mode_combo.setCurrentIndex(page.mode_combo.findData("enforced"))
    assert "Adam Young" in page.loss_label.text()

    # A newcomer asks for access; the People page lists them with Add and Bind.
    login["login"] = "emma"
    window.open_project(studio_world["root"])
    window.settle()
    window.person_chip.load(window.api)
    assert window.person_chip.text().endswith("newcomer")
    window.api.call("access.request", message="I light shots")
    login["login"] = "arda"
    window.open_project(studio_world["root"])
    window.settle()
    dialog = _dialog(qtbot, window, "studio/people")
    page = dialog.pages["studio/people"]
    assert page.seen_table is not None and page.seen_table.item(0, 0).text() == "emma"
    page.seen_table.selectRow(0)
    dialogs.answers = [{"name": "Emma", "role": "artist"}]
    assert page.add_seen()
    page = dialog.pages["studio/people"]
    assert page.seen_table is None
    rows = {page.table.item(r, 0).text(): r for r in range(page.table.rowCount())}
    page.table.selectRow(rows["Emma"])
    dialogs.answers = [{}]
    assert page.toggle_active()
    page = dialog.pages["studio/people"]
    rows = {page.table.item(r, 0).text(): r for r in range(page.table.rowCount())}
    assert page.table.item(rows["Emma (inactive)"], 4).text() == "Inactive"


def test_people_access_and_templates_read_when_shown(qtbot, window, studio_world, monkeypatch):
    """Settings builds every page on each open and Apply: the pages that read the whole
    project, hash the plugin files or list the templates do so when shown or searched."""
    calls: list[str] = []
    transport = window.api._transport

    def counting(method, params):
        calls.append(method)
        return transport(method, params)

    monkeypatch.setattr(window.api, "_transport", counting)
    heavy = {"principals.seen", "studio.plugins", "project.tree", "project.templates"}
    dialog = _dialog(qtbot, window, "user/general")
    assert not heavy & set(calls)
    dialog.select_page("studio/people")
    assert calls.count("principals.seen") == 1
    dialog.select_page("project/access")
    assert calls.count("project.tree") == 1
    dialog.select_page("user/templates")
    assert calls.count("project.templates") == 1
    assert dialog.pages["project/access"].table.rowCount() > 0
    assert not {"studio.plugins"} & set(calls)

    # A search reads the pages not shown yet, so it still finds what they hold.
    dialog = _dialog(qtbot, window, "user/general")
    found = dialog.search_settings("naming.py")
    assert "studio/plugin-approval" not in found
    (studio_world["folder"] / "plugins").mkdir()
    (studio_world["folder"] / "plugins" / "naming.py").write_text("x = 1\n")
    dialog = _dialog(qtbot, window, "user/general")
    assert "studio/plugin-approval" in dialog.search_settings("naming.py")


def test_access_tab_greyed_actions_and_read_only_settings(
    qtbot, window, studio_world, login, dialogs
):
    adam = window.api.call("principals.create", name="Adam", logins=["adam"])
    dialog = _dialog(qtbot, window, "project/access")
    page = dialog.pages["project/access"]
    sq010 = next(sid for sid, path in page.scopes.items() if path == "Shots/SQ010")
    dialogs.answers = [{"person": adam["id"], "role": "lead", "scope": sq010}]
    assert page.set_role()
    page = dialog.pages["project/access"]
    wheres = [page.table.item(r, 2).text() for r in range(page.table.rowCount())]
    assert "Shots/SQ010" in wheres

    login["login"] = "adam"
    window.open_project(studio_world["root"])
    window.settle()
    window.person_chip.load(window.api)
    assert window.person_chip.text() == "Adam · Artist · Guardrails"
    # The tree's menu on Shots: New task needs Lead there; on SQ010 Adam is one.
    nodes = window.tree_panel.nodes
    shots = next(n for n in nodes.values() if n["label"] == "Shots")
    sq = next(n for n in nodes.values() if n["label"] == "SQ010")
    menu = window.tree_panel.build_menu(shots)
    disabled = window.gate_menu(menu, shots)
    assert "New task..." in disabled and "Delete..." in disabled
    # Moving and duplicating structure follow the same grants (TM5-171).
    assert "Duplicate..." in disabled
    refused = next(a for a in menu.actions() if a.text() == "New task...")
    assert "needs Lead" in refused.toolTip() and "Ask arda" in refused.toolTip()
    menu = window.tree_panel.build_menu(sq)
    allowed_there = window.gate_menu(menu, sq)
    assert "New task..." not in allowed_there and "Move to..." not in allowed_there

    # Studio and project settings pages are read-only for Adam, naming who manages them.
    dialog = _dialog(qtbot, window, "studio/preview")
    preview = dialog.pages["studio/preview"]
    assert not preview.widget().isEnabled()
    dialog.select_page("studio/people")  # a page reads the sidecar when it is shown
    people = dialog.pages["studio/people"]
    assert not people.add_button.isEnabled() and "Ask arda" in people.add_button.toolTip()
    assert all(not b.isEnabled() for b in people.seen_buttons)
    rows = {people.table.item(r, 0).text(): r for r in range(people.table.rowCount())}
    # Adam leads SQ010 only: his studio-wide role stays the member role.
    assert people.table.item(rows["Adam"], 1).text() == "Artist (member)"


def test_history_and_plugin_approval(qtbot, window, studio_world, login, dialogs):
    from PySide6.QtCore import QCoreApplication, QEvent

    from tik_manager5_hub.views.history_dialog import HistoryDialog

    # Every tree menu offers History...; it lists the creation and each rename.
    shots = studio_world["shots"]
    window.api.call("annotations.set", target_id=shots["id"], field="label", value="Shots2")
    window.reload()
    window.settle()
    node = next(n for n in window.tree_panel.nodes.values() if n["id"] == shots["id"])
    menu = window.tree_panel.build_menu(node)
    window.gate_menu(menu, node)
    assert "History..." in [a.text() for a in menu.actions()]
    dialog = HistoryDialog(window.api, node, parent=window)
    qtbot.addWidget(dialog)
    whats = [dialog.table.item(r, 3).text() for r in range(dialog.table.rowCount())]
    assert whats == ["Created", "Renamed"]
    assert dialog.table.item(1, 1).text() == "arda" and dialog.table.item(1, 4).text() == "Shots2"
    dialog.close()

    # History... from the menu frees its dialog on close (each one stayed under the window).
    for _ in range(2):
        window.show_history(node)
        opened = [d for d in window.findChildren(HistoryDialog) if d.isVisible()]
        assert len(opened) == 1
        opened[0].reject()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not [d for d in window.findChildren(HistoryDialog) if d is not dialog]

    # A studio plugin waits for approval on Settings > Studio > Plugin approval.
    (studio_world["folder"] / "plugins").mkdir()
    (studio_world["folder"] / "plugins" / "naming.py").write_text("x = 1\n")
    settings = _dialog(qtbot, window, "studio/plugin-approval")
    page = settings.pages["studio/plugin-approval"]
    assert page.table.item(0, 0).text() == "naming.py"
    assert page.table.item(0, 2).text() == "Not approved"
    assert page.approve(everything=True)
    page = settings.pages["studio/plugin-approval"]
    assert page.table.item(0, 2).text() == "Approved"


def test_import_a_tm4_commons(qtbot, window, tmp_path, login, monkeypatch):
    # TM5-126: Settings > Studio > Studio offers the import; the dialog shows the plan and
    # imports with the logins as corrected.
    import json
    import shutil
    from pathlib import Path

    from tik_manager5_hub.views.display import set_author_names, version_meta
    from tik_manager5_hub.views.tm4_commons_dialog import ImportCommonsDialog, plan_summary

    commons = tmp_path / "commons"
    fixtures = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "tm4" / "commons"
    shutil.copytree(fixtures, commons)
    (commons / "management_settings.json").write_text(json.dumps({"commons_id": "abc123"}))
    UserSettings.load().set("general", "studio_folder", str(commons))
    settings = _dialog(qtbot, window, "studio/studio")
    page = settings.pages["studio/studio"]
    assert page.import_button.text() == "Import a TM4 commons..."
    # Clicking asks for the folder (clicked's checked=False once skipped the question).
    from tik_manager5_hub.views import studio_page

    asked = []
    monkeypatch.setattr(
        studio_page.QFileDialog,
        "getExistingDirectory",
        lambda *a, **k: asked.append(a) or "",
    )
    page.import_button.click()
    assert asked

    dialog = ImportCommonsDialog(window.api, str(commons), parent=window)
    qtbot.addWidget(dialog)
    assert plan_summary(dialog.plan).startswith("3 people")
    rows = {dialog.table.item(r, 0).text(): r for r in range(dialog.table.rowCount())}
    assert dialog.table.item(rows["Admin"], 2).text() == "none"
    assert dialog.logins["Arda Kutlu"].text() == "arda.kutlu"
    dialog.logins["Arda Kutlu"].setText("arda")
    dialog.logins["Adam"].setText("")
    assert dialog.run() and dialog.result_["made"]
    bound = {p["tm4_name"]: p["bound_login"] for p in dialog.result_["people"]}
    assert bound["Adam"] == ""

    set_author_names({"Admin": "unknown (TM4: Admin)"})
    try:
        assert version_meta({"created_by": "Admin"}).startswith("unknown (TM4: Admin)")
    finally:
        set_author_names({})


def test_names_read_after_the_first_view_replace_the_ids(window, project, monkeypatch):
    """The studio's names come after the lists are drawn: what shows a person's id until
    then (the details, a work's tooltip) shows the name, and a failed read keeps it."""
    from PySide6.QtWidgets import QLabel

    from tik_manager5_hub.api import HubError
    from tik_manager5_hub.views.display import set_author_names

    def shown():
        labels = " | ".join(label.text() for label in window.details.findChildren(QLabel))
        return labels, window.works_panel.works.currentItem().toolTip()

    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    author = window.works_panel.selected_version()["record"]["created_by"]
    assert all(author in text for text in shown())

    whoami = window.api.raw("access.whoami", handle=window.api.handle)
    try:
        chip = window.person_chip
        real = window.api.raw

        def named(method, **params):
            if method == "access.whoami":
                return {**whoami, "names": {author: "Jane Doe"}}
            return real(method, **params)

        monkeypatch.setattr(window.api, "raw", named)
        window.refresh_status_chips()
        window.settle()
        assert all("Jane Doe" in text and author not in text for text in shown())

        redrawn = []
        chip.names_changed.connect(lambda: redrawn.append(1))
        window.refresh_status_chips()  # every half minute: the same names draw nothing
        window.settle()

        def failing(method, **params):
            if method == "access.whoami":
                raise HubError("busy", "The studio folder is not answering.")
            return real(method, **params)

        monkeypatch.setattr(window.api, "raw", failing)
        window.refresh_status_chips()
        window.settle()
        window.on_version_selected(window.works_panel.selected_version())
        assert not redrawn
        assert all("Jane Doe" in text for text in shown())
    finally:
        set_author_names({})


def test_people_page_works_on_the_studio_it_shows(qtbot, window, studio_world, tmp_path):
    """The open project's studio (X) is not the user's default (Y): the People page lists
    and changes X, the studio it shows."""
    other = tmp_path / "y_common"
    other.mkdir()
    window.api.raw("studio.init", folder=str(other), name="Studio Y")
    UserSettings.load().set("general", "studio_folder", str(other))
    window.open_project(studio_world["root"])
    window.settle()
    window.api.call("principals.create", name="Bea", logins=["bea"])

    dialog = _dialog(qtbot, window, "studio/people")
    page = dialog.pages["studio/people"]
    assert page.status.get("folder") == str(studio_world["folder"])
    names = {page.table.item(r, 0).text() for r in range(page.table.rowCount())}
    assert "Bea" in names
    page.newcomer_combo.setCurrentIndex(page.newcomer_combo.findData("observer"))
    page.change_newcomers()
    roles = {}
    for name, handle in (("x", window.api.handle), ("y", None)):
        resolved = window.api.raw("settings.get", handle=handle)
        item = next(
            i for i in resolved["items"] if (i["section"], i["key"]) == ("access", "newcomer_role")
        )
        roles[name] = (item.get("scopes") or {}).get("studio")
    assert roles["x"] == "observer" and roles["y"] != "observer"


def _studio_page(qtbot, window):
    """The Studio page as the hub opens it, its projects read on a worker thread."""
    dialog = SettingsDialog(
        window.api,
        window.settings,
        parent=window,
        page="studio/studio",
        background=window.background,
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: not window.background.busy(), timeout=5000)
    return dialog, dialog.pages["studio/studio"]


def test_release_a_project_from_the_studio_page(qtbot, window, studio_world, login, dialogs):
    window.api.call("principals.create", name="Jane Doe", logins=["jane"])
    dialog, page = _studio_page(qtbot, window)
    assert not page.projects.isHidden() and page.projects.topLevelItemCount() == 1
    item = page.projects.topLevelItem(0)
    assert (item.text(0), item.text(1)) == ("Show", studio_world["root"])
    project = item.data(0, 0x0100)

    # An artist sees the list; Release is greyed out and says why.
    login["login"] = "jane"
    jane_dialog, jane_page = _studio_page(qtbot, window)
    (action,) = jane_page.project_menu(project).actions()
    assert action.text() == "Release..." and not action.isEnabled()
    assert "needs Admin" in action.toolTip()
    jane_dialog.close()

    login["login"] = "arda"
    dialogs.answers = [None]  # cancelled: nothing changes
    assert not page.release(project)
    assert len(window.api.raw("studio.projects", folder=str(studio_world["folder"]))["projects"])
    (action,) = page.project_menu(project).actions()
    assert action.isEnabled()
    dialogs.answers = [{}]
    action.trigger()
    assert window.api.call("access.whoami")["mode"] == "open"
    qtbot.waitUntil(lambda: not window.background.busy(), timeout=5000)
    page = dialog.pages["studio/studio"]
    item = page.projects.topLevelItem(0)  # still listed, greyed out, to take it back
    assert (item.text(0), item.text(1)) == ("Show", "Released")
    (action,) = page.project_menu(item.data(0, 0x0100)).actions()
    assert action.text() == "Take Back" and action.isEnabled()
    action.trigger()
    assert window.api.call("access.whoami")["mode"] == "guardrails"
    qtbot.waitUntil(lambda: not window.background.busy(), timeout=5000)
    item = dialog.pages["studio/studio"].projects.topLevelItem(0)
    assert item.text(1) == studio_world["root"]


def test_the_projects_are_read_when_the_page_is_shown(qtbot, window, studio_world, monkeypatch):
    calls: list[str] = []
    transport = window.api._transport
    monkeypatch.setattr(window.api, "_transport", lambda m, p: calls.append(m) or transport(m, p))
    dialog = _dialog(qtbot, window, "user/general")
    dialog.show()
    assert "studio.projects" not in calls
    dialog.select_page("studio/studio")
    assert calls.count("studio.projects") == 1


def test_forget_another_studio(qtbot, window, studio_world, tmp_path, dialogs):
    other = tmp_path / "y_common"
    other.mkdir()
    window.api.raw("studio.init", folder=str(other), name="Studio Y")
    dialog, page = _studio_page(qtbot, window)
    (uid,) = page.use_buttons
    entry = next(s for s in window.api.raw("studio.known")["studios"] if s["uid"] == uid)
    (blocked,) = page.known_menu({**entry, "default": True}).actions()
    assert not blocked.isEnabled() and "your studio folder" in blocked.toolTip()
    # A right-click anywhere on the row, its labels too, opens the menu.
    row = page.use_buttons[uid].parentWidget()
    opened = []
    row.customContextMenuRequested.disconnect()
    row.customContextMenuRequested.connect(opened.append)
    label = row.findChildren(QLabel)[0]
    at = label.rect().center()
    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, at, label.mapToGlobal(at))
    QApplication.sendEvent(label, event)
    assert opened
    dialogs.answers = [{}]
    page.known_menu(entry).actions()[0].trigger()
    assert [s["name"] for s in window.api.raw("studio.known")["studios"]] == ["Studio X"]
    assert not hasattr(dialog.pages["studio/studio"], "use_buttons")
    assert (other / ".tik-studio").is_dir()
