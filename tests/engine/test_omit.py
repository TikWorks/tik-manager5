"""Omit and revive tasks, works and publishes (TM5-147): TM4's soft hide, kept apart from
delete, attributed, with a reason, and optionally closing the item to new versions."""

from __future__ import annotations

import pytest

from tests.grant_helper import grant
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.engine import GrantPolicy
from tik_manager5.engine.errors import Omitted, WrongKind
from tik_manager5.engine.publishing import publish_id_for

from .conftest import ADAM, FakeSceneHandler
from .test_publishing import _extract


def test_omit_is_a_status_with_a_reason_separate_from_delete(engine, shot):
    task = shot["task"]
    record = engine.omit(task.id, "  cut from the edit ")
    assert record.body["field"] == "status" and record.body["value"] == "omitted"
    assert engine.status(task.id) == "omitted" and not engine.is_deleted(task.id)
    info = engine.omitted(task.id)
    assert (info["by"], info["reason"]) == ("arda", "cut from the edit")
    assert info["at"] == record.created_at
    engine.delete(task.id)
    engine.restore(task.id)
    assert engine.status(task.id) == "omitted"  # restoring never revives (TM4 did)
    engine.revive(task.id)
    assert engine.status(task.id) is None and engine.omitted(task.id) is None
    with pytest.raises(ValueError, match="is not omitted"):
        engine.revive(task.id)


def test_works_and_publishes_omit_too_but_not_categories(engine, shot):
    work_version = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    engine.publish(work_version.id, _extract({"main": ("a.abc", b"x")}), "main")
    publish_id = publish_id_for(shot["work"].id)
    engine.omit(shot["work"].id)
    engine.omit(publish_id, "superseded by the new rig")
    assert engine.omitted(shot["work"].id)["reason"] == ""
    assert engine.omitted(publish_id)["reason"] == "superseded by the new rig"
    with pytest.raises(WrongKind):
        engine.omit(shot["category"].id)
    with pytest.raises(WrongKind):
        engine.omit(work_version.id)


def test_a_new_reason_replaces_the_old_one(engine, shot):
    engine.omit(shot["work"].id, "first")
    engine.revive(shot["work"].id)
    engine.omit(shot["work"].id, "second")
    assert engine.omitted(shot["work"].id)["reason"] == "second"
    engine.revive(shot["work"].id)
    engine.omit(shot["work"].id)
    assert engine.omitted(shot["work"].id)["reason"] == ""


def test_omitted_items_stay_open_unless_the_project_closes_them(engine, shot):
    handler = FakeSceneHandler()
    first = engine.new_work_version(shot["work"].id, handler)
    engine.omit(shot["task"].id, "cut")
    engine.new_work_version(shot["work"].id, handler)  # only a mark by default

    engine.set_setting("publish", "omitted_closes", True)
    with pytest.raises(Omitted) as caught:
        engine.new_work_version(shot["work"].id, handler)
    assert str(caught.value) == (
        f"The task anim was omitted by arda on {engine.omitted(shot['task'].id)['at'][:10]} "
        "(cut): revive it to save new work versions."
    )
    with pytest.raises(Omitted, match="revive it to add works"):
        engine.create_work(shot["category"].id, "other", "maya")
    with pytest.raises(Omitted, match="revive it to publish"):
        engine.publish(first.id, _extract({"main": ("a.abc", b"x")}), "main")
    engine.revive(shot["task"].id)
    published = engine.publish(first.id, _extract({"main": ("a.abc", b"x")}), "main")

    engine.omit(published.parent_id)  # the publish itself
    with pytest.raises(Omitted, match="The publish .* revive it to publish"):
        engine.publish(first.id, _extract({"main": ("a.abc", b"x")}), "main")
    engine.new_work_version(shot["work"].id, handler)  # the work is still open
    engine.omit(shot["work"].id)
    with pytest.raises(Omitted, match="The work anim_Animation_main"):
        engine.new_work_version(shot["work"].id, handler)


def test_an_author_omits_their_own_work_and_a_lead_omits_anyones(make_engine, shot):
    admin = make_engine()
    project = shot["project"]
    admin.create_principal(project.id, ADAM.id, "user", "adam@studio.test")
    grant(admin, project.id, ADAM.id, project.id, ["write_work_versions", "publish"])
    adam = make_engine(ADAM, policy=GrantPolicy(admin.store))
    own = adam.create_work(shot["category"].id, "mine", "maya")
    adam.omit(own.id, "a test")
    assert adam.omitted(own.id)["by"] == "adam"
    adam.revive(own.id)
    with pytest.raises(PermissionDenied, match="review"):
        adam.omit(shot["work"].id)  # arda's
    with pytest.raises(PermissionDenied, match="review"):
        adam.omit(shot["task"].id)
    grant(admin, project.id, ADAM.id, project.id, ["review"])
    adam.omit(shot["work"].id, "duplicate of mine")
    admin.refresh()
    assert admin.omitted(shot["work"].id)["by"] == "adam"
