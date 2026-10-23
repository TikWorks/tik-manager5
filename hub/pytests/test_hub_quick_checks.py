"""Validate while you work (TM5-108): the fast validators run after each save in the DCC;
the hub shows "1 issue" on the work version and lists it with Fix and Select."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QFrame, QLabel, QPushButton

QUICK = '''
from pathlib import Path

from tik_manager5.plugins import ValidationResult, Validator

RUNTIME = Path(__file__).resolve().parents[2]


class Ngons(Validator):
    """Ngons: polygons with more than four sides."""

    name = "quick_ngons"
    label = "Ngons"
    dcc = "maya"
    fast = True

    def check(self, context):
        if (RUNTIME / "quads").exists():
            return ValidationResult.ok("No ngons.")
        return ValidationResult.failed("2 meshes have ngons.", items=["|body", "|head"])

    def fix(self, context, result):
        (RUNTIME / "quads").write_text("yes")
        return self.check(context)

    def select(self, context, result):
        (RUNTIME / "selected").write_text(" ".join(result.items))
'''


@pytest.fixture
def quick_window(qtbot, settings, fake_maya, project):
    from tik_manager5_hub.api import connect_dcc
    from tik_manager5_hub.main_window import MainWindow

    folder = fake_maya / "plugins" / "maya"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "quick.py").write_text(QUICK)
    api = connect_dcc(str(fake_maya))
    win = MainWindow(api, settings, live_updates=False)
    qtbot.addWidget(win)
    win.resize(1440, 880)
    win.show()
    win.attach_dcc()
    assert win.open_project(str(project[0]))
    win.settle()
    yield win, project[1], fake_maya
    win.background.shutdown()
    api.close_project()


def test_a_save_shows_its_quick_check_issues_with_fix_and_select(quick_window, dialogs, qtbot):
    window, info, runtime = quick_window
    # The Animation category's publish runs it: the quick checks are the fast ones of those.
    window.api.call(
        "settings.set",
        scope="project",
        section="categories",
        key="Animation",
        value={"type": "shot", "validations": ["quick_ngons", "turtle"], "extracts": ["source"]},
    )
    window.reveal(info["anim_category_id"])
    window.settle()
    dialogs.answers = [{"name": "quick", "notes": "Blocking"}]
    window.save_new_work()
    window.settle()
    version = window.works_panel.selected_version()
    assert version["checks"]["issues"] == 1 and not version["checks"]["stale"]
    assert ("1 issue", "warning", "warning_soft") in version["badges"]

    labels = [label.text() for label in window.details.findChildren(QLabel)]
    row = window.details.findChild(QFrame, "notice:issues")
    assert row.text_label.text() == "1 issue"
    assert "2 meshes have ngons. (|body, |head)" in labels
    select = window.details.findChild(QPushButton, "check_select:quick_ngons")
    fix = window.details.findChild(QPushButton, "check_fix:quick_ngons")
    assert select.isEnabled() and fix.isEnabled()  # it is the scene open in Maya

    select.click()
    qtbot.waitUntil(lambda: (runtime / "selected").exists(), timeout=10000)
    assert (runtime / "selected").read_text() == "|body |head"
    fix.click()
    qtbot.waitUntil(lambda: (runtime / "quads").exists(), timeout=10000)
    window.settle()

    dialogs.answers = [{"notes": "Fixed"}]
    window.increment_version()
    window.settle()
    version = window.works_panel.selected_version()
    assert version["number"] == 2 and version["checks"]["issues"] == 0
    assert not any(b[0].endswith(("issue", "issues")) for b in version["badges"])


def test_quick_checks_of_another_work_version_cannot_be_fixed_from_here(window):
    from tik_manager5_hub.views.details_panel import DetailsPanel

    panel = DetailsPanel()
    panel.dcc = {"name": "maya"}
    panel.open_work_version = "other"
    checks = {
        "issues": 1,
        "stale": False,
        "results": [
            {
                "plugin": "ngons",
                "label": "Ngons",
                "state": "warning",
                "message": "1 ngon",
                "fixable": True,
                "selectable": False,
            }
        ],
    }
    version = {"id": "wv", "number_text": "v001", "checks": checks, "record": {}}
    panel.show_work_version({"label": "main", "dcc": "maya"}, version, [])
    fix = panel.findChild(QPushButton, "check_fix:ngons")
    assert fix is not None and not fix.isEnabled()
    assert panel.findChild(QPushButton, "check_select:ngons") is None
