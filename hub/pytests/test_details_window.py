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


def test_a_redraw_does_not_ask_the_engine_again(window, project, monkeypatch):
    """Source, Promote and used-by answers are kept by version id (a row's data is a
    fresh copy each read), so redraws ask nothing until the versions are read again."""
    root, info = project
    window.open_project(str(root))
    window.settle()
    calls = []
    real = window.api.call

    def counting(method, **params):
        # To review asks access.can too, after each read of the tree: only Promote's count.
        checks = [check["action"] for check in params.get("checks", ())]
        if checks in ([], ["promote_publish_version"]):
            calls.append(method)
        return real(method, **params)

    monkeypatch.setattr(window.api, "call", counting)
    version = _hero_publish(window, project)
    assert version.get("source_id") and not version.get("is_promoted")
    asked = ("publish_versions.dependencies", "access.can", "records.get")

    def counts():
        return [calls.count(m) for m in asked]

    first = counts()
    assert first == [1, 1, 1], first
    window.reload_views_only()
    window.reload_views_only()
    window.settle()
    assert counts() == first
    assert any("from work v" in t for t in _labels(window.details))
    fold = window.details.findChild(parts.FoldSection, "dependencies")
    assert "used by" in fold.summary_text()
    window.on_work_selected(window.works_panel.selected_work(), select_version=version["id"])
    window.settle()
    assert counts() == [n + 1 for n in first]


def _labels(panel) -> list[str]:
    from PySide6.QtWidgets import QLabel

    return [label.text() for label in panel.findChildren(QLabel) if label.isVisibleTo(panel)]
