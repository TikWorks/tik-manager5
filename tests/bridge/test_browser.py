from __future__ import annotations

from tik_bridge.browser import ProjectBrowser, local_time


def test_columns_follow_tm4(session, project, handler):
    engine = project["engine"]
    seq = engine.get(project["shot"].parent_id)
    engine.create_subproject(seq.id, "SH005", "shot")
    engine.create_task(project["shot"].id, "layout", ["Layout", "Animation"])
    session.new_work(project["category"].id, "main", "first")
    session.increment_version("second")

    browser = ProjectBrowser(engine)
    tree = browser.subproject_tree()
    assert tree.kind == "project" and tree.name == "Demo"
    (seq_node,) = tree.children
    assert [c.name for c in seq_node.children] == ["SH005", "SH010"]
    assert seq_node.children[1].subproject_type == "shot"

    shot_id = project["shot"].id
    assert [t.name for t in browser.tasks(shot_id)] == ["anim", "layout"]
    assert [t.name for t in browser.tasks(seq.id)] == []
    recursive = browser.tasks(seq.id, recursive=True)
    assert [(t.path, t.name) for t in recursive] == [("SH010", "anim"), ("SH010", "layout")]

    layout = [t for t in browser.tasks(shot_id) if t.name == "layout"][0]
    assert [c.name for c in browser.categories(layout.id)] == ["Layout", "Animation"]

    (work,) = browser.works(project["category"].id)
    assert work.name == "anim_Animation_main" and work.dcc == "maya"
    assert work.version_count == 2 and work.state == "active" and work.creator == "arda"

    versions = browser.work_versions(work.id)
    assert [v.label for v in versions] == ["v001", "v002"]
    assert versions[1].notes == "second" and versions[1].exists
    assert versions[1].abs_path.endswith("anim_Animation_main_v002.ma")
    assert browser.publish_versions(work.id) == []

    folder, name = browser.next_version_preview(work.id, ".mb")
    assert name == "anim_Animation_main_v003.mb"
    assert folder.endswith("SEQ01/SH010/anim/Animation/maya/anim_Animation_main")
    folder, name = browser.new_work_preview(project["category"].id, "fx", "maya", ".ma")
    assert name == "anim_Animation_fx_v001.ma"

    where = browser.locate(versions[0].id)
    assert where == {
        "subproject_id": shot_id,
        "task_id": project["task"].id,
        "category_id": project["category"].id,
        "work_id": work.id,
        "version_id": versions[0].id,
    }


def test_publish_versions_and_state(session, project):
    session.new_work(project["category"].id, "main", "first")
    result = session.publish("pub")
    assert result.ok, result.message
    browser = ProjectBrowser(project["engine"])
    (work,) = browser.works(project["category"].id)
    assert work.state == "published" and work.publish_version_count == 1
    (pv,) = browser.publish_versions(work.id)
    assert pv.number == 1 and pv.notes == "pub" and pv.is_live
    assert pv.label == "v001 (live)"
    assert pv.entry is not None and pv.entry.exists and pv.entry.role == "scene"
    assert browser.work_versions(work.id)[0].published
    assert browser.locate(pv.id)["work_id"] == work.id


def test_empty_folder_has_no_project(tmp_path):
    from tik_bridge.session import open_engine

    browser = ProjectBrowser(open_engine(str(tmp_path), user="arda"))
    assert browser.project() is None
    assert browser.subproject_tree() is None
    assert browser.project_name() == tmp_path.name


def test_local_time_tolerates_bad_input():
    assert local_time("") == ""
    assert local_time("not a date") == "not a date"
    assert len(local_time("2026-10-11T18:00:00Z")) == 16


def test_create_new_project_from_template(tmp_path):
    from tik_bridge.browser import create_new_project, project_templates
    from tik_bridge.session import open_engine

    ids = [t[0] for t in project_templates()]
    assert "asset_shot" in ids and "empty" in ids
    root = create_new_project(str(tmp_path), "Robots", "asset_shot", user="arda")
    assert root == str(tmp_path / "Robots")
    browser = ProjectBrowser(open_engine(root, user="arda"))
    assert browser.project_name() == "Robots"
    tree = browser.subproject_tree()
    assert {c.name for c in tree.children} >= {"Assets", "Shots"}
    assert [t.name for t in browser.tasks(tree.id)] == ["main"]
    import pytest

    with pytest.raises(ValueError, match="already"):
        create_new_project(str(tmp_path), "Robots", user="arda")
