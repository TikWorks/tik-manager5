"""The work version side of the details panel (TM5-181): one Open button with a menu,
notices as rows, notes without headers, nothing said when there is nothing to say."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFrame, QLabel, QPushButton

WORK = {"id": "w1", "label": "model_Model_main", "dcc": "maya"}


def _version(**extra):
    version = {
        "id": "wv1",
        "kind": "work_version",
        "number": 4,
        "number_text": "v004",
        "record": {"body": {"number": 4}, "actor": "arda@ws1"},
        "badges": [],
        "scene_exists": True,
        "abs_path": "/projects/demo/model_Model_main_v004.ma",
        "notes": "",
    }
    version.update(extra)
    return version


@pytest.fixture
def panel(qtbot):
    from tik_manager5_hub.views.details_panel import DetailsPanel

    widget = DetailsPanel()
    qtbot.addWidget(widget)
    widget.resize(420, 820)
    return widget


def _texts(panel) -> list[str]:
    return [label.text() for label in panel.findChildren(QLabel) if label.isVisibleTo(panel)]


def test_work_version_has_one_open_button_with_menu(panel):
    panel.show_work_version(WORK, _version(), [])
    assert panel.findChild(QPushButton, "open_version").text() == "Open in Maya"
    menu = panel.findChild(QPushButton, "open_more").menu()
    entries = [a.text() for a in menu.actions() if not a.isSeparator()]
    assert entries == ["Open folder", "Copy path", "Publish Snapshot...", "Send to Review"]
    assert panel.findChild(QAction, "publish_snapshot") is not None
    for gone in ("work_version_import", "work_version_reference", "publish_snapshot"):
        assert panel.findChild(QPushButton, gone) is None


def test_open_folder_and_snapshot_come_from_the_menu(panel):
    revealed, snapped = [], []
    panel.reveal_requested.connect(revealed.append)
    panel.snapshot_requested.connect(snapped.append)
    panel.show_work_version(WORK, _version(), [])
    actions = {a.text(): a for a in panel.findChild(QPushButton, "open_more").menu().actions()}
    actions["Open folder"].trigger()
    actions["Publish Snapshot..."].trigger()
    assert revealed == ["/projects/demo/model_Model_main_v004.ma"]
    assert snapped[0]["id"] == "wv1"


def test_clean_work_version_shows_no_empty_sections(panel):
    panel.show_work_version(WORK, _version(), [])
    texts = _texts(panel)
    for gone in (
        "NOTES",
        "No notes.",
        "WHO HAS THIS OPEN",
        "Nobody right now",
        "SCENE FILE",
        "INPUTS",
        "Nothing recorded.",
    ):
        assert gone not in texts
    assert panel.findChild(QPushButton, "edit_notes") is not None
    assert panel.findChild(QPushButton, "dependencies") is None


def test_presence_shows_as_a_notice_row(panel):
    person = {"name": "Dave King", "user": "dave", "host": "ws7", "dcc": "maya"}
    panel.show_work_version(WORK, _version(), [person])
    row = panel.findChild(QFrame, "notice:presence")
    assert row.text_label.text() == "Dave King has this open in Maya"
    assert panel.notices.indexOf(row) >= 0


def test_issues_show_as_a_notice_row_with_fix_and_select(panel):
    checks = {
        "results": [
            {
                "plugin": "ngons",
                "label": "Ngons",
                "state": "failed",
                "fixable": True,
                "selectable": True,
                "message": "2 meshes",
            }
        ]
    }
    panel.show_work_version(WORK, _version(checks=checks), [])
    row = panel.findChild(QFrame, "notice:issues")
    assert row.property("role") == "notice-warning"
    assert row.text_label.text() == "1 issue"
    assert row.findChild(QPushButton, "check_fix:ngons") is not None
    assert row.findChild(QPushButton, "check_select:ngons") is not None


def test_missing_scene_shows_a_danger_row(panel):
    panel.show_work_version(WORK, _version(scene_exists=False), [])
    row = panel.findChild(QFrame, "notice:missing")
    assert row.property("role") == "notice-danger"
    assert not panel.findChild(QPushButton, "open_version").isEnabled()


def test_notes_show_as_text_with_a_pencil(panel):
    edited = []
    panel.edit_notes_requested.connect(edited.append)
    panel.show_work_version(WORK, _version(notes="Topology pass"), [])
    assert "Topology pass" in _texts(panel)
    panel.findChild(QPushButton, "edit_notes").click()
    assert edited[0]["id"] == "wv1"


def test_inputs_show_as_one_link(panel):
    asked = []
    panel.dependencies_requested.connect(asked.append)
    inputs = [{"label": "rig_main", "number": 3}, {"label": "textures", "number": 12}]
    panel.show_work_version(WORK, _version(inputs=inputs), [])
    link = panel.findChild(QPushButton, "dependencies")
    assert link.text() == "Uses 2 publishes"
    link.click()
    assert asked[0]["id"] == "wv1"


def test_preview_plays_from_the_thumbnail(panel):
    played = []
    panel.view_requested.connect(played.append)
    panel.show_work_version(WORK, _version(preview_media="/p/v004.mp4"), [])
    play = panel.findChild(QPushButton, "play_preview")
    assert play.parent() is panel._preview_label
    play.click()
    assert played == ["/p/v004.mp4"]


def test_where_it_came_from_moves_to_the_info_dialog():
    from tik_manager5_hub.views import info_dialog
    from tik_manager5_hub.views.details_panel import delivery_text

    body = {"delivery": {"vendor": "ACME Scans", "source_path": "/in/SH010_plate"}}
    came = delivery_text(body)
    assert dict(info_dialog._facts({"body": body}, came_from=came))["Came from"] == (
        "Delivered by ACME Scans: SH010_plate"
    )


def test_unchecked_scene_is_not_called_missing(panel):
    panel.show_work_version(WORK, _version(scene_exists=None), [])
    assert panel.findChild(QFrame, "notice:missing") is None


def test_folded_issues_reopen_when_the_version_is_selected_again(panel):
    checks = {"results": [{"plugin": "ngons", "label": "Ngons", "state": "failed"}]}
    panel.show_work_version(WORK, _version(checks=checks), [])
    row = panel.findChild(QFrame, "notice:issues")
    row.findChild(QPushButton).click()  # the chevron folds it
    panel.show_work_version(WORK, _version(id="wv2"), [])
    panel.show_work_version(WORK, _version(checks=checks), [])
    listing = panel.findChild(QFrame, "notice:issues").extra.itemAt(0).widget()
    assert not listing.isHidden()
