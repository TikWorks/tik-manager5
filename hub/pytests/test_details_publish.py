"""The publish version side of the details panel (TM5-181): Promote and Open ▾ on top,
one card per element with its ingest controls and an ``i`` pop-up, and validations and
dependencies folded away."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QComboBox, QLabel, QPushButton

from tik_manager5_hub.views import details_parts as parts

WORK = {"id": "w1", "label": "model_Model_main", "dcc": "maya"}
MAYA = {"name": "maya", "formats": ["ma", "mb"]}
INGESTORS = [
    {"name": "alembic", "label": "Alembic", "roles": ["cache"], "modes": ["import", "reference"]},
    {"name": "maya_scene", "label": "Maya Scene", "roles": ["scene"], "modes": ["import"]},
]


def _version(**extra):
    version = {
        "id": "pv1",
        "kind": "publish_version",
        "number": 3,
        "number_text": "v003",
        "record": {"body": {"number": 3, "validations": []}, "actor": "arda@ws1"},
        "badges": [],
        "folder": "/p/publish/v003",
        "notes": "",
        "elements": [
            {
                "role": "cache",
                "path": "hero.abc",
                "abs_path": "/p/publish/v003/hero.abc",
                "size": 14000,
                "extractor": "alembic",
            },
            {"role": "scene", "path": "hero.ma", "abs_path": "/p/publish/v003/hero.ma"},
        ],
    }
    version.update(extra)
    return version


@pytest.fixture
def panel(qtbot):
    from tik_manager5_hub.views.details_panel import DetailsPanel

    parts.FOLDS.clear()
    widget = DetailsPanel()
    qtbot.addWidget(widget)
    widget.resize(420, 820)
    return widget


@pytest.fixture
def attached(panel):
    panel.dcc, panel.ingestors = dict(MAYA), list(INGESTORS)
    return panel


def _texts(panel) -> list[str]:
    return [label.text() for label in panel.findChildren(QLabel) if label.isVisibleTo(panel)]


def test_publish_version_promote_and_open_menu(attached):
    promoted = []
    attached.promote_requested.connect(promoted.append)
    attached.show_publish_version(WORK, _version())
    promote = attached.findChild(QPushButton, "promote")
    assert promote.text() == "Promote"
    promote.click()
    assert promoted[0]["id"] == "pv1"
    menu = attached.findChild(QPushButton, "open_publish").menu()
    entries = [a.text() for a in menu.actions() if not a.isSeparator()]
    assert entries == ["Open Read-only", "Create Work From...", "Send to Review"]
    for gone in ("work_from_publish", "open_read_only", "copy_element_path"):
        assert attached.findChild(QPushButton, gone) is None
    assert "Make v003 live" not in [b.text() for b in attached.findChildren(QPushButton)]


def test_open_menu_emits_read_only_and_create_work(attached):
    seen = []
    attached.read_only_requested.connect(lambda v: seen.append("read"))
    attached.work_from_publish_requested.connect(lambda v: seen.append("work"))
    attached.show_publish_version(WORK, _version())
    for action in attached.findChild(QPushButton, "open_publish").menu().actions():
        action.trigger()
    assert seen == ["read", "work"]


def test_promoted_version_shows_a_mark(attached):
    attached.show_publish_version(WORK, _version(is_promoted=True))
    assert attached.findChild(QPushButton, "promote") is None
    assert attached.findChild(QLabel, "promoted_mark").text() == "Promoted"


def test_element_card_keeps_ingest_controls_and_info(attached, qtbot):
    asked = []
    attached.ingest_requested.connect(lambda *a: asked.append(a[2:4]))
    attached.show_publish_version(WORK, _version())
    assert attached.findChild(QComboBox, "ingest_with:cache") is not None
    reference = attached.findChild(QPushButton, "reference:cache")
    assert reference.property("role") == "primary-publish"
    reference.click()
    assert asked == [("alembic", "reference")]
    assert attached.findChild(QPushButton, "import:cache").isEnabled()
    attached.findChild(QPushButton, "element_info:cache").click()
    info = attached.findChild(parts.ElementInfo)
    assert info is not None and info.isVisible()
    info.close()


def test_element_info_view_and_folder(attached):
    viewed, revealed = [], []
    attached.view_requested.connect(viewed.append)
    attached.reveal_requested.connect(revealed.append)
    attached.show_publish_version(WORK, _version())
    attached.findChild(QPushButton, "element_info:cache").click()
    info = attached.findChild(parts.ElementInfo)
    info.findChild(QPushButton, "element_view").click()
    attached.findChild(QPushButton, "element_info:cache").click()
    attached.findChildren(parts.ElementInfo)[-1].findChild(QPushButton, "element_folder").click()
    assert viewed == ["/p/publish/v003/hero.abc"]
    assert revealed == ["/p/publish/v003/hero.abc"]


def test_publish_cards_without_dcc_show_header_only(panel):
    panel.show_publish_version(WORK, _version())
    assert panel.findChild(QComboBox, "ingest_with:cache") is None
    assert panel.findChild(QPushButton, "reference:cache") is None
    assert panel.findChild(QPushButton, "element_info:cache") is not None
    assert panel.findChild(QPushButton, "open_publish") is None
    assert panel.findChild(QPushButton, "promote") is not None


def test_deleted_publish_version_disables_promote_open_and_ingest(attached):
    attached.show_publish_version(WORK, _version(deleted=True))
    assert not attached.findChild(QPushButton, "promote").isEnabled()
    assert not attached.findChild(QPushButton, "open_publish").isEnabled()
    assert not attached.findChild(QPushButton, "reference:cache").isEnabled()
    assert not attached.findChild(QPushButton, "import:cache").isEnabled()


def test_long_element_name_does_not_widen_panel(attached):
    long = "hero_" + "x" * 300 + ".abc"
    version = _version()
    version["elements"][0].update(path=long, abs_path="/p/" + long)
    attached.show_publish_version(WORK, version)
    assert _min_width(attached) <= 280


def test_validations_fold_summary_and_auto_open(attached):
    checks = [
        {"plugin": "a", "label": "Ngons", "state": "ok"},
        {"plugin": "b", "label": "Names", "state": "ok", "fixed": True},
        {"plugin": "c", "label": "UVs", "state": "failed", "ignored": True, "reason": "wip"},
    ]
    version = _version(record={"body": {"number": 3, "validations": checks}})
    attached.show_publish_version(WORK, version)
    fold = attached.findChild(parts.FoldSection, "validations")
    assert fold.summary_text() == "2 passed · 1 ignored"
    assert fold.is_open()
    texts = _texts(attached)
    assert "after Fix" in texts and "ignored: wip" in texts


def test_closed_validations_stay_closed_on_refresh_of_same_version(attached):
    checks = [{"plugin": "c", "label": "UVs", "state": "failed"}]
    version = _version(record={"body": {"number": 3, "validations": checks}})
    attached.show_publish_version(WORK, version)
    attached.findChild(QPushButton, "fold:validations").click()
    attached.show_publish_version(WORK, version)
    assert not attached.findChild(parts.FoldSection, "validations").is_open()
    attached.show_publish_version(WORK, _version(id="pv2", record=version["record"]))
    assert attached.findChild(parts.FoldSection, "validations").is_open()


def test_clean_validations_stay_folded(attached):
    checks = [{"plugin": "a", "label": "Ngons", "state": "ok"}]
    attached.show_publish_version(
        WORK, _version(record={"body": {"number": 3, "validations": checks}})
    )
    fold = attached.findChild(parts.FoldSection, "validations")
    assert fold.summary_text() == "1 passed" and not fold.is_open()


def test_no_validators_reads_so(attached):
    attached.show_publish_version(WORK, _version())
    assert attached.findChild(parts.FoldSection, "validations").summary_text() == (
        "No validators ran"
    )


def test_meta_line_says_which_work_version_it_came_from(attached):
    attached.show_publish_version(WORK, _version(source_text="Work version v007"))
    assert any(t.endswith("from work v007") for t in _texts(attached))


def test_publish_preview_plays_from_the_thumbnail(attached):
    played = []
    attached.view_requested.connect(played.append)
    version = _version()
    version["elements"].append(
        {"role": "review", "path": "v003.mp4", "abs_path": "/p/v003.mp4", "preview": True}
    )
    attached.show_publish_version(WORK, version)
    attached.findChild(QPushButton, "play_preview").click()
    assert played == ["/p/v003.mp4"]


def test_no_open_snapshot_action_on_publish(attached):
    attached.show_publish_version(WORK, _version())
    assert attached.findChild(QAction, "publish_snapshot") is None


def test_promote_refused_by_access_is_off_with_the_reason(attached):
    attached.show_publish_version(WORK, _version(promote_refused="Promote needs Lead."))
    promote = attached.findChild(QPushButton, "promote")
    assert not promote.isEnabled() and promote.toolTip() == "Promote needs Lead."


def test_late_promote_gate_for_another_version_is_ignored(attached):
    attached.show_publish_version(WORK, _version())
    attached.gate_promote("pv-other", "Promote needs Lead.")
    assert attached.findChild(QPushButton, "promote").isEnabled()
    attached.gate_promote("pv1", "Promote needs Lead.")
    assert not attached.findChild(QPushButton, "promote").isEnabled()


USED_BY = {
    "root": {
        "children": [
            {
                "work_name": "anim_Animation_main",
                "path": "Shots/SH010",
                "work_version": {"number": 4, "uses_number": 3},
                "publish_version": None,
            }
        ]
    },
    "hidden": 0,
}


def test_dependencies_fold_lists_uses_and_used_by(attached):
    inputs = [{"label": "rig_main", "number": 3, "in_scene": False}]
    attached.show_publish_version(WORK, _version(inputs=inputs))
    fold = attached.findChild(parts.FoldSection, "dependencies")
    assert fold.summary_text() == "uses 1 · used by …"
    attached.set_used_by("pv1", USED_BY)
    assert fold.summary_text() == "uses 1 · used by 1"
    assert attached.used_by_count == 1
    fold.set_open(True)
    texts = _texts(attached)
    assert "Used by" in texts and "anim_Animation_main uses v003" in texts
    assert "rig_main v003  (not in scene)" in texts


def test_late_used_by_for_other_version_is_ignored(attached):
    attached.show_publish_version(WORK, _version())
    attached.set_used_by("pv-other", USED_BY)
    fold = attached.findChild(parts.FoldSection, "dependencies")
    assert fold.summary_text() == "uses 0 · used by …"
    assert attached.used_by_count is None


def test_used_by_that_failed_says_so(attached):
    attached.show_publish_version(WORK, _version())
    attached.set_used_by("pv1", None)
    fold = attached.findChild(parts.FoldSection, "dependencies")
    assert fold.summary_text() == "uses 0 · used by ?"


def test_local_notice_goes_in_the_notices_and_disables_open(attached):
    from PySide6.QtWidgets import QFrame

    attached.show_publish_version(WORK, _version())
    card = QFrame()
    card.setObjectName("local_state")
    attached.notices.addWidget(card)
    attached.disable_unreachable("Only on ws-adam")
    for name in ("reference:cache", "import:cache"):
        button = attached.findChild(QPushButton, name)
        assert not button.isEnabled() and button.toolTip() == "Only on ws-adam"
    menu = attached.findChild(QPushButton, "open_publish").menu()
    enabled = [a.text() for a in menu.actions() if a.isEnabled() and not a.isSeparator()]
    assert enabled == ["Send to Review"]  # it reads the records, not this version's file


def _min_width(panel):
    from PySide6.QtWidgets import QApplication

    panel.resize(280, 820)
    panel.show()
    QApplication.processEvents()
    return panel.content.minimumSizeHint().width()


def test_long_ignore_reason_does_not_widen_panel(attached):
    reason = "client approved the overlapping UVs for this delivery, see ticket 4411"
    checks = [{"plugin": "c", "label": "UVs", "state": "failed", "ignored": True, "reason": reason}]
    attached.show_publish_version(
        WORK, _version(record={"body": {"number": 3, "validations": checks}})
    )
    assert _min_width(attached) <= 280


def test_bundle_element_row_fits_the_narrow_panel(attached):
    version = _version()
    version["elements"][0].update(bundled=True, pieces={"a": {}, "b": {}, "c": {}})
    attached.show_publish_version(WORK, version)
    assert _min_width(attached) <= 280


def test_folded_validations_reopen_when_the_version_is_selected_again(attached):
    checks = [{"plugin": "c", "label": "UVs", "state": "failed"}]
    version = _version(record={"body": {"number": 3, "validations": checks}})
    attached.show_publish_version(WORK, version)
    attached.findChild(QPushButton, "fold:validations").click()
    attached.show_publish_version(WORK, _version(id="pv2"))
    attached.show_publish_version(WORK, version)
    assert attached.findChild(parts.FoldSection, "validations").is_open()


def test_redraw_of_the_same_version_keeps_the_scroll_place(attached, qtbot):
    from PySide6.QtWidgets import QApplication

    attached.resize(420, 300)
    attached.show()
    attached.show_publish_version(WORK, _version())
    QApplication.processEvents()
    bar = attached.scroll.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 0, timeout=1000)
    bar.setValue(bar.maximum())
    kept = bar.value()
    assert kept > 0
    attached.show_publish_version(WORK, _version())
    qtbot.waitUntil(lambda: bar.value() == kept, timeout=1000)
    attached.show_publish_version(WORK, _version(id="pv2"))
    qtbot.waitUntil(lambda: bar.value() == 0, timeout=1000)


def test_publish_open_button_shows_its_own_arrow(attached):
    attached.show_publish_version(WORK, _version())
    opener = attached.findChild(QPushButton, "open_publish")
    assert opener.property("role") == "small-menu" and not opener.icon().isNull()


def test_rig_scene_offers_reference_and_import_with_the_scene_ingestor(panel, qtbot):
    """A Trigger rig publish: its ``rig`` element is a Maya scene, so Maya's source
    ingestor (written for ``source``) still references or imports it, as in TM4."""
    panel.dcc = dict(MAYA)
    panel.ingestors = [
        {
            "name": "source",
            "label": "Ingest Source Scene",
            "roles": ["source"],
            "extensions": [".ma", ".mb"],
            "modes": ["import", "reference"],
        }
    ]
    rig = {"role": "rig", "path": "hero_rig_v003.mb", "abs_path": "/p/publish/v003/rig.mb"}
    asked = []
    panel.ingest_requested.connect(lambda *a: asked.append(a[2:4]))
    panel.show_publish_version(WORK, _version(elements=[rig]))
    reference = panel.findChild(QPushButton, "reference:rig")
    assert reference is not None and reference.isEnabled()
    assert panel.findChild(QPushButton, "import:rig").isEnabled()
    reference.click()
    assert asked == [("source", "reference")]
