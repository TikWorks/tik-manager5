"""What an external seat sees and may do: assignments, the seat view, ``SeatPolicy``."""

from __future__ import annotations

import threading

import pytest

from tests.seat_world import UploadedFile
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.engine import GrantPolicy, Principal
from tik_manager5.engine.seats import SeatPolicy, seat_view


def test_an_external_principal_sees_nothing_without_an_assignment(studio):
    other = studio.engine.create_principal(studio.project.id, "Bob", "external")
    policy = SeatPolicy(studio.engine.store)
    bob = Principal(other.id, "Bob", "external")
    for record in studio.engine.index.records():
        assert not policy.allows(bob, "read_meta", record.id)
    assert not policy.allows(bob, "read_meta", None)


def test_the_view_is_the_assigned_task_its_ancestors_names_and_its_inputs(studio):
    view = seat_view(studio.engine.index, studio.seat.id)
    assert set(view.tasks) == {studio.anim.id}
    assert studio.anim.id in view.subtree
    assert studio.project.id in view.context and studio.shot.id in view.context
    # the rig the shot's blocking publish used is an input, files included
    assert view.can_read_files(studio.rig_pv.id)
    assert studio.rig_pv.parent_id in view.inputs
    # another task's publish is not
    assert not view.can_read(studio.other_pv.id)
    assert not view.can_read(studio.lighting.id)
    # names only above the task: no files, no writing
    assert view.allows("read_meta", studio.shot.id)
    assert not view.allows("read_files", studio.shot.id)
    assert not view.allows("write_work_versions", studio.shot.id)


def test_other_peoples_work_versions_are_hidden_and_own_ones_shown(studio):
    seat = studio.seat_engine()
    category = studio.category(studio.anim)
    studio_works = studio.engine.children(category.id, "work")
    studio_wv = studio.engine.index.work_versions(studio_works[0].id)[0]
    with pytest.raises(PermissionDenied):
        seat.get(studio_wv.id)
    work = seat.create_work(category.id, "jane", "blender")
    scene = studio.root.parent / "jane.blend"
    scene.write_text("jane's scene")
    wv = seat.new_work_version(work.id, UploadedFile(scene))
    assert seat.get(wv.id).body["author"] == studio.seat.id
    # the publish of the studio's work (in the task) is visible
    publish = studio.engine.publish_of(studio_works[0].id)
    assert seat.get(publish.id).kind == "publish"


def test_a_seat_cannot_write_or_publish_outside_its_task_nor_publish_inside_it(studio):
    seat = studio.seat_engine()
    other_category = studio.category(studio.lighting, "Lighting")
    with pytest.raises(PermissionDenied):
        seat.create_work(other_category.id, "sneaky", "blender")
    category = studio.category(studio.anim)
    work = seat.create_work(category.id, "jane", "blender")
    scene = studio.root.parent / "jane.blend"
    scene.write_text("x")
    wv = seat.new_work_version(work.id, UploadedFile(scene))
    with pytest.raises(PermissionDenied):
        seat.prepare_publish(wv.id)  # a seat submits; it never publishes
    with pytest.raises(PermissionDenied):
        seat.annotate(category.id, "label", "Renamed")


def test_ending_the_assignment_ends_the_access(studio):
    seat = studio.seat_engine()
    assert seat.get(studio.anim.id).id == studio.anim.id
    studio.engine.end_assignment(studio.assignment.id)
    with pytest.raises(PermissionDenied):
        seat.get(studio.anim.id)


def test_grant_policy_derives_a_grant_from_an_assignment(studio):
    user = studio.engine.create_principal(studio.project.id, "Adam", "user")
    studio.engine.create_assignment(studio.lighting.id, user.id, ["write_work_versions"])
    policy = GrantPolicy(studio.engine.store)
    adam = Principal(user.id, "Adam", "user")
    category = studio.category(studio.lighting, "Lighting")
    assert policy.allows(adam, "write_work_versions", category.id)
    assert not policy.allows(adam, "write_work_versions", studio.anim.id)


def test_assignments_are_checked(studio):
    with pytest.raises(Exception, match="not a principal"):
        studio.engine.create_assignment(studio.anim.id, studio.anim.id)
    with pytest.raises(ValueError, match="unknown capabilities"):
        studio.engine.create_assignment(studio.anim.id, studio.seat.id, ["fly"])
    with pytest.raises(Exception, match="not a publish"):
        studio.engine.create_assignment(studio.anim.id, studio.seat.id, inputs=[studio.anim.id])
    a = studio.engine.create_assignment(
        studio.anim.id, studio.seat.id, inputs=[studio.other_pv.parent_id]
    )
    assert a.body["capabilities"] == ["read_files", "read_meta", "submit", "write_work_versions"]
    view = seat_view(studio.engine.index, studio.seat.id)
    assert view.can_read_files(studio.other_pv.id)  # named by the assignment


def test_ingest_is_not_a_plain_annotation(studio):
    with pytest.raises(ValueError, match="own commands"):
        studio.engine.annotate(studio.anim.id, "ingest", {"state": "live"})


def test_a_seat_view_is_cached_until_the_project_gains_a_record(studio, monkeypatch):
    policy = SeatPolicy(studio.engine.store)
    first = policy.view(studio.seat.id)
    assert policy.index.count() == len(policy.index.records())
    real_records = policy.index.records

    def records(kind=None):
        assert kind is not None, "the view's generation must not copy the whole index"
        return real_records(kind)

    monkeypatch.setattr(policy.index, "records", records)
    assert policy.view(studio.seat.id) is first
    # Another writer's record, seen through refresh: the view is read again.
    studio.engine.create_assignment(studio.lighting.id, studio.seat.id)
    second = policy.view(studio.seat.id)
    assert second is not first and studio.lighting.id in second.tasks
    assert policy.view(studio.seat.id) is second


def test_inside_fresh_a_view_trusts_the_index_on_that_thread_only(studio, monkeypatch):
    policy = SeatPolicy(studio.engine.store)
    first = policy.view(studio.seat.id)
    refreshes = []
    real_refresh = policy.index.refresh

    def counting():
        refreshes.append(threading.get_ident())
        real_refresh()

    monkeypatch.setattr(policy.index, "refresh", counting)
    with policy.fresh():
        with policy.fresh():  # nested blocks
            assert policy.view(studio.seat.id) is first
        assert policy.view(studio.seat.id) is first
        assert refreshes == []
        other = threading.Thread(target=policy.view, args=(studio.seat.id,))
        other.start()
        other.join(5)
        assert len(refreshes) == 1  # another thread still reads the store
        # The index growing (this request's own write) still rebuilds the view.
        studio.engine.create_assignment(studio.lighting.id, studio.seat.id)
        policy.index.refresh()
        assert studio.lighting.id in policy.view(studio.seat.id).tasks
    refreshes.clear()
    policy.view(studio.seat.id)
    assert len(refreshes) == 1  # outside the block every view refreshes again
