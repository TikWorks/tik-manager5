"""naming.check, the save and publish dry runs, notes.rule (TM5-158) and paths.of (TM5-159)."""

from __future__ import annotations


def test_naming_check_says_why_without_a_project(rpc):
    assert rpc.call("naming.check", {"name": "Hero"}) == {"ok": True, "problem": ""}
    found = rpc.call("naming.check", {"name": "a:b", "what": "task name"})
    assert not found["ok"] and found["problem"].startswith("Task name") and ":" in found["problem"]


def test_plan_new_and_plan_next(opened):
    c = opened["call"]
    plan = c(
        "work_versions.plan_new",
        category_id=opened["category"]["id"],
        name="main",
        dcc="maya",
        file_format=".ma",
    )
    assert plan["ok"] and plan["existing_work_id"] == opened["work"]["id"]
    assert plan["file_name"] == "anim_Animation_main_v001.ma"
    nxt = c("work_versions.plan_next", work_id=opened["work"]["id"], file_format="ma")
    assert nxt["number"] == 1 and nxt["folder"].endswith("maya/anim_Animation_main")


def test_notes_rule_follows_the_setting(opened):
    c = opened["call"]
    assert c("notes.rule", what="publish") == {"min_length": 0}
    c("settings.set", scope="project", section="publish", key="notes_required", value="publish")
    assert c("notes.rule", what="publish") == {"min_length": 1}
    assert c("notes.rule", what="work_version") == {"min_length": 0}


def test_paths_of_gives_the_folder_file_id_and_link(opened):
    c = opened["call"]
    found = c("paths.of", record_id=opened["category"]["id"])
    assert found["kind"] == "category" and found["file"] is None
    assert found["folder"].endswith("anim/Animation")
    assert found["link"].startswith("tik://") and found["link"].endswith(opened["category"]["id"])
    assert found["abs_folder"].replace("\\", "/").endswith(found["folder"])
    work = c("paths.of", record_id=opened["work"]["id"])
    assert work["folder"].endswith("maya/anim_Animation_main")
