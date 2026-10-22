"""The details panel's building blocks (TM5-181): notice rows, folds, the element pop-up,
the split button."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QPushButton

from tik_manager5_hub.views import details_parts as parts


def test_fold_section_remembers_state_by_key(qtbot):
    parts.FOLDS.clear()
    fold = parts.FoldSection("validations", "Validations", [("6 passed", "live")], opened=False)
    qtbot.addWidget(fold)
    assert not fold.is_open() and fold.content.isHidden()
    fold.findChild(QPushButton, "fold:validations").click()
    assert fold.is_open() and not fold.content.isHidden()
    assert parts.FOLDS["validations"] is True
    assert fold.summary_text() == "6 passed"


def test_fold_section_summary_can_change(qtbot):
    fold = parts.FoldSection("dependencies", "Dependencies", [("uses 2", "muted")], opened=False)
    qtbot.addWidget(fold)
    fold.set_summary([("uses 2", "muted"), ("used by 3", "muted")])
    assert fold.summary_text() == "uses 2 · used by 3"


def test_notice_row_tone_sets_role(qtbot):
    row = parts.NoticeRow("2 issues", tone="warning")
    qtbot.addWidget(row)
    assert row.property("role") == "notice-warning"
    assert row.text_label.text() == "2 issues"


def test_element_info_shows_missing_and_disables_view(qtbot):
    info = parts.ElementInfo(
        {
            "role": "cache",
            "path": "hero.abc",
            "abs_path": "/p/hero.abc",
            "size": 14000,
            "exists": False,
        }
    )
    qtbot.addWidget(info)
    texts = [label.text() for label in info.findChildren(QLabel)]
    assert "Missing on disk." in texts
    assert not info.findChild(QPushButton, "element_view").isEnabled()
    assert info.findChild(QPushButton, "element_copy").isEnabled()


def test_element_info_emits_view_and_reveal(qtbot):
    info = parts.ElementInfo({"role": "cache", "path": "hero.abc", "abs_path": "/p/hero.abc"})
    qtbot.addWidget(info)
    with qtbot.waitSignal(info.view) as seen:
        info.findChild(QPushButton, "element_view").click()
    assert seen.args == ["/p/hero.abc"]
    with qtbot.waitSignal(info.reveal) as seen:
        info.findChild(QPushButton, "element_folder").click()
    assert seen.args == ["/p/hero.abc"]


def test_split_button_menu_lists_actions(qtbot):
    hits = []
    main, more = parts.split_button(
        "Open in Maya",
        "primary",
        [("Open folder", lambda: hits.append("folder"), True), None, ("Copy path", None, False)],
    )
    qtbot.addWidget(main)
    qtbot.addWidget(more)
    actions = more.menu().actions()
    assert [a.text() for a in actions if not a.isSeparator()] == ["Open folder", "Copy path"]
    assert actions[1].isSeparator() and not actions[2].isEnabled()
    actions[0].trigger()
    assert hits == ["folder"]
    assert main.text() == "Open in Maya" and main.property("role") == "primary"
