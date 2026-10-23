"""``tasks.*`` (TM5-176): assign people to tasks, set a task's status, and see both on
``project.tree``."""

from __future__ import annotations

import pytest


def _task_node(opened):
    nodes = opened["call"]("project.tree")["nodes"]
    return next(n for n in nodes if n["id"] == opened["task"]["id"])


def test_assign_set_status_and_read_them_on_the_tree(opened):
    c, task = opened["call"], opened["task"]
    assert _task_node(opened)["task_status"] == "not_started"
    assert _task_node(opened)["assignees"] == []
    people = c("tasks.people")["people"]
    assert people[0]["id"] == "arda" and people[0]["me"] is True
    assert c("tasks.assign", task_ids=[task["id"]], principal_ids=["arda", "anil"]) == {
        "written": 2
    }
    assert c("tasks.set_status", task_ids=[task["id"]], status="review") == {"written": 1}
    node = _task_node(opened)
    assert node["task_status"] == "review"
    assert node["assignees"] == [
        {"id": "arda", "name": "arda", "initials": "AR"},
        {"id": "anil", "name": "anil", "initials": "AN"},
    ]
    assert c("tasks.unassign", task_ids=[task["id"]], principal_ids=["anil"]) == {"written": 1}
    assert [p["id"] for p in _task_node(opened)["assignees"]] == ["arda"]
    assert c("tasks.set_status", task_ids=[task["id"]], status=None) == {"written": 1}
    assert _task_node(opened)["task_status"] == "not_started"


def test_a_bad_status_is_refused(opened):
    with pytest.raises(ValueError, match="status must be one of"):
        opened["call"]("tasks.set_status", task_ids=[opened["task"]["id"]], status="wip")
