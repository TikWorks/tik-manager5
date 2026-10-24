"""A publish version posts a comment on its category's Kitsu task (TM4's publish to management)."""

from __future__ import annotations

from tik_manager5.core.annotations import tracker_field
from tik_manager5.trackers import TrackerError, link_project, require_link
from tik_manager5.trackers.push import (
    pending_publish_versions,
    push_pending,
    push_publish_version,
)

from .conftest import sync
from .test_sync import find


def _publish(engine, category, notes="ready for review", name="main"):
    path = engine.project_root / "scene.ma"
    path.write_text("scene")
    work, work_version, _created = engine.create_work_from_file(category.id, name, path, "maya")
    return engine.publish(
        work_version.id, lambda d: [("scene", _copy(path, d))], "scene", notes=notes
    ), work


def _copy(src, directory):
    target = directory / src.name
    target.write_bytes(src.read_bytes())
    return target


def _marker(engine, record_id):
    engine.refresh()
    return engine.index.value(record_id, tracker_field("kitsu"))


def test_publishing_comments_on_the_kitsu_task(linked, logged_in):
    link = require_link(linked)
    link_project(
        linked,
        "kitsu",
        link.url,
        link.project_id,
        link.project_name,
        publish_status="Waiting For Approval",
    )
    sync(linked)
    animation = find(linked, "Shots/SQ010/SH0010/Animation")
    publish_version, _work = _publish(linked, animation)
    task = logged_in.task("SH0010", "Animation")
    (comment,) = logged_in.comments
    assert comment["object_id"] == task["id"]
    assert comment["text"] == (
        "Published SH0010_Animation_main v001 from Tik Manager (arda).\n\nready for review"
    )
    assert logged_in.status_name(task["task_status_id"]) == "Waiting For Approval"
    assert linked.publish_messages == ["Kitsu: Posted to Kitsu (Waiting For Approval)."]
    marker = _marker(linked, publish_version.id)
    assert marker == {
        "state": "posted",
        "task_id": task["id"],
        "comment_id": comment["id"],
        "status": "Waiting For Approval",
    }
    # Never twice.
    again = push_publish_version(linked, publish_version.id)
    assert (again.state, again.message) == ("skipped", "Already posted.")
    assert len(logged_in.comments) == 1


def test_unlinked_category_or_push_off_posts_nothing(linked, logged_in):
    sync(linked)
    hero = find(linked, "Assets/Character/Hero")
    by_hand = linked.create_category(hero.id, "Lookdev")
    _publish(linked, by_hand)
    assert logged_in.comments == [] and linked.publish_messages == []
    link = require_link(linked)
    link_project(linked, "kitsu", link.url, link.project_id, push_on_publish=False)
    _publish(linked, find(linked, "Assets/Character/Hero/Modeling"))
    assert logged_in.comments == [] and linked.publish_messages == []


def test_an_unlinked_project_publishes_as_before(engine, fake):
    project = engine.index.records("project")[0]
    task = engine.create_task(project.id, "hero", ["Model"])
    (category,) = engine.children(task.id, "category")
    publish_version, _ = _publish(engine, category)
    assert engine.publish_messages == []
    assert _marker(engine, publish_version.id) is None
    assert fake.requests == []


def test_server_down_keeps_the_publish_and_retries_later(linked, logged_in):
    sync(linked)
    logged_in.fail_with(503)
    modeling = find(linked, "Assets/Character/Hero/Modeling")
    publish_version, _ = _publish(linked, modeling, notes="first pass")
    assert linked.get(publish_version.id).body["number"] == 1
    (line,) = linked.publish_messages
    assert line.startswith("Kitsu: not posted yet (Kitsu at http://127.0.0.1:")
    assert "`tik tracker push`" in line
    assert _marker(linked, publish_version.id)["state"] == "pending"
    assert [r.id for r in pending_publish_versions(linked)] == [publish_version.id]
    dry = push_pending(linked, dry_run=True)
    assert [o.state for o in dry] == ["would_post"] and logged_in.comments == []
    logged_in.fail_with(None)
    (outcome,) = push_pending(linked)
    assert outcome.state == "posted"
    assert logged_in.comments[0]["text"].endswith("first pass")
    assert pending_publish_versions(linked) == []


def test_bad_credentials_leave_the_push_pending(linked, logged_in, tracker_config):
    sync(linked)
    tracker_config.write_text("{}", encoding="utf-8")  # the user logged out meanwhile
    publish_version, _ = _publish(linked, find(linked, "Assets/Prop/Sword/Modeling"))
    marker = _marker(linked, publish_version.id)
    assert marker["state"] == "pending" and "No Kitsu login" in marker["error"]
    assert logged_in.comments == []


def test_pushing_pending_opens_the_tracker_once(linked, logged_in, monkeypatch):
    import tik_manager5.trackers as trackers

    sync(linked)
    logged_in.fail_with(503)
    first, _ = _publish(linked, find(linked, "Assets/Character/Hero/Modeling"))
    second, _ = _publish(linked, find(linked, "Assets/Prop/Sword/Modeling"))
    logged_in.fail_with(None)
    real = trackers.open_tracker
    opened = []

    def counting(*args, **kwargs):
        opened.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(trackers, "open_tracker", counting)
    outcomes = push_pending(linked)
    assert sorted(o.publish_version_id for o in outcomes) == sorted([first.id, second.id])
    assert [o.state for o in outcomes] == ["posted", "posted"]
    assert len(opened) == 1
    assert len(logged_in.comments) == 2


def test_pushing_pending_tries_to_open_again_after_a_failed_open(linked, logged_in, monkeypatch):
    import tik_manager5.trackers.push as push

    sync(linked)
    logged_in.fail_with(503)
    _publish(linked, find(linked, "Assets/Character/Hero/Modeling"))
    _publish(linked, find(linked, "Assets/Prop/Sword/Modeling"))
    logged_in.fail_with(None)
    real = push._default_factory
    opened = []

    def flaky(link, timeout=None):
        opened.append(link)
        if len(opened) == 1:
            raise TrackerError("not this time")
        return real(link, timeout)

    monkeypatch.setattr(push, "_default_factory", flaky)
    outcomes = push_pending(linked)
    assert [o.state for o in outcomes] == ["pending", "posted"]
    assert outcomes[0].message == "not this time"
    assert len(opened) == 2
