"""Scene templates: Work from Template (TM5-149)."""

from __future__ import annotations

import json

import pytest

from tik_manager5.engine.scene_templates import list_templates


@pytest.fixture
def folders(tmp_path, monkeypatch):
    studio = tmp_path / "studio"
    user = tmp_path / "user_scenes"
    monkeypatch.setenv("TIK_SCENE_TEMPLATES", str(user))

    def put(folder, rel, text="scene", sidecar=None):
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        if sidecar is not None:
            path.with_name(path.name + ".template.json").write_text(json.dumps(sidecar))
        return path

    return studio, user, put


def test_templates_come_from_project_studio_and_user_in_that_order(engine, shot, folders):
    studio, user, put = folders
    project_scenes = engine.project_root / ".tik" / "templates" / "scenes"
    put(project_scenes, "maya/light_rig.ma", sidecar={"description": "The show's rig"})
    put(studio / "templates" / "scenes", "maya/light_rig.ma")  # shadowed by the project's
    put(studio / "_templates", "comp.nk")  # TM4's commons folder
    put(user, "deep/rigs/turntable.mb")
    put(user, "light_rig.hip", sidecar={"label": "light_rig", "categories": ["Lighting"]})
    put(user, "notes.json")
    put(user, ".hidden.ma")

    found = list_templates(engine.project_root, studio)
    assert [(t.id, t.dcc, t.shadowed_by) for t in found] == [
        ("project:maya/light_rig.ma", "maya", ""),
        ("studio:maya/light_rig.ma", "maya", "project:maya/light_rig.ma"),
        ("studio:_templates/comp.nk", "nuke", ""),
        ("user:deep/rigs/turntable.mb", "maya", ""),
        ("user:light_rig.hip", "houdini", ""),  # one label, another DCC: no clash
    ]
    assert found[0].description == "The show's rig"
    maya = [t for t in list_templates(engine.project_root, studio, dcc="maya") if not t.shadowed_by]
    assert [t.label for t in maya] == ["light_rig", "turntable"]
    assert len(list_templates(engine.project_root, studio, dcc="standalone")) == 5
    anim = list_templates(engine.project_root, studio, category_label="Animation")
    assert "user:light_rig.hip" not in {t.id for t in anim}


def test_create_work_from_template(engine, shot, folders, monkeypatch):
    studio, user, put = folders
    put(user, "light_rig.ma", text="the rig")
    (template,) = engine.scene_templates(dcc="maya", category_id=shot["category"].id)
    work, version, created = engine.create_work_from_template(
        shot["category"].id, template.id, "lighting"
    )
    assert created and work.body["name"] == "anim_Animation_lighting" and work.body["dcc"] == "maya"
    assert (engine.project_root / version.body["scene_path"]).read_text() == "the rig"
    assert version.body["notes"] == "From the template light_rig"
    delivery = version.body["delivery"]
    assert delivery["template"] == {
        "id": "user:light_rig.ma",
        "scope": "user",
        "label": "light_rig",
    }
    _w, again, created = engine.create_work_from_template(
        shot["category"].id, template.id, "lighting", "second try"
    )
    assert not created and again.body["number"] == 2
    with pytest.raises(ValueError, match="no scene template"):
        engine.create_work_from_template(shot["category"].id, "user:gone.ma")


def test_a_sidecar_is_read_only_when_the_folder_holds_one(tmp_path, folders, monkeypatch):
    from pathlib import Path

    studio, user, put = folders
    put(user, "a.ma")
    put(user, "b.nk", sidecar={"label": "Comp"})
    read = []
    real_read = Path.read_text

    def read_text(self, *args, **kwargs):
        read.append(self.name)
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    found = {t.id: t.label for t in list_templates(None, None)}
    assert found == {"user:a.ma": "a", "user:b.nk": "Comp"}
    assert read == ["b.nk.template.json"]  # no failed open for a.ma's
