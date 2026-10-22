"""The details panel inside the hub (TM5-181): "used by" arrives off the UI thread,
Promote asks first, local work shows as a notice row."""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QPushButton

from tik_manager5_hub.views import details_parts as parts
from tik_manager5_hub.views.works_panel import WorksPanel


def _hero_publish(window, project):
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(
        info["hero_model_category_id"], info["hero_model_work_id"], tab=WorksPanel.PUBLISH
    )
    window.settle()
    return window.works_panel.selected_version()


def test_used_by_arrives_for_the_shown_publish(window, project):
    version = _hero_publish(window, project)
    down = window.api.call(
        "publish_versions.dependencies", record_id=version["id"], direction="down", depth=1
    )
    count = len(down["root"]["children"])
    assert count >= 1
    fold = window.details.findChild(parts.FoldSection, "dependencies")
    assert fold.summary_text().endswith(f"used by {count}"), fold.summary_text()


def test_promote_asks_first(window, project, dialogs):
    version = _hero_publish(window, project)
    assert not version.get("is_promoted")
    dialogs.answers = [None]
    window.details.findChild(QPushButton, "promote").click()
    window.settle()
    assert dialogs.seen[-1].windowTitle() == "Promote"
    assert not window.works_panel.selected_version().get("is_promoted")
    dialogs.answers = [{}]
    window.details.findChild(QPushButton, "promote").click()
    window.settle()
    assert window.works_panel.selected_version().get("is_promoted")
    assert window.details.findChild(QFrame, "local_state") is None
