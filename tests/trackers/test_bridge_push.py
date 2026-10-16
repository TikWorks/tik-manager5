"""A publish from a DCC panel says what Kitsu got, in the same result as the publish."""

from __future__ import annotations

from tests.bridge.conftest import FakeHandler
from tik_bridge.session import Session, open_engine
from tik_manager5.trackers import link_project

from .conftest import sync


def test_panel_publish_reports_the_kitsu_comment(tmp_path, logged_in):
    engine = open_engine(str(tmp_path), user="arda")
    engine.create_project("Sintel")
    link_project(
        engine,
        "kitsu",
        logged_in.url,
        logged_in.project["id"],
        "Sintel Shorts",
        publish_status="Waiting For Approval",
    )
    assert sync(engine).failed == []
    engine.refresh()
    (category,) = [
        c
        for c in engine.index.records("category")
        if engine.index.label(c.id) == "Animation" and engine.index.label(c.parent_id) == "SH0010"
    ]
    session = Session(engine, FakeHandler(), launcher=lambda args, env: None)
    assert session.new_work(category.id, "main", "first").ok

    result = session.publish("blocking pass")

    assert result.ok, result.message
    assert result.details[-1] == (
        "Kitsu: Posted to Kitsu (Waiting For Approval). Uploaded the thumbnail."
    )
    (comment,) = logged_in.comments
    assert "blocking pass" in comment["text"]
    assert logged_in.status_name(comment["task_status_id"]) == "Waiting For Approval"
    (preview,) = logged_in.previews
    assert preview["comment_id"] == comment["id"] and preview["revision"] == 1
    assert preview["status"] == "ready"


def test_the_publish_window_offers_the_task_status_and_the_artist_picks(tmp_path, logged_in):
    from tik_manager5.trackers.auto import auto_sync

    engine = open_engine(str(tmp_path), user="arda")
    engine.create_project("Sintel")
    link_project(
        engine,
        "kitsu",
        logged_in.url,
        logged_in.project["id"],
        "Sintel Shorts",
        publish_status="Waiting For Approval",
    )
    assert auto_sync(engine).state == "synced"
    engine.refresh()
    (category,) = [
        c
        for c in engine.index.records("category")
        if engine.index.label(c.id) == "Animation" and engine.index.label(c.parent_id) == "SH0010"
    ]
    session = Session(engine, FakeHandler(), launcher=lambda args, env: None)
    assert session.new_work(category.id, "main", "first").ok

    (choice,) = session.publish_plan()["trackers"]
    assert choice["tracker"] == "kitsu" and choice["task"] == "Animation"
    assert choice["status"] == "Work In Progress"
    assert choice["default"] == "Waiting For Approval"
    assert "Done" not in choice["statuses"] and "Work In Progress" in choice["statuses"]

    result = session.publish("first pass", tracker={"kitsu": ""})  # leave the status
    assert result.ok, result.message
    (comment,) = logged_in.comments
    assert logged_in.status_name(comment["task_status_id"]) == "Work In Progress"
    assert engine.publish_options == {}

    result = session.publish("supervisor pass", tracker={"kitsu": "Done"})
    assert result.ok, result.message
    assert "Done is for supervisors" in result.details[-1]
    assert logged_in.status_name(logged_in.comments[-1]["task_status_id"]) == "Work In Progress"
