"""Work from Template in the hub (TM5-149)."""

from __future__ import annotations

import json

from PySide6.QtWidgets import QLabel


def _actions(menu):
    return {a.text(): a for a in menu.actions() if a.text()}


def test_new_work_from_a_scene_template(window, project, dialogs, tmp_path, monkeypatch):
    root, info = project
    user = tmp_path / "my_scenes"
    monkeypatch.setenv("TIK_SCENE_TEMPLATES", str(user))
    window.open_project(str(root))
    window.settle()
    window.reveal(info["anim_category_id"])
    window.settle()

    dialogs.answers = [{}]
    assert window.work_from_template() is None
    texts = [label.text() for label in dialogs.seen[-1].findChildren(QLabel)]
    assert any(str(user) in text for text in texts)  # says where to put them

    scenes = root / ".tik" / "templates" / "scenes"
    scenes.mkdir(parents=True)
    (scenes / "anim_rig.ma").write_text("rig")
    (scenes / "anim_rig.ma.template.json").write_text(
        json.dumps({"label": "Animation rig", "description": "Cameras and the set"})
    )
    user.mkdir()
    (user / "comp.nk").write_text("comp")
    menu = _actions(_actions(window.build_works_menu())["New Work"].menu())
    assert menu["from Template..."].isEnabled()
    assert not menu["from Selection..."].isEnabled()  # no DCC attached
    dialogs.answers = [{"template": "project:anim_rig.ma", "name": "rigged"}]
    result = window.work_from_template()
    asked = dialogs.seen[-1]
    assert asked.fields["about"].text().startswith("Cameras and the set\nFrom ")
    assert asked.fields["template"].count() == 2  # no DCC attached: every template
    assert result["created"] and result["work"]["body"]["name"] == "anim_Animation_rigged"
    window.settle()
    work = window.works_panel.selected_work()
    assert work["id"] == result["work"]["id"]
    assert window.works_panel.selected_version()["notes"] == "From the template Animation rig"
