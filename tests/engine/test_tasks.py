"""Task management (TM5-176): assigning people to tasks and a task's status, who may do
which, and what the hub's people picker offers."""

from __future__ import annotations

import pytest

from tests.grant_helper import grant
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.engine import GrantPolicy
from tik_manager5.engine.errors import BatchRefused, WrongKind
from tik_manager5.engine.tasks import assignable_people, assignees, initials_of, task_status

from .conftest import ADAM


def test_assigning_is_one_record_per_person_and_task_and_repeats_are_kept_out(engine, shot):
    project, task = shot["project"], shot["task"]
    other = engine.create_task(shot["shot"].id, "comp", ["Comp"])
    engine.create_principal(project.id, "Mia Chen")
    mia = next(r for r in engine.index.records("principal"))
    written = engine.assign([task.id, other.id], [mia.id, "arda"])
    assert len(written) == 4
    assert engine.assign([task.id], [mia.id]) == []  # already on it
    on = assignees(engine)
    assert [p["name"] for p in on[task.id]] == ["Mia Chen", "arda"]
    assert on[task.id][0]["initials"] == "MC"
    ended = engine.unassign([task.id], [mia.id])
    assert len(ended) == 1 and engine.unassign([task.id], [mia.id]) == []
    assert [p["id"] for p in assignees(engine)[task.id]] == ["arda"]
    assert [p["id"] for p in assignees(engine)[other.id]] == [mia.id, "arda"]
    with pytest.raises(WrongKind):
        engine.assign([shot["category"].id], ["arda"])
    with pytest.raises(ValueError, match="at least one person"):
        engine.assign([task.id], [])


def test_a_project_with_no_studio_assigns_logins_but_not_odd_ids(engine, shot):
    engine.assign([shot["task"].id], ["adam"])
    assert [p["id"] for p in assignees(engine)[shot["task"].id]] == ["adam"]
    with pytest.raises(WrongKind):
        engine.assign([shot["task"].id], ["adam@ws1"])  # an actor, never a person
    with pytest.raises(WrongKind):
        engine.assign([shot["task"].id], ["mia", "adam@ws1"])  # checked before any write
    assert [p["id"] for p in assignees(engine)[shot["task"].id]] == ["adam"]


def test_a_windows_login_with_its_machine_is_assigned_and_named_without_it(engine, shot):
    login = "arda-3060\\kutlu"  # how Windows names a local account
    engine.assign([shot["task"].id], [login])
    (person,) = assignees(engine)[shot["task"].id]
    assert person == {"id": login, "name": "kutlu", "initials": "KU"}
    with pytest.raises(WrongKind):
        engine.assign([shot["task"].id], ["a\\b\\c"])  # one machine or domain at most


def test_status_reads_not_started_until_set_and_null_clears_it(engine, shot):
    task = shot["task"]
    assert task_status(engine.index, task.id) == "not_started"
    (record,) = engine.set_task_status([task.id], "in_progress")
    assert record.body["field"] == "task_status" and record.body["value"] == "in_progress"
    assert engine.set_task_status([task.id], "in_progress") == []  # already there
    engine.set_task_status([task.id], "done")
    assert task_status(engine.index, task.id) == "done"
    engine.set_task_status([task.id], None)
    assert task_status(engine.index, task.id) == "not_started"
    assert engine.status(task.id) is None  # omit's status is a separate field
    with pytest.raises(ValueError, match="status must be one of"):
        engine.set_task_status([task.id], "wip")
    with pytest.raises(WrongKind, match="only a task has a status"):
        engine.annotate(shot["category"].id, "task_status", "review")


def test_the_people_on_a_task_move_it_along_but_only_the_lead_marks_it_done(make_engine, shot):
    admin = make_engine()
    project, task = shot["project"], shot["task"]
    admin.create_principal(project.id, ADAM.id, "user", "adam@studio.test")
    grant(admin, project.id, ADAM.id, project.id, ["write_work_versions", "publish"])
    adam = make_engine(ADAM, policy=GrantPolicy(admin.store))
    with pytest.raises(PermissionDenied, match="assign"):
        adam.set_task_status([task.id], "in_progress")  # not on the task
    with pytest.raises(PermissionDenied, match="assign"):
        adam.assign([task.id], [ADAM.id])
    admin.assign([task.id], [ADAM.id])
    adam.refresh()
    adam.set_task_status([task.id], "in_progress")
    adam.set_task_status([task.id], "review")
    with pytest.raises(PermissionDenied, match="assign"):
        adam.set_task_status([task.id], "done")
    admin.refresh()
    admin.set_task_status([task.id], "done")
    adam.refresh()
    with pytest.raises(PermissionDenied, match="assign"):
        adam.set_task_status([task.id], "in_progress")  # reopening is the lead's
    admin.unassign([task.id], [ADAM.id])
    admin.set_task_status([task.id], "review")
    adam.refresh()
    with pytest.raises(PermissionDenied, match="assign"):
        adam.set_task_status([task.id], "in_progress")  # no longer on it


def test_retake_is_a_status_an_assignee_may_set_and_leave(make_engine, shot):
    admin = make_engine()
    project, task = shot["project"], shot["task"]
    admin.create_principal(project.id, ADAM.id, "user", "adam@studio.test")
    grant(admin, project.id, ADAM.id, project.id, ["write_work_versions"])
    admin.assign([task.id], [ADAM.id])
    adam = make_engine(ADAM, policy=GrantPolicy(admin.store))
    adam.set_task_status([task.id], "retake")
    assert task_status(adam.index, task.id) == "retake"
    with pytest.raises(PermissionDenied, match="assign"):
        adam.set_task_status([task.id], "done")
    adam.set_task_status([task.id], "in_progress")
    assert task_status(adam.index, task.id) == "in_progress"


def test_a_status_batch_with_one_refused_task_changes_none_of_them(make_engine, shot):
    admin = make_engine()
    project, task = shot["project"], shot["task"]
    other = admin.create_task(shot["shot"].id, "comp", ["Comp"])
    third = admin.create_task(shot["shot"].id, "light", ["Light"])
    admin.create_principal(project.id, ADAM.id, "user", "adam@studio.test")
    grant(admin, project.id, ADAM.id, project.id, ["write_work_versions", "publish"])
    admin.assign([task.id], [ADAM.id])
    adam = make_engine(ADAM, policy=GrantPolicy(admin.store))
    with pytest.raises(PermissionDenied, match="assign"):
        adam.set_task_status([task.id, other.id], "in_progress")  # not on the other
    assert task_status(adam.index, task.id) == "not_started"
    with pytest.raises(BatchRefused) as caught:
        adam.set_task_status([task.id, other.id, third.id], "in_progress")
    assert [i for i, _why in caught.value.problems] == [other.id, third.id]
    admin.assign([other.id], [ADAM.id])
    admin.set_task_status([other.id], "done")
    adam.refresh()
    with pytest.raises(PermissionDenied, match="assign"):
        adam.set_task_status([task.id, other.id], "review")  # reopening is the lead's
    assert task_status(adam.index, task.id) == "not_started"


def test_the_picker_offers_the_acting_person_first_and_the_logins_seen(make_engine, shot):
    arda = make_engine()
    adam = make_engine(ADAM)
    adam.create_work(shot["category"].id, "mine", "maya")
    arda.refresh()
    people = assignable_people(arda)
    assert [(p["id"], p["me"]) for p in people] == [("arda", True), ("adam", False)]
    assert people[0]["initials"] == "AR"


def test_initials():
    assert initials_of("Arda Kutlu") == "AK"
    assert initials_of("jo.rossi") == "JR"
    assert initials_of("tom") == "TO"
    assert initials_of("") == "?"
    assert initials_of("arda-3060\\kutlu") == "KU"


def test_assigning_many_tasks_reads_the_assignments_once(engine, shot, monkeypatch):
    task = shot["task"]
    others = [engine.create_task(shot["shot"].id, name, ["Comp"]) for name in ("comp", "fx")]
    tasks = [task.id] + [t.id for t in others]
    engine.assign([task.id], ["adam"])
    engine.unassign([task.id], ["adam"])  # ended: not on the task any more
    engine.assign([others[0].id], ["arda"])
    reads = []
    real_records = engine.index.records

    def records(kind, *args, **kwargs):
        if kind == "assignment":
            reads.append(kind)
        return real_records(kind, *args, **kwargs)

    monkeypatch.setattr(engine.index, "records", records)
    written = engine.assign(tasks, ["adam", "arda"])
    assert len(reads) == 1
    assert len(written) == 5  # arda was already on comp
    ended = engine.unassign(tasks[:2], ["adam"])
    assert len(reads) == 2 and len(ended) == 2
    monkeypatch.undo()
    on = assignees(engine)
    assert [p["id"] for p in on[task.id]] == ["arda"]
    assert [p["id"] for p in on[others[0].id]] == ["arda"]
    assert [p["id"] for p in on[others[1].id]] == ["adam", "arda"]
