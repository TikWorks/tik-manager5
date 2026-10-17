"""``pick.candidates`` (TM5-168): a version picker's choices for one work, with paths."""

from __future__ import annotations


def test_pick_candidates_lists_fitting_work_versions(opened, tmp_path_factory):
    c = opened["call"]
    src = tmp_path_factory.mktemp("in") / "biped.tr"
    src.write_text("{}")
    made = c(
        "works.create_from_file",
        category_id=opened["category"]["id"],
        name="biped",
        file_path=str(src),
    )
    c(
        "works.create_from_file",
        category_id=opened["category"]["id"],
        name="biped",
        file_path=str(src),
    )
    work_id = made["work"]["id"]
    found = c("pick.candidates", work_id=work_id, extensions=["tr"])["candidates"]
    assert [(x["kind"], x["number"]) for x in found] == [("work_version", 2), ("work_version", 1)]
    assert found[0]["path"].endswith("_v002.tr") and found[0]["label"].endswith("v002")
    assert c("pick.candidates", work_id=work_id, extensions=[".ma"])["candidates"] == []
    assert len(c("pick.candidates", work_id=work_id)["candidates"]) == 2
