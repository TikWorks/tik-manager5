"""The version Info view and Continue from This Version (TM5-160)."""

from __future__ import annotations

import json

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QPushButton

from tik_manager5_hub.views import info_dialog as info_module
from tik_manager5_hub.views.works_panel import ITEM_ROLE, WorksPanel


def _actions(menu):
    return {a.text(): a for a in menu.actions() if a.text()}


def _texts(tree, column=0):
    out = []

    def walk(item):
        out.append(item.text(column))
        for i in range(item.childCount()):
            walk(item.child(i))

    for i in range(tree.topLevelItemCount()):
        walk(tree.topLevelItem(i))
    return out


def test_info_shows_every_field_and_copies_json(window, project, monkeypatch):
    root, info = project
    shown = []
    monkeypatch.setattr(info_module.InfoDialog, "exec", lambda self: shown.append(self) or 0)
    window.open_project(str(root))
    window.settle()
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    version = window.works_panel.selected_version()
    window.api.call("notes.add", record_id=version["id"], text="tweaked the arc")
    _actions(window.build_version_menu(version))["Info..."].trigger()
    dialog = shown[-1]
    facts = {k: v.text() for k, v in dialog.fact_labels.items()}
    assert facts["Id"] == version["id"] and facts["Workstation"]
    assert "the writer's clock" in facts["Written"] and "Maya" in facts["Application"]
    fields = _texts(dialog.fields_tree)
    assert {"Envelope", "Body", "Meta", "scene_path", "created_at", "host"} <= set(fields)
    history = [
        dialog.history_tree.topLevelItem(i).text(1)
        for i in range(dialog.history_tree.topLevelItemCount())
    ]
    assert "tweaked the arc" in history
    assert dialog.tabs.tabText(1).startswith("History (")
    dialog.copy_json()
    copied = json.loads(QGuiApplication.clipboard().text())
    assert copied["envelope"]["id"] == version["id"] and copied["body"]["number"]

    # The details panel has the same view.
    window.details.findChild(QPushButton, "version_info").click()
    assert shown[-1].info["envelope"]["id"] == version["id"]

    window.reveal(
        info["hero_model_category_id"], info["hero_model_work_id"], tab=WorksPanel.PUBLISH
    )
    window.settle()
    published = window.works_panel.selected_version()
    _actions(window.build_version_menu(published))["Info..."].trigger()
    links = _texts(shown[-1].links_tree)
    assert "published from" in links


def test_saved_by_shows_the_persons_name():
    """In a studio project authors are person ids; Saved by names the person, as the
    version cards do."""
    from tik_manager5_hub.views.display import set_author_names

    info = {"body": {"author": "01900000-0000-7e9e-8960-d11b09d8df84"}, "written": {}}
    set_author_names({"01900000-0000-7e9e-8960-d11b09d8df84": "Mina Kaya"})
    try:
        assert dict(info_module._facts(info))["Saved by"] == "Mina Kaya"
    finally:
        set_author_names({})
    assert dict(info_module._facts(info))["Saved by"] == "01900000-0000-7e9e-8960-d11b09d8df84"


def test_continue_from_an_old_version(window, project, dialogs):
    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    view = window.works_panel.versions
    versions = [view.item(i).data(ITEM_ROLE) for i in range(view.count())]
    oldest = min(versions, key=lambda v: v["record"]["body"]["number"])
    newest = max(v["record"]["body"]["number"] for v in versions)
    seen = {}

    def look(dialog):
        dialog.recheck()  # as exec does
        seen["plan"] = dialog.plan_text.text()

    dialogs.answers = [{"_before": look}]
    menu = _actions(window.build_version_menu(oldest))
    menu["Continue from This Version..."].trigger()
    window.settle()
    assert f"v{newest + 1:03d}" in seen["plan"]
    made = window.works_panel.selected_version()
    body = made["record"]["body"]
    assert body["number"] == newest + 1 and body["derived_from"] == oldest["id"]
    assert body["notes"] == f"Continued from {oldest['number_text']}"
    assert window.status_text.text().startswith(f"Saved v{newest + 1:03d}")

    dialogs.answers = [None]
    assert window.continue_from(oldest) is None
