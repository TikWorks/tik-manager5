"""Open folder, Copy path, Copy id and Copy link everywhere (TM5-159)."""

from __future__ import annotations

import os

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QPushButton

from tik_manager5_hub import locate as locate_module
from tik_manager5_hub.views.details_parts import ElementInfo
from tik_manager5_hub.views.works_panel import WorksPanel


def _actions(menu):
    return {a.text(): a for a in menu.actions() if a.text()}


def _copy(menu):
    copy = next(a.menu() for a in menu.actions() if a.text() == "Copy")
    return _actions(copy)


def _hero_model(window):
    return next(
        n
        for n in window.nodes
        if n["kind"] == "task"
        and n["label"] == "model"
        and window.breadcrumb(n["id"]).startswith("Assets / Hero")
    )


def test_every_tree_node_opens_and_copies_its_folder(window, project, monkeypatch):
    root, _info = project
    opened = []
    monkeypatch.setattr(locate_module, "reveal", opened.append)
    window.open_project(str(root))
    window.settle()
    task = _hero_model(window)
    panel = window.tree_panel
    menu = panel.build_menu(task)
    _actions(menu)["Open folder"].trigger()
    assert os.path.normcase(opened[-1]) == os.path.normcase(str(root / "Assets" / "Hero" / "model"))
    copy = _copy(menu)
    assert "File path" not in copy  # a task has no file of its own
    copy["Folder path"].trigger()
    assert QGuiApplication.clipboard().text() == opened[-1]
    copy["Path in the project"].trigger()
    assert QGuiApplication.clipboard().text() == "Assets/Hero/model"
    copy["Id"].trigger()
    assert QGuiApplication.clipboard().text() == task["id"]
    copy["tik:// link"].trigger()
    link = QGuiApplication.clipboard().text()
    assert link.startswith("tik://") and link.endswith("/" + task["id"])
    assert window.status_text.text() == f"Copied {link}"

    category = next(
        n for n in window.nodes if n["kind"] == "category" and n["parent_id"] == task["id"]
    )
    _actions(panel.build_menu(category))["Open folder"].trigger()
    assert opened[-1].replace("\\", "/").endswith("Assets/Hero/model/" + category["label"])
    _actions(panel.build_menu(None))["Open folder"].trigger()  # the empty space: the project
    assert os.path.normcase(opened[-1]) == os.path.normcase(str(root))


def test_a_renamed_subproject_still_opens_its_real_folder(window, project, monkeypatch, dialogs):
    root, _info = project
    opened = []
    monkeypatch.setattr(locate_module, "reveal", opened.append)
    window.open_project(str(root))
    window.settle()
    hero = next(n for n in window.nodes if n["kind"] == "subproject" and n["label"] == "Hero")
    window.api.call("structure.rename", record_id=hero["id"], label="Heroine")
    window.reload()
    window.settle()
    node = next(n for n in window.nodes if n["id"] == hero["id"])
    assert node["label"] == "Heroine"
    _actions(window.tree_panel.build_menu(node))["Open folder"].trigger()
    assert opened[-1].replace("\\", "/").endswith("Assets/Hero")


def test_works_and_versions_open_and_copy(window, project, monkeypatch):
    root, info = project
    opened = []
    monkeypatch.setattr(locate_module, "reveal", opened.append)
    window.open_project(str(root))
    window.settle()
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    work = window.works_panel.selected_work()
    menu = window.build_work_menu(work)
    _actions(menu)["Open folder"].trigger()
    assert os.path.isdir(opened[-1]) and os.path.basename(opened[-1]) == info["anim_work_name"]
    version = window.works_panel.selected_version()
    copy = _copy(window.build_version_menu(version))
    copy["File path"].trigger()
    assert os.path.normcase(QGuiApplication.clipboard().text()) == os.path.normcase(
        version["abs_path"]
    )

    window.reveal(
        info["hero_model_category_id"], info["hero_model_work_id"], tab=WorksPanel.PUBLISH
    )
    window.settle()
    published = window.works_panel.selected_version()
    menu = window.build_version_menu(published)
    copy = _copy(menu)
    assert "File path" not in copy
    element = published["elements"][0]
    copy[f"Element path: {element['role']}"].trigger()
    assert QGuiApplication.clipboard().text() == element["abs_path"]
    _actions(menu)["Open folder"].trigger()
    assert os.path.normcase(opened[-1]) == os.path.normcase(os.path.dirname(element["abs_path"]))

    window.details.findChild(QPushButton, f"element_info:{element['role']}").click()
    button = window.details.findChild(ElementInfo).findChild(QPushButton, "element_copy")
    assert button is not None and button.isEnabled()
    QGuiApplication.clipboard().setText("")
    button.click()
    assert QGuiApplication.clipboard().text() == element["abs_path"]


def test_a_missing_folder_says_so_and_opens_the_nearest(window, project, monkeypatch):
    root, info = project
    opened = []
    monkeypatch.setattr(locate_module, "reveal", opened.append)
    window.open_project(str(root))
    window.settle()
    root_id = window.tree_panel.root_node()["id"]
    created = window.api.call(
        "create.subproject", parent_id=root_id, name="Empty", subproject_type="asset"
    )
    window.locate(created["id"], "open")
    assert "is not on disk yet" in window.status_text.text()
    assert opened[-1].replace("\\", "/").endswith("/Empty")
