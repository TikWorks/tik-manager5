"""What the hub shows of local work (TM5-135): badges, counts, Send, Ask to Send, Lost."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QFrame, QPushButton

from tik_manager5.engine import Engine, Principal
from tik_manager5_hub.local_work import LOCATION_KEYS

ADAM = Principal("adam", "Adam Davis", "user")


def _rows(view):
    from tik_manager5_hub.views.works_panel import ITEM_ROLE

    return [view.item(i).data(ITEM_ROLE) for i in range(view.count())]


@pytest.fixture
def local(window, project, tmp_path):
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.api.call(
        "settings.apply",
        changes=[
            {"scope": "project", "section": "localization", "key": "policy", "value": "required"}
        ],
    )
    source = tmp_path / "cache_layout.ma"
    source.write_text("mine")
    mine = window.api.call(
        "works.create_from_file",
        category_id=info["anim_category_id"],
        name="cache",
        file_path=str(source),
    )["work_version"]
    adam = Engine.open(root, ADAM, host="ws-adam", local_files=tmp_path / "adam-cache")
    from tests.engine.conftest import FakeSceneHandler

    theirs = adam.new_work_version(info["anim_work_id"], FakeSceneHandler(content="adam"))
    adam.local.hub_heartbeat()
    window.reload()
    window.settle()
    return {"window": window, "info": info, "mine": mine, "theirs": theirs, "adam": adam}


def test_badges_counts_and_the_newest_reachable(local):
    window, info, theirs = local["window"], local["info"], local["theirs"]
    assert local["mine"]["body"]["storage"] == "local"
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    rows = _rows(window.works_panel.versions)
    newest = rows[0]
    assert newest["id"] == theirs.id
    assert ("On ws-adam (not sent)", "warning", "warning_soft") in newest["badges"]
    assert "adam's hub is open on ws-adam now" in newest["tooltip"]
    # Open starts from the newest version this machine can open.
    selected = window.works_panel.selected_version()
    assert selected["number"] == theirs.body["number"] - 1
    assert selected["newer_elsewhere"] == [f"v{theirs.body['number']:03d}"]
    assert "is the newest you can open" in window.status_text.text()
    # Counts: the tree, the work rows, Send All, the Not sent filter.
    counts = window.local_overview["counts"]
    assert counts[info["anim_work_id"]] == 1
    node = window.tree_panel.nodes[info["anim_task_id"]]
    assert node["unsent"] == 2  # adam's and mine, both under the anim task
    works = {w["id"]: w for w in _rows(window.works_panel.works)}
    assert works[info["anim_work_id"]]["unsent"] == 1
    assert window.send_all_button.text() == "Send All (1)" and window.send_all_button.isVisible()
    window.unsent_chip.setChecked(True)
    shown = {w["id"] for w in _rows(window.works_panel.works)}
    assert info["anim_work_id"] in shown and info["layout_work_id"] not in shown
    window.unsent_chip.setChecked(False)
    window.settle()


def test_a_reload_keeps_the_version_picked(local):
    """The newest reachable version is the default for a new list only: a reload (a
    teammate's save, a tracker sync) keeps the version the user picked."""
    window, info, theirs = local["window"], local["info"], local["theirs"]
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    rows = _rows(window.works_panel.versions)
    for picked in (theirs.id, rows[-1]["id"]):
        window.works_panel.versions.setCurrentRow(
            next(i for i, v in enumerate(rows) if v["id"] == picked)
        )
        window.settle()
        window.set_status("")
        window.reload()
        window.settle()
        assert window.works_panel.selected_version()["id"] == picked
        assert "is the newest you can open" not in window.status_text.text()


def test_host_lost_is_not_offered_for_your_own_machine():
    """The principal id decides who owns a version, even when the login holds '@'."""
    from types import SimpleNamespace

    from tik_manager5_hub.main_window import MainWindow

    def choices(project, owner):
        window = SimpleNamespace(api=SimpleNamespace(project=project))
        window.me_id = lambda: MainWindow.me_id(window)
        state = {"owner": owner, "host": "ws2", "unsent": True}
        return [key for key, _, _ in MainWindow._local_choices(window, "elsewhere", {}, state)]

    me = "login:akutlu@studio.local"
    project = {"actor": f"{me}@ws1", "principal": {"id": me}}
    assert choices(project, me) == ["ask", "lost"]
    assert choices({"actor": f"{me}@ws1"}, me) == ["ask", "lost"]
    assert choices(project, "login:adam") == ["ask", "lost", "host_lost"]


def test_a_teammates_unsent_version_cannot_be_opened_and_can_be_asked_for(local, dialogs):
    window, info, theirs = local["window"], local["info"], local["theirs"]
    window.reveal(info["anim_category_id"], info["anim_work_id"], theirs.id)
    window.settle()
    card = window.details.findChild(QFrame, "local_state")
    assert card is not None and window.details.notices.indexOf(card) >= 0
    reason = card.findChild(type(card.children()[1]), "local_reason").text()
    assert "ws-adam" in reason and "not sent" in reason
    open_button = next(
        b for b in window.details.findChildren(QPushButton) if b.text().startswith("Open in")
    )
    assert not open_button.isEnabled() and "ws-adam" in open_button.toolTip()
    menu = window.build_version_menu(window.works_panel.selected_version())
    texts = {a.text(): a for a in menu.actions()}
    assert not texts["Open in Maya"].isEnabled()
    assert "Ask to Send..." in texts and "ws-adam is gone..." in texts
    window.open_version(window.works_panel.selected_version())
    assert "ws-adam" in window.status_text.text()
    dialogs.answers = [{"note": "for lighting"}]
    window.findChild(QPushButton, "local:ask").click()
    window.settle()
    asked = local["adam"].sync_requests("adam")
    assert [(r["record_id"], r["note"]) for r in asked] == [(theirs.id, "for lighting")]


def test_a_redraw_of_the_selected_version_does_not_locate_it_again(local, monkeypatch):
    """Each local.locate refreshes under the project lock and checks files on the share:
    redraws of the same selection (files checked, presence, a theme) reuse the answer; a
    new selection or a new list of versions asks again."""
    window, info, theirs = local["window"], local["info"], local["theirs"]
    located = []
    real = window.api.call

    def call(method, **params):
        if method == "local.locate":
            located.append(params["record_id"])
        return real(method, **params)

    monkeypatch.setattr(window.api, "call", call)
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    selected = window.works_panel.selected_version()
    assert selected["newer_elsewhere"] and located.count(selected["id"]) == 1
    window.reload_views_only()
    window.settle()
    assert located.count(selected["id"]) == 1
    card = window.details.findChild(QFrame, "local_state")
    assert card is not None and "Newer: " in card.findChild(type(window.status_text)).text()
    # Another version, then back: asked again.
    rows = _rows(window.works_panel.versions)
    window.works_panel.versions.setCurrentRow(
        next(i for i, v in enumerate(rows) if v["id"] == theirs.id)
    )
    window.settle()
    window.works_panel.versions.setCurrentRow(
        next(i for i, v in enumerate(rows) if v["id"] == selected["id"])
    )
    window.settle()
    assert located.count(theirs.id) >= 1 and located.count(selected["id"]) == 2
    # The versions listed again: asked again.
    window.on_work_selected(window.works_panel.selected_work())
    window.settle()
    assert located.count(selected["id"]) == 3


def test_the_owner_sees_the_request_and_sends(local):
    window, mine = local["window"], local["mine"]
    local["adam"].request_send(mine["id"], "need it")
    window.reload()
    window.settle()
    assert window.requests_banner.isVisible()
    text = window.requests_banner.findChildren(type(window.status_text))[0].text()
    assert text.startswith("adam asked for") and "v001" in text and "need it" in text
    window.requests_banner.findChild(QPushButton, f"send_request:{mine['id']}").click()
    window.settle()
    window.settle()
    assert "Sent v001 to the studio." in window.status_text.text()
    assert not window.requests_banner.isVisible()
    assert window.api.call("local.locate", record_id=mine["id"])["where"] == "origin"
    assert not window.send_all_button.isVisible()


def test_a_request_names_a_work_outside_the_selected_category(local):
    """Found: the banner read "adam asked for a work v001" unless the requested work's
    category was the one selected."""
    window, info, mine = local["window"], local["info"], local["mine"]
    local["adam"].request_send(mine["id"], "")
    window.tree_panel.select(info["layout_category_id"])
    window.reload()
    window.settle()
    assert mine["parent_id"] not in {w["id"] for w in window.works}
    text = window.requests_banner.findChildren(type(window.status_text))[0].text()
    assert text == f"adam asked for {window.tree_panel.nodes[mine['parent_id']]['label']} v001"


def _wait_for_the_queue(qtbot, window):
    def finished():
        window.settle()
        jobs = window.api.call("local.jobs")
        assert not jobs["running"] and jobs["jobs"]
        assert all(j["state"] == "done" for j in jobs["jobs"])

    qtbot.waitUntil(finished, timeout=20000)
    window.load_local_jobs()
    window.settle()


def test_send_all_and_mark_a_dead_machine_lost(qtbot, local, dialogs):
    window, info, theirs = local["window"], local["info"], local["theirs"]
    # The status bar: this machine only, with Send All (TM5-137).
    assert window.local_bar.isVisible()
    assert window.local_bar_text.text().startswith("This machine only: 1 version, ")
    assert window.local_bar_text.text().endswith("oldest today")
    window.send_all_button.click()
    _wait_for_the_queue(qtbot, window)
    assert window.api.call("local.locate", record_id=local["mine"]["id"])["where"] == "origin"
    assert window.status_text.text() == "Sending finished."
    window.settle()
    assert not window.local_bar.isVisible()
    window.reveal(info["anim_category_id"], info["anim_work_id"], theirs.id)
    window.settle()
    dialogs.answers = [{"reason": "disk died"}]
    window.mark_host_lost("ws-adam")
    window.settle()
    window.reveal(info["anim_category_id"], info["anim_work_id"], theirs.id)
    window.settle()
    row = next(v for v in _rows(window.works_panel.versions) if v["id"] == theirs.id)
    assert ("Lost", "danger", "danger_soft") in row["badges"]


def test_location_badges_use_the_hubs_badge_tones(qtbot, local):
    """The location badges are TM5-173 badge keys: their tones and meanings are in
    status.BADGES, and Help > Colours and Badges (the "?" too) explains the colours."""
    from tik_manager5_hub.status import BADGES, LEGEND

    window = local["window"]
    for key in LOCATION_KEYS:
        assert key in BADGES
    examples = " ".join(row[3] for row in LEGEND)
    for words in ("at studio", "local (not sent)", "changed since sent", "not here yet", "lost"):
        assert words in examples
    window.show_local_legend()
    qtbot.addWidget(window.legend_dialog)
    assert window.legend_dialog.windowTitle() == "Colours and Badges"


def test_make_available_and_local_files(qtbot, local):
    from PySide6.QtCore import Qt

    from tik_manager5_hub.views.local_files_dialog import LocalFilesDialog

    window, info = local["window"], local["info"]
    assert window.local_files_button.isVisible()
    menu = window.build_work_menu({"id": info["layout_work_id"], "label": "layout"})
    assert "Make Available Locally" in [a.text() for a in menu.actions()]
    window.make_available([info["layout_work_id"]])
    window.settle()
    window.settle()
    assert "copied to this machine" in window.status_text.text()
    labels = {w["id"]: w["label"] for w in window.works}
    dialog = LocalFilesDialog(window.api, window.background, labels, parent=window)
    qtbot.addWidget(dialog)
    window.settle()
    states = {dialog.files.topLevelItem(i).text(3) for i in range(dialog.files.topLevelItemCount())}
    assert {"pulled", "local"} <= states
    dialog.verify()
    window.settle()
    assert dialog.status.text() == "Every local copy is intact."
    dialog.tabs.setCurrentIndex(1)
    window.settle()
    rows = [dialog.plan.topLevelItem(i) for i in range(dialog.plan.topLevelItemCount())]
    ticked = [r for r in rows if r.checkState(0) == Qt.CheckState.Checked]
    assert ticked and all("verified" in r.text(1) for r in ticked)
    assert any("send it first" in r.text(1) for r in rows)  # mine, never sent
    assert dialog.remove_button.isEnabled() and dialog.remove_button.text().startswith("Remove")
    dialog.remove_button.click()
    window.settle()
    window.settle()
    assert dialog.status.text().startswith("Removed")
    dialog.tabs.setCurrentIndex(2)
    window.settle()
    owners = [
        dialog.report.topLevelItem(i).text(0) for i in range(dialog.report.topLevelItemCount())
    ]
    assert "adam on ws-adam" in owners


def test_local_files_name_works_outside_the_shown_category(qtbot, local):
    """A dependency copied with a version sits in another category: its rows still name
    their work (they read "publish v001 alembic" before)."""
    from tik_manager5_hub.views.local_files_dialog import LocalFilesDialog

    window, info = local["window"], local["info"]
    window.make_available([info["layout_work_id"]])
    window.settle()
    window.settle()
    dialog = LocalFilesDialog(window.api, window.background, {}, parent=window)
    qtbot.addWidget(dialog)
    window.settle()
    names = [dialog.files.topLevelItem(i).text(0) for i in range(dialog.files.topLevelItemCount())]
    assert names and not [n for n in names if n.startswith(("v0", "publish "))]


def test_free_local_space_starts_at_the_artists_cache_limit(qtbot, local, monkeypatch):
    from tik_manager5_hub.views.local_files_dialog import LocalFilesDialog
    from tik_manager5_hub.views.settings_dialog import SettingsDialog

    window = local["window"]
    limit = {"scope": "user", "section": "local_cache", "key": "cache_limit_gb", "value": 50}
    monkeypatch.setattr(
        SettingsDialog, "exec", lambda self: window.api.call("settings.apply", changes=[limit])
    )
    window.open_settings()
    window.settle()
    opened = []
    monkeypatch.setattr(LocalFilesDialog, "open", lambda self: opened.append(self))
    window.show_local_files()
    window.settle()
    (dialog,) = opened
    qtbot.addWidget(dialog)
    assert dialog.limit.value() == 50 and dialog._options()["limit_gb"] == 50


def test_the_status_bar_warns_and_shows_progress(local):
    window = local["window"]
    window.local_overview = {
        **window.local_overview,
        "summary": {
            "count": 7,
            "size": 2_300_000_000,
            "oldest_days": 4.2,
            "max_unsent_days": 5,
            "level": "approaching",
        },
    }
    window.local_jobs = {}
    window.show_local_bar()
    text = window.local_bar_text.text()
    assert text.startswith("This machine only: 7 versions, ") and text.endswith("oldest 4 days")
    assert window.local_bar_text.property("role") == "warning"
    assert "Close to 5 days" in window.local_bar_text.toolTip()
    window.local_overview["summary"]["level"] = "over"
    window.show_local_bar()
    assert window.local_bar_text.property("role") == "danger"
    window.local_jobs = {
        "running": True,
        "progress": {"done": 62, "total": 100},
        "jobs": [{"state": "running"}, {"state": "queued"}],
    }
    window.show_local_bar()
    assert window.local_bar_text.text() == "Sending to the studio: 62% (2 to go)"
    assert not window.send_all_button.isEnabled()


def test_send_when_idle(qtbot, local):
    window = local["window"]
    window.api.call(
        "settings.apply",
        changes=[
            {
                "scope": "project",
                "section": "localization",
                "key": "send_when_idle_minutes",
                "value": 10,
            }
        ],
    )
    window.reload()
    window.settle()
    window.run_local_queue()  # not idle yet: nothing is queued
    window.settle()
    assert window.api.call("local.jobs")["jobs"] == []
    window._last_input -= 11 * 60
    assert window.idle_minutes() >= 10
    window.run_local_queue()
    _wait_for_the_queue(qtbot, window)
    assert window.api.call("local.locate", record_id=local["mine"]["id"])["where"] == "origin"


def test_closing_the_project_forgets_its_local_work(local):
    """Found: after closing a project with unsent versions the status bar and Send All
    stayed on the start page, and Send All queued the closed project's versions."""
    window = local["window"]
    assert window.local_overview.get("mine_here")
    assert window.send_all_button.isVisibleTo(window)
    held = []
    real = window.background
    window.background = type("Held", (), {"run": lambda _s, *job: held.append(job)})()
    window.load_local_jobs()  # a transfers poll still on its way when the project closes
    window.background = real
    window.close_project()
    _fetch, show, failed = held[0]
    show({"running": True, "jobs": [{"state": "running"}], "summary": {"count": 7}})
    failed(RuntimeError("late"))
    assert not window._jobs_timer.isActive() and not window._queue_was_running
    assert window.local_overview == {} and window.local_jobs == {}
    assert not window.local_bar.isVisibleTo(window)
    assert not window.send_all_button.isVisibleTo(window)
    assert not window.requests_banner.isVisibleTo(window)
    assert not window._local_enabled()
    window.send_versions(None)
    assert window.status_text.text() == "Nothing to send."


def test_a_row_refresh_keeps_where_the_file_is(qtbot):
    from tik_manager5_hub.views.works_panel import WorksPanel

    panel = WorksPanel()
    qtbot.addWidget(panel)
    version = {
        "id": "v1",
        "kind": "work_version",
        "number": 1,
        "badge_tip": "Not sent",
        "tooltip": "Only on ws12. 2 requests to send it.",
    }
    panel.set_versions([version])
    assert "Only on ws12" in panel.versions.item(0).toolTip()
    panel.update_rows(panel.versions, lambda v: {**v, "open_by_names": ["adam"]})
    tip = panel.versions.item(0).toolTip()
    assert "Only on ws12" in tip and "Not sent" in tip


def test_unsent_work_shows_the_oldest_version_in_local_time(qtbot):
    """The report's oldest is a zoned ISO time: Oldest shows it in local time, like every
    other view (it printed the UTC clock as if it were local)."""
    from types import SimpleNamespace

    from tik_manager5_hub.views.display import local_time
    from tik_manager5_hub.views.local_files_dialog import LocalFilesDialog

    oldest = "2026-10-24T09:12:33.123000+00:00"

    class Background:
        def run(self, fetch, done, failed):
            done(fetch())

    def call(method, **params):
        if method == "local.report":
            return {"groups": [{"owner": "adam", "host": "ws1", "versions": [], "oldest": oldest}]}
        return {}

    dialog = LocalFilesDialog(SimpleNamespace(call=call), Background())
    qtbot.addWidget(dialog)
    dialog.load_report()
    assert dialog.report.topLevelItem(0).text(2) == local_time(oldest)
