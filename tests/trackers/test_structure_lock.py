"""A tracker-driven project (TM5-145): the engine refuses changing the structure the tracker
owns, for everyone but the sync service person; an owner can override with a reason."""

from __future__ import annotations

import pytest

from tik_manager5.core.annotations import tracker_field
from tik_manager5.engine.auth import SYNC_PRINCIPAL
from tik_manager5.engine.errors import StructureLocked
from tik_manager5.engine.tasks import assignees
from tik_manager5.sidecar import errors as codes
from tik_manager5.sidecar.api import Dispatcher, SidecarApi
from tik_manager5.trackers import link_project, require_link
from tik_manager5.trackers.findings import hide, restore
from tik_manager5.trackers.people import remember_login, tracker_person
from tik_manager5.trackers.port import TrackerUser

from .conftest import ARDA
from .fake_kitsu import LOGIN, PASSWORD
from .test_sync import find, sync


def drive(engine):
    link = require_link(engine)
    link_project(
        engine, "kitsu", link.url, link.project_id, link.project_name, drives_structure=True
    )


@pytest.fixture
def driven(linked):
    drive(linked)
    sync(linked)
    linked.refresh()
    return linked


def test_new_subprojects_and_tasks_are_refused(driven):
    project = driven.index.records("project")[0]
    with pytest.raises(StructureLocked) as caught:
        driven.create_subproject(project.id, "Props", "asset")
    assert str(caught.value) == (
        "This project's structure is managed by Kitsu: add subprojects there, then sync with Kitsu."
    )
    assert caught.value.tracker == "kitsu"
    sequence = find(driven, "Shots/SQ010")
    with pytest.raises(StructureLocked, match="Shots/SQ010 is managed by Kitsu: add tasks"):
        driven.create_task(sequence.id, "SH0099")


def test_linked_structure_cannot_be_renamed_deleted_or_retimed(driven):
    shot = find(driven, "Shots/SQ010/SH0010")
    with pytest.raises(StructureLocked, match="SH0010 is managed by Kitsu: rename it there"):
        driven.rename(shot.id, "SH0010b")
    with pytest.raises(StructureLocked, match="delete or restore it there"):
        driven.delete(shot.id)
    with pytest.raises(StructureLocked, match="change start_frame there"):
        driven.set_metadata(shot.id, "start_frame", 1)
    driven.set_metadata(shot.id, "notes_for_lighting", "warm")  # not the tracker's key
    with pytest.raises(StructureLocked, match="add its tasks there"):
        driven.create_category(shot.id, "Lookdev")
    hero_types = find(driven, "Assets/Character")
    with pytest.raises(StructureLocked, match="change its type there"):
        driven.set_subproject_type(hero_types.id, "shot")


def test_an_owner_overrides_with_a_reason_kept_in_history(driven):
    shot = find(driven, "Shots/SQ010/SH0010")
    with pytest.raises(ValueError, match="say why"):
        with driven.override_lock(""):
            pass
    with driven.override_lock("Lookdev is ours, Kitsu has no such task type"):
        local = driven.create_category(shot.id, "Lookdev")
    project = driven.index.records("project")[0]
    driven.refresh()
    assert driven.index.value(project.id, "note") == (
        "Overrode Kitsu's structure lock: Lookdev is ours, Kitsu has no such task type"
    )
    driven.rename(local.id, "Look Development")  # not the tracker's: free to change
    driven.delete(local.id)
    with pytest.raises(StructureLocked):
        driven.rename(shot.id, "SH0010b")  # the override ended with the block


def test_sync_and_findings_still_change_it(driven, logged_in):
    logged_in.rename(logged_in.find("SH0010")["id"], "SH0011")
    logged_in.add_shot("SH0040", "SQ020")
    result = sync(driven)
    assert result.failed == []
    shot = find(driven, "Shots/SQ010/SH0011")
    assert find(driven, "Shots/SQ020/SH0040").created_by == SYNC_PRINCIPAL.id
    logged_in.cancel(logged_in.find("SH0011")["id"])
    hide(driven, "kitsu", shot.id, "canceled")
    driven.refresh()
    assert driven.index.is_deleted(shot.id)
    restore(driven, "kitsu", shot.id)
    driven.refresh()
    assert not driven.index.is_deleted(shot.id)


def test_a_project_the_tracker_does_not_drive_is_free(linked):
    sync(linked)
    shot = find(linked, "Shots/SQ010/SH0010")
    linked.rename(shot.id, "SH0010b")
    project = linked.index.records("project")[0]
    linked.create_subproject(project.id, "Props", "asset")
    assert linked.structure_owner() is None


def test_sync_matches_people_by_email_and_a_login_verifies(linked, logged_in):
    project = linked.index.records("project")[0]
    bot = next(p for p in logged_in.data["persons"] if p.get("is_bot"))
    mira = linked.create_principal(project.id, "mira", "user", bot["email"])
    linked.create_principal(project.id, "nobody", "user", "nobody@elsewhere.test")
    result = sync(linked)
    assert result.people == 1
    linked.refresh()
    assert linked.index.value(mira.id, tracker_field("kitsu")) == {
        "person_id": bot["id"],
        "email": bot["email"],
    }
    assert sync(linked).people == 0  # nothing new

    arda = linked.create_principal(project.id, "arda", "user", "arda@studio.test")
    remember_login(linked, "kitsu", TrackerUser("p-1", "Arda Kutlu", "arda@studio.test"))
    linked.refresh()
    assert tracker_person(linked, "kitsu") == {
        "user_id": "p-1",
        "login": "arda@studio.test",
        "verified": True,
    }
    assert linked.index.value(arda.id, tracker_field("kitsu"))["verified"] is True


def test_the_sidecar_refuses_and_overrides(root, fake, tracker_config):
    rpc = Dispatcher(SidecarApi(ARDA, host="ws1"))
    handle = rpc.call("project.open", {"project_root": str(root)})["handle"]
    project = rpc.call("create.project", {"handle": handle, "name": "Sintel"})
    rpc.call(
        "tracker.login",
        {"url": fake.url, "login": LOGIN, "password": PASSWORD, "handle": handle},
    )
    sintel = next(
        p
        for p in rpc.call("tracker.projects", {"url": fake.url})["projects"]
        if p["name"] == "Sintel Shorts"
    )
    linked = rpc.call(
        "tracker.link",
        {
            "handle": handle,
            "url": fake.url,
            "project_id": sintel["id"],
            "drives_structure": True,
        },
    )
    assert linked["link"]["drives_structure"] is True
    assert rpc.call("tracker.auto_sync", {"handle": handle})["state"] == "synced"
    nodes = rpc.call("project.tree", {"handle": handle})["nodes"]
    root_node = next(n for n in nodes if n["kind"] == "project")
    assert root_node["trackers"][0]["drives_structure"] is True
    shot = next(n for n in nodes if n["label"] == "SH0010")
    assert shot["locked_by"] == "Kitsu"

    response = rpc.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "create.subproject",
            "params": {
                "handle": handle,
                "parent_id": project["id"],
                "name": "Props",
                "subproject_type": "asset",
            },
        }
    )
    assert response["error"]["code"] == codes.PERMISSION_DENIED
    assert "managed by Kitsu" in response["error"]["message"]
    made = rpc.call(
        "create.subproject",
        {
            "handle": handle,
            "parent_id": project["id"],
            "name": "Props",
            "subproject_type": "asset",
            "override_lock": "Props are made in house",
        },
    )
    nodes = rpc.call("project.tree", {"handle": handle})["nodes"]
    assert next(n for n in nodes if n["id"] == made["id"])["locked_by"] == ""


def test_assignments_and_status_on_a_linked_task_are_the_trackers(driven):
    shot = find(driven, "Shots/SQ010/SH0010")  # a TM5 task mirroring a Kitsu shot
    with pytest.raises(StructureLocked, match="assign people there"):
        driven.assign([shot.id], ["arda"])
    with pytest.raises(StructureLocked, match="change its status there"):
        driven.set_task_status([shot.id], "in_progress")


def test_a_batch_with_a_linked_task_changes_none_of_the_tasks(driven):
    shot = find(driven, "Shots/SQ010/SH0010")
    with driven.override_lock("a task Kitsu does not track"):
        local = driven.create_task(find(driven, "Shots/SQ010").id, "previz")
        driven.assign([shot.id], ["arda"])
    driven.assign([local.id], ["arda"])
    with pytest.raises(StructureLocked, match="change its status there"):
        driven.set_task_status([local.id, shot.id], "in_progress")
    with pytest.raises(StructureLocked, match="assign people there"):
        driven.assign([local.id, shot.id], ["anil"])
    with pytest.raises(StructureLocked, match="unassign people there"):
        driven.unassign([local.id, shot.id], ["arda"])
    with driven.override_lock("a second person on the linked task"):
        driven.assign([shot.id], ["anil"])
    with pytest.raises(StructureLocked, match="unassign people there"):
        driven.unassign([shot.id], ["arda", "anil"])  # one refusal for the one task
    driven.refresh()
    assert driven.index.value(local.id, "task_status") is None
    assert [p["id"] for p in assignees(driven)[local.id]] == ["arda"]
