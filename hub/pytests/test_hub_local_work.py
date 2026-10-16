"""What the hub shows of local work (TM5-135): badges, counts, Send, Ask to Send, Lost."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QFrame, QPushButton

from tik_manager5.engine import Engine, Principal
from tik_manager5_hub.local_work import LegendDialog

ANIL = Principal("anil", "Anil Demir", "user")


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
    anil = Engine.open(root, ANIL, host="ws-anil", local_files=tmp_path / "anil-cache")
    from tests.engine.conftest import FakeSceneHandler

    theirs = anil.new_work_version(info["anim_work_id"], FakeSceneHandler(content="anil"))
    anil.local.hub_heartbeat()
    window.reload()
    window.settle()
    return {"window": window, "info": info, "mine": mine, "theirs": theirs, "anil": anil}


def test_badges_counts_and_the_newest_reachable(local):
    window, info, theirs = local["window"], local["info"], local["theirs"]
    assert local["mine"]["body"]["storage"] == "local"
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    rows = _rows(window.works_panel.versions)
    newest = rows[0]
    assert newest["id"] == theirs.id
    assert ("On ws-anil (not sent)", "warning", "warning_soft") in newest["badges"]
    assert "anil's hub is open on ws-anil now" in newest["tooltip"]
    # Open starts from the newest version this machine can open.
    selected = window.works_panel.selected_version()
    assert selected["number"] == theirs.body["number"] - 1
    assert selected["newer_elsewhere"] == [f"v{theirs.body['number']:03d}"]
    assert "is the newest you can open" in window.status_text.text()
    # Counts: the tree, the work rows, Send All, the Not sent filter.
    counts = window.local_overview["counts"]
    assert counts[info["anim_work_id"]] == 1
    node = window.tree_panel.nodes[info["anim_task_id"]]
    assert node["unsent"] == 2  # anil's and mine, both under the anim task
    works = {w["id"]: w for w in _rows(window.works_panel.works)}
    assert works[info["anim_work_id"]]["unsent"] == 1
    assert window.send_all_button.text() == "Send All (1)" and window.send_all_button.isVisible()
    window.unsent_chip.setChecked(True)
    shown = {w["id"] for w in _rows(window.works_panel.works)}
    assert info["anim_work_id"] in shown and info["layout_work_id"] not in shown
    window.unsent_chip.setChecked(False)
    window.settle()


def test_a_teammates_unsent_version_cannot_be_opened_and_can_be_asked_for(local, dialogs):
    window, info, theirs = local["window"], local["info"], local["theirs"]
    window.reveal(info["anim_category_id"], info["anim_work_id"], theirs.id)
    window.settle()
    card = window.details.findChild(QFrame, "local_state")
    assert card is not None
    reason = card.findChild(type(card.children()[1]), "local_reason").text()
    assert "ws-anil" in reason and "not sent" in reason
    open_button = next(
        b for b in window.details.findChildren(QPushButton) if b.text().startswith("Open in")
    )
    assert not open_button.isEnabled() and "ws-anil" in open_button.toolTip()
    menu = window.build_version_menu(window.works_panel.selected_version())
    texts = {a.text(): a for a in menu.actions()}
    assert not texts["Open in Maya"].isEnabled()
    assert "Ask to Send..." in texts and "ws-anil is gone..." in texts
    window.open_version(window.works_panel.selected_version())
    assert "ws-anil" in window.status_text.text()
    dialogs.answers = [{"note": "for lighting"}]
    window.findChild(QPushButton, "local:ask").click()
    window.settle()
    asked = local["anil"].sync_requests("anil")
    assert [(r["record_id"], r["note"]) for r in asked] == [(theirs.id, "for lighting")]


def test_the_owner_sees_the_request_and_sends(local):
    window, mine = local["window"], local["mine"]
    local["anil"].request_send(mine["id"], "need it")
    window.reload()
    window.settle()
    assert window.requests_banner.isVisible()
    text = window.requests_banner.findChildren(type(window.status_text))[0].text()
    assert text.startswith("anil asked for") and "v001" in text and "need it" in text
    window.requests_banner.findChild(QPushButton, f"send_request:{mine['id']}").click()
    window.settle()
    window.settle()
    assert "Sent v001 to the studio." in window.status_text.text()
    assert not window.requests_banner.isVisible()
    assert window.api.call("local.locate", record_id=mine["id"])["where"] == "origin"
    assert not window.send_all_button.isVisible()


def test_send_all_and_mark_a_dead_machine_lost(local, dialogs):
    window, info, theirs = local["window"], local["info"], local["theirs"]
    window.send_all_button.click()
    window.settle()
    window.settle()
    assert window.api.call("local.locate", record_id=local["mine"]["id"])["where"] == "origin"
    window.reveal(info["anim_category_id"], info["anim_work_id"], theirs.id)
    window.settle()
    dialogs.answers = [{"reason": "disk died"}]
    window.mark_host_lost("ws-anil")
    window.settle()
    window.reveal(info["anim_category_id"], info["anim_work_id"], theirs.id)
    window.settle()
    row = next(v for v in _rows(window.works_panel.versions) if v["id"] == theirs.id)
    assert ("Lost", "danger", "danger_soft") in row["badges"]


def test_legend(qtbot, local):
    dialog = LegendDialog(local["window"])
    qtbot.addWidget(dialog)
    texts = [label.text() for label in dialog.findChildren(type(local["window"].status_text))]
    for badge in ("At studio", "Local (not sent)", "Changed since sent", "Not here yet", "Lost"):
        assert badge in texts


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
    assert "anil on ws-anil" in owners
