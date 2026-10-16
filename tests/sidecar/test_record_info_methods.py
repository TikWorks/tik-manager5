"""records.info and work_versions.continue_from (TM5-160)."""

from __future__ import annotations


def test_info_and_continue_from(opened, tmp_path):
    c = opened["call"]
    scene = tmp_path / "in" / "shot.ma"
    scene.parent.mkdir()
    scene.write_text("// maya")
    made = c(
        "works.create_from_file",
        category_id=opened["category"]["id"],
        name="main",
        file_path=str(scene),
        dcc="maya",
        notes="first",
    )
    v1 = made["work_version"]
    info = c("records.info", record_id=v1["id"])
    assert info["envelope"]["id"] == v1["id"] and info["body"]["number"] == 1
    assert info["written"]["seq"] >= 1 and info["where"]["file"] == v1["body"]["scene_path"]
    v2 = c("work_versions.continue_from", work_version_id=v1["id"], notes="again")
    assert v2["body"]["number"] == 2 and v2["body"]["derived_from"] == v1["id"]
    task = c("records.info", record_id=opened["task"]["id"])
    assert task["envelope"]["kind"] == "task" and task["history"] == []
