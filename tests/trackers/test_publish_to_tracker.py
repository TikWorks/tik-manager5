"""Publishing to the tracker (TM5-144): the thumbnail and preview uploaded with the post,
the post made as the publishing person, the statuses an artist may pick, and the task's
status remembered at sync."""

from __future__ import annotations

import pytest

from tik_manager5.core.annotations import tracker_field
from tik_manager5.trackers import link_project, require_link
from tik_manager5.trackers.kitsu import KitsuTracker
from tik_manager5.trackers.links import record_link
from tik_manager5.trackers.port import TrackerUnavailable
from tik_manager5.trackers.push import (
    allowed_statuses,
    pending_publish_versions,
    publish_choices,
    push_pending,
)

from .fake_kitsu import _png
from .test_ftrack_and_flow import _apply, linked_to, tracked  # noqa: F401 - fixtures
from .test_sync import find, sync


def publish_with_media(engine, category, notes="ready for review"):
    """A publish with a scene, a preview movie and a thumbnail."""
    root = engine.project_root
    scene, movie, picture = root / "scene.ma", root / "playblast.mp4", root / "thumb.png"
    scene.write_text("scene")
    movie.write_bytes(b"\x00\x00\x00\x18ftypmp42 fake movie")
    picture.write_bytes(_png())
    _work, work_version, _created = engine.create_work_from_file(category.id, "main", scene, "maya")

    def extract(directory):
        out = []
        for role, source in (("scene", scene), ("preview", movie)):
            target = directory / source.name
            target.write_bytes(source.read_bytes())
            out.append((role, target))
        return out

    return engine.publish(work_version.id, extract, "scene", notes=notes, thumbnail=picture)


def marker(engine, record_id, name="kitsu"):
    engine.refresh()
    return engine.index.value(record_id, tracker_field(name))


def test_kitsu_gets_the_movie_as_a_preview_revision_posted_as_the_artist(linked, logged_in):
    sync(linked)
    project = linked.index.records("project")[0]
    bot = next(p for p in logged_in.data["persons"] if p.get("is_bot"))
    linked.create_principal(project.id, "arda", "user", bot["email"])
    publish_version = publish_with_media(linked, find(linked, "Shots/SQ010/SH0010/Animation"))

    (comment,) = logged_in.comments
    assert comment["person_id"] == bot["id"]  # posted for the artist, by a manager's login
    (preview,) = logged_in.previews
    assert preview["comment_id"] == comment["id"]
    assert preview["revision"] == 1 and preview["filename"] == "playblast.mp4"
    shot = logged_in.find("SH0010")
    assert shot["preview_file_id"] == preview["id"]
    assert linked.publish_messages[-1].endswith("Uploaded the movie and thumbnail.")
    assert marker(linked, publish_version.id)["media"] == ["movie", "thumbnail"]


def test_a_failed_upload_keeps_the_post_and_retries_only_the_media(linked, logged_in, monkeypatch):
    sync(linked)

    def down(self, posted, **kwargs):
        raise TrackerUnavailable("Kitsu's storage is down")

    with monkeypatch.context() as patch:
        patch.setattr(KitsuTracker, "attach_media", down)
        publish_version = publish_with_media(linked, find(linked, "Assets/Prop/Sword/Modeling"))
    assert "The preview was not uploaded yet" in linked.publish_messages[-1]
    found = marker(linked, publish_version.id)
    assert (found["state"], found["media"]) == ("posted", "pending")
    assert [r.id for r in pending_publish_versions(linked)] == [publish_version.id]

    (outcome,) = push_pending(linked)
    assert outcome.state == "posted" and "Uploaded the movie and thumbnail" in outcome.message
    assert len(logged_in.comments) == 1 and len(logged_in.previews) == 1
    assert marker(linked, publish_version.id)["media"] == ["movie", "thumbnail"]
    assert pending_publish_versions(linked) == []


def test_a_pending_push_keeps_the_artists_status(linked, logged_in):
    sync(linked)
    linked.publish_options = {"tracker": {"kitsu": "Retake"}}
    logged_in.fail_with(503)
    try:
        publish_version = publish_with_media(linked, find(linked, "Assets/Prop/Sword/Modeling"))
    finally:
        linked.publish_options = {}
    assert marker(linked, publish_version.id)["status_choice"] == "Retake"
    logged_in.fail_with(None)
    (outcome,) = push_pending(linked)
    assert outcome.state == "posted"
    assert logged_in.status_name(logged_in.comments[-1]["task_status_id"]) == "Retake"


def test_statuses_artists_may_set(linked):
    found = ["Todo", "Work In Progress", "Waiting For Approval", "Approved", "Final", "Done"]
    assert allowed_statuses(linked, found) == ["Todo", "Work In Progress", "Waiting For Approval"]
    linked.set_setting("publish", "tracker_statuses", "work in progress; Final")
    assert allowed_statuses(linked, found) == ["Work In Progress", "Final"]


def test_sync_remembers_each_task_status(linked, logged_in):
    from tik_manager5.trackers.auto import auto_sync

    auto_sync(linked)
    modeling = find(linked, "Assets/Character/Hero/Modeling")
    assert record_link(linked.index, modeling, "kitsu").status == "Work In Progress"
    task = logged_in.task("Hero", "Modeling")
    retake = next(s for s in logged_in.data["task_status"] if s["name"] == "Retake")
    task["task_status_id"] = retake["id"]
    logged_in.changed()
    status = auto_sync(linked)
    assert status.counts["update"] == 1
    linked.refresh()
    assert record_link(linked.index, linked.get(modeling.id), "kitsu").status == "Retake"

    scene = linked.project_root / "scene.ma"
    scene.write_text("scene")
    _w, work_version, _c = linked.create_work_from_file(modeling.id, "main", scene, "maya")
    (choice,) = publish_choices(linked, work_version.id)
    assert choice == {
        "tracker": "kitsu",
        "label": "Kitsu",
        "task_id": task["id"],
        "task": "Modeling",
        "status": "Retake",
        "statuses": ["Todo", "Work In Progress", "Waiting For Approval", "Retake"],
        "default": "",
    }


def test_ftrack_and_flow_get_the_thumbnail_movie_and_author(linked_to, tracked):  # noqa: F811
    _apply(linked_to, tracked.name)
    project = linked_to.index.records("project")[0]
    linked_to.create_principal(project.id, "arda", "user", "arda@studio.test")
    publish_version = publish_with_media(linked_to, find(linked_to, "Shots/SQ010/SH0010/Animation"))
    assert linked_to.publish_messages[-1].endswith("Uploaded the movie and thumbnail.")
    found = marker(linked_to, publish_version.id, tracked.name)
    assert found["media"] == ["movie", "thumbnail"]
    fake = tracked.fake
    if tracked.name == "flow":
        number = int(found["version_id"].split(":")[1])
        assert {f for (v, f) in fake.uploads if v == number} == {"image", "sg_uploaded_movie"}
        version = next(v for v in fake.db["Version"] if v["id"] == number)
        assert version["image"]["name"] == "thumbnail.png"
        assert version["user"] == {"type": "HumanUser", "id": fake.user["id"]}
    else:
        version = next(v for v in fake.db["AssetVersion"] if v["id"] == found["version_id"])
        components = [c for c in fake.db["FileComponent"] if c["version_id"] == version["id"]]
        assert sorted(c["name"] for c in components) == ["ftrackreview-mp4", "thumbnail"]
        assert version["thumbnail_id"] in {c["id"] for c in components}
        assert len(fake.db["ComponentLocation"]) == 2


@pytest.mark.parametrize("missing", ["thumbnail", "movie"])
def test_only_what_exists_is_uploaded(linked, logged_in, missing):
    sync(linked)
    category = find(linked, "Shots/SQ010/SH0010/Animation")
    root = linked.project_root
    scene = root / "scene.ma"
    scene.write_text("scene")
    _w, work_version, _c = linked.create_work_from_file(category.id, "main", scene, "maya")
    picture = root / "thumb.png"
    picture.write_bytes(_png())
    movie = root / "playblast.mov"
    movie.write_bytes(b"movie")

    def extract(directory):
        out = [("scene", directory / "scene.ma")]
        out[0][1].write_text("scene")
        if missing != "movie":
            (directory / "playblast.mov").write_bytes(movie.read_bytes())
            out.append(("preview", directory / "playblast.mov"))
        return out

    linked.publish(
        work_version.id,
        extract,
        "scene",
        notes="n",
        thumbnail=None if missing == "thumbnail" else picture,
    )
    (preview,) = logged_in.previews
    assert preview["filename"] == ("playblast.mov" if missing == "thumbnail" else "thumbnail.png")


def test_unlinked_link_is_left_alone(linked, logged_in):
    link = require_link(linked)
    link_project(linked, "kitsu", link.url, link.project_id, push_on_publish=False)
    sync(linked)
    publish_with_media(linked, find(linked, "Shots/SQ010/SH0010/Animation"))
    assert logged_in.previews == [] and logged_in.comments == []
