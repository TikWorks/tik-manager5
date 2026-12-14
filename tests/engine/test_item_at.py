"""What item a file belongs to (``Engine.item_at``): for tools that name their own files."""

from __future__ import annotations


def test_a_file_is_a_work_version_a_publish_or_only_in_the_project(engine, shot, tmp_path):
    folder = tmp_path / "bundle"
    folder.mkdir()
    (folder / "body.trw").write_bytes(b"v1")
    work, version, _ = engine.create_work_from_file(
        shot["category"].id, "body", folder, dcc="trigger3"
    )
    scene = engine.project_root / version.body["scene_path"]
    inside = scene / "body.trw" if scene.is_dir() else scene
    found = engine.item_at(inside)
    assert (found["kind"], found["id"], found["work_id"], found["number"]) == (
        "work_version",
        version.id,
        work.id,
        1,
    )
    assert found["frozen"] is False
    published = engine.publish_snapshot(version.id, "first", role="weights")
    found = engine.item_at(inside)  # published, and the publish holds its own copy
    assert found["published"] is True and found["frozen"] is False
    element = engine.project_root / published.body["elements"][0]["path"]
    target = element / "body.trw" if element.is_dir() else element
    found = engine.item_at(target)
    assert (found["kind"], found["id"], found["publish_id"]) == (
        "publish_version",
        published.id,
        published.parent_id,
    )
    beside = scene.parent / "body_v002_by_hand.trw"
    assert engine.item_at(beside) == {"kind": "project"}
    assert engine.item_at(engine.project_root.parent / "outside.trw") is None
