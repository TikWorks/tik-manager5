"""The hub's methods: ``inbox.*`` over a project, ``seat.status`` over this machine's seats."""

from __future__ import annotations

import pytest

from tests.seat_world import UploadedFile
from tik_manager5.cli import main as tik_main
from tik_manager5.engine import Principal
from tik_manager5.inbox import SubmittedFile, submit
from tik_manager5.sidecar.api import Dispatcher, SidecarApi
from tik_manager5.sidecar.errors import INBOX_ERROR


@pytest.fixture
def hub(studio):
    api = SidecarApi(Principal("arda", "Arda", "user"), host="studio")
    handle = api.attach(studio.engine).handle
    rpc = Dispatcher(api)

    def call(name, **params):
        return rpc.call(name, {"handle": handle, **params})

    return rpc, call


def _submission(studio, tmp_path, text="a good cache"):
    seat = studio.seat_engine()
    work = seat.create_work(studio.category(studio.anim).id, "jane", "blender")
    scene = tmp_path / "jane.blend"
    scene.write_text("an animated shot")
    wv = seat.new_work_version(work.id, UploadedFile(scene))
    cache = tmp_path / "jane.abc"
    cache.write_text(text)
    return submit(seat, wv.id, [SubmittedFile("cache", cache)], "cache", service=studio.engine)


def test_inbox_list_get_validate_accept(hub, studio, tmp_path, plugin_dir):
    rpc, call = hub
    sub = _submission(studio, tmp_path)
    (item,) = call("inbox.list")["submissions"]
    assert item["id"] == sub.id and item["state"] == "quarantined"
    assert item["submitted_by_name"] == "Jane Doe" and item["work_name"].endswith("_jane")
    assert call("inbox.list", states=["live"])["submissions"] == []
    detail = call("inbox.get", submission_id=sub.id)
    assert detail["record"]["id"] == sub.id and detail["validation"] is None

    with pytest.raises(Exception) as err:
        call("inbox.accept", submission_id=sub.id)
    assert Dispatcher._error(err.value, "inbox.accept")["code"] == INBOX_ERROR

    answer = call("inbox.validate", submission_id=sub.id, plugin_dirs=[str(plugin_dir)])
    assert answer["report"]["ok"] and answer["submission"]["state"] == "validated"
    accepted = call("inbox.accept", submission_id=sub.id)
    assert accepted["submission"]["state"] == "live"
    assert accepted["publish_version"]["body"]["submission"]["id"] == sub.id


def test_inbox_reject(hub, studio, tmp_path):
    _rpc, call = hub
    sub = _submission(studio, tmp_path)
    rejected = call("inbox.reject", submission_id=sub.id, reason="Wrong frame range")
    assert rejected["state"] == "rejected" and rejected["reason"] == "Wrong frame range"


def test_seat_status_reports_each_joined_seat(invite, served, capsys, tmp_path):
    rpc = Dispatcher(SidecarApi(Principal("bob", "Bob", "user"), host="laptop"))
    assert rpc.call("seat.status", {}) == {"seats": []}
    seat_id, invitation = invite("Shots/SH010/anim")
    assert tik_main(["seat", "join", invitation, "--sandbox", str(tmp_path / "sb")]) == 0
    capsys.readouterr()
    (seat,) = rpc.call("seat.status", {})["seats"]
    assert seat["state"] == "connected" and seat["seat_id"] == seat_id and seat["default"]
    assert [a["path"] for a in seat["assignments"]] == ["Shots/SH010/anim"]
    assert "refresh_token" not in seat
    unchecked = rpc.call("seat.status", {"check": False})["seats"][0]
    assert unchecked["state"] == "unchecked"
    _studio, gateway = served
    gateway.db.revoke_seat(seat_id)
    assert rpc.call("seat.status", {})["seats"][0]["state"] == "revoked"


def test_assignments_list_by_task_and_ended(hub, studio):
    rpc, call = hub
    (assignment,) = call("assignments.list")["assignments"]
    assert assignment["id"] == studio.assignment.id
    assert assignment["task_id"] == studio.anim.id
    assert assignment["task_path"] == "Shots/SH010/anim"
    assert (assignment["principal_name"], assignment["principal_type"]) == ("Jane Doe", "external")
    assert assignment["email"] == "jane@example.com" and not assignment["ended"]
    assert "submit" in assignment["capabilities"]
    assert call("assignments.list", task_id=studio.anim.id)["assignments"] == [assignment]
    assert call("assignments.list", task_id=studio.lighting.id)["assignments"] == []
    with pytest.raises(Exception) as err:
        call("assignments.list", task_id=studio.shot.id)
    assert Dispatcher._error(err.value, "assignments.list")["code"] == -32602

    studio.engine.end_assignment(studio.assignment.id)
    assert call("assignments.list", task_id=studio.anim.id)["assignments"] == []
    (ended,) = call("assignments.list", task_id=studio.anim.id, include_ended=True)["assignments"]
    assert ended["ended"] and ended["id"] == studio.assignment.id
