"""structure.move, structure.duplicate and structure.order_categories (TM5-171)."""

from __future__ import annotations

import pytest


def test_move_duplicate_and_order(opened):
    c = opened["call"]
    seq2 = c(
        "create.subproject",
        parent_id=opened["project"]["id"],
        name="SEQ02",
        subproject_type="sequence",
    )
    shot = opened["shot"]
    c("structure.move", record_id=shot["id"], parent_id=seq2["id"])
    nodes = {n["id"]: n for n in c("project.tree")["nodes"]}
    assert nodes[shot["id"]]["parent_id"] == seq2["id"]
    assert nodes[shot["id"]]["created_under"] == opened["seq"]["id"]
    assert c("paths.of", record_id=shot["id"])["folder"] == "SEQ01/SH010"
    with pytest.raises(ValueError, match="into itself"):
        c("structure.move", record_id=seq2["id"], parent_id=shot["id"])

    copy = c("structure.duplicate", record_id=shot["id"], parent_id=seq2["id"], name="SH020")
    assert copy["record"]["body"]["name"] == "SH020" and copy["written"] >= 3

    task = c("create.task", parent_id=shot["id"], name="fx", categories=["Sim", "Cache"])
    sim, cache = c("records.children", parent_id=task["id"], kind="category")["records"]
    c("structure.order_categories", task_id=task["id"], category_ids=[cache["id"], sim["id"]])
    listed = c("records.children", parent_id=task["id"], kind="category")["records"]
    assert [r["id"] for r in listed] == [cache["id"], sim["id"]]
    nodes = {n["id"]: n for n in c("project.tree")["nodes"]}
    assert nodes[cache["id"]]["order"] == 0 and nodes[sim["id"]]["order"] == 1
