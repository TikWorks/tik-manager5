"""The whole path: a gateway on port 0, a freelancer invited, pulls only their task, is
refused another (403, audited), saves a work version, submits a publish; the studio
validates and accepts it and it is live; revoking stops further access (decision 0007)."""

from __future__ import annotations

import json

import pytest

from tests.seat_world import PLUGINS
from tik_manager5.cli import main as tik_main
from tik_manager5.engine import Engine, Principal
from tik_manager5.inbox import get_submission
from tik_manager5.seats import GatewayClient, SeatForbidden, SeatProfiles, SeatUnauthorized

from .conftest import run_gateway_cli


def tik(capsys, *argv) -> tuple[int, str, str]:
    code = tik_main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def test_a_freelancer_from_invitation_to_live_publish_to_revoked(served, invite, capsys, tmp_path):
    studio, gateway = served
    seat_id, invitation = invite("Shots/SH010/anim")
    sandbox = tmp_path / "freelancer"

    # The freelancer joins and pulls: only the assigned task and its inputs arrive.
    code, out, err = tik(capsys, "seat", "join", invitation, "--sandbox", sandbox)
    assert code == 0, err
    assert "Joined 'Show'" in out
    assert SeatProfiles().get().refresh_token  # kept in the user's seats file only

    code, out, err = tik(capsys, "seat", "pull", "--json")
    assert code == 0, err
    pulled = json.loads(out)
    rig_path = studio.rig_pv.body["elements"][0]["path"]
    assert rig_path in pulled["downloaded"]  # the input the shot depends on
    assert (sandbox / rig_path).read_text() == "rig cache"
    other_path = studio.other_pv.body["elements"][0]["path"]
    assert not (sandbox / other_path).exists()  # another task's publish never arrives
    mirror = Engine.open(sandbox, Principal(seat_id, "", "external"), host="mirror")
    mirrored = {r.id for r in mirror.index.records()}
    assert studio.anim.id in mirrored and studio.lighting.id not in mirrored
    assert tik(capsys, "seat", "pull", "--json")[0] == 0  # a second pull fetches nothing new

    # Another task is refused, and the refusal is in the audit log.
    profile = SeatProfiles().get()
    client = GatewayClient(profile.url, refresh_token=profile.refresh_token)
    with pytest.raises(SeatForbidden):
        client.record(studio.lighting.id)
    with pytest.raises(SeatForbidden):
        client.download(studio.other_pv.id, "cache", tmp_path / "stolen.abc")
    refused = [r for r in gateway.db.audit_rows(seat_id=seat_id) if r["status"] == 403]
    assert {r["target"] for r in refused} == {studio.lighting.id, studio.other_pv.id}
    assert {r["action"] for r in refused} == {"read", "read_files"}
    reads = [r for r in gateway.db.audit_rows(seat_id=seat_id) if r["action"] == "read_files"]
    assert any(r["status"] == 200 and r["target"] == studio.rig_pv.id for r in reads)

    # A work version, saved through the gateway.
    scene = tmp_path / "shot.blend"
    scene.write_text("Bob's animation")
    code, out, err = tik(
        capsys,
        "seat",
        "save",
        "Shots/SH010/anim/Animation",
        scene,
        "--work",
        "bob",
        "--dcc",
        "blender",
        "--input",
        studio.rig_pv.id,
        "--json",
    )
    assert code == 0, err
    work_version = json.loads(out)
    assert work_version["body"]["author"] == seat_id
    assert work_version["body"]["inputs"] == [studio.rig_pv.id]
    assert (studio.root / work_version["body"]["scene_path"]).read_text() == "Bob's animation"

    # A publish becomes a submission: quarantined in the studio's inbox.
    cache = tmp_path / "shot.abc"
    cache.write_text("Bob's cache")
    code, out, err = tik(
        capsys,
        "seat",
        "submit",
        work_version["id"],
        "--element",
        f"cache={cache}",
        "--notes",
        "first pass",
        "--json",
    )
    assert code == 0, err
    submission_id = json.loads(out)["id"]
    assert json.loads(out)["state"] == "quarantined"

    # The studio validates (the 0006 workflow, on the studio machine) and accepts.
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    (plugins / "checks.py").write_text(PLUGINS, encoding="utf-8")
    code, out, err = tik(capsys, "inbox", "list", studio.root)
    assert code == 0 and submission_id[:18] in out and "quarantined" in out
    code, out, err = tik(
        capsys,
        "inbox",
        "validate",
        studio.root,
        submission_id[:18],
        "--plugins",
        plugins,
        "--no-entry-points",
    )
    assert code == 0, out + err
    assert "Validated" in out
    code, out, err = tik(capsys, "inbox", "accept", studio.root, submission_id, "--user", "lead")
    assert code == 0, err
    assert "is live" in out

    studio.engine.refresh()
    submission = get_submission(studio.engine, submission_id)
    assert submission.state == "live"
    live = studio.engine.get(submission.ingest.publish_version_id)
    assert live.body["submission"]["submitted_by"] == seat_id
    assert live.body["submission"]["accepted_by"] == "lead"
    assert live.body["author"] == seat_id
    publish = studio.engine.publish_of(work_version["parent_id"])
    assert studio.engine.resolve(publish.id).id == live.id

    # The freelancer sees it live, and pulls the live publish version.
    code, out, err = tik(capsys, "seat", "status")
    assert code == 0 and f"{submission_id}  live" in out
    code, out, err = tik(capsys, "seat", "pull", "--json")
    assert any("publish" in p for p in json.loads(out)["downloaded"])

    # The job ends: the seat is revoked and every further request is refused.
    code, out, err = run_gateway_cli(capsys, "revoke", seat_id, "--db", gateway.db_path)
    assert code == 0 and "1 assignment(s) ended" in out
    code, out, err = tik(capsys, "seat", "status")
    assert code == 1 and "revoked" in err
    with pytest.raises(SeatUnauthorized) as refused_after:
        client.view()
    assert refused_after.value.code == "revoked"
    studio.engine.refresh()
    assert all(
        studio.engine.index.is_deleted(a.id)
        for a in studio.engine.index.records("assignment")
        if a.body["principal_id"] == seat_id
    )

    # Everything above is in the audit log, as JSON lines.
    out_file = tmp_path / "audit.jsonl"
    code, _out, err = run_gateway_cli(
        capsys, "audit", "export", "--db", gateway.db_path, "--seat", seat_id, "--out", out_file
    )
    assert code == 0
    rows = [json.loads(line) for line in out_file.read_text().splitlines()]
    actions = {r["action"] for r in rows}
    assert {"read", "read_files", "new_work_version", "create_submission"} <= actions
    assert rows[-1]["status"] == 401 and rows[-1]["outcome"] == "revoked"
    assert [r["seq"] for r in rows] == sorted(r["seq"] for r in rows)


def test_leaving_a_seat_forgets_its_login_and_keeps_its_files(invite, capsys, tmp_path):
    _seat_id, invitation = invite("Shots/SH010/anim", name="Jane Doe")
    sandbox = tmp_path / "jane"
    assert tik(capsys, "seat", "join", invitation, "--sandbox", sandbox, "--alias", "show")[0] == 0
    assert tik(capsys, "seat", "pull")[0] == 0
    scene = tmp_path / "shot.blend"
    scene.write_text("scene")
    args = ("Shots/SH010/anim/Animation", scene, "--work", "jane", "--dcc", "blender")
    code, _, err = tik(capsys, "seat", "save", *args)
    assert code == 0, err
    code, _, err = tik(capsys, "seat", "leave")
    assert code == 1 and "jane v001" in err and "--yes" in err
    assert SeatProfiles().get("show").refresh_token
    code, out, err = tik(capsys, "seat", "leave", "show", "--yes")
    assert code == 0, err
    assert str(sandbox) in out and "new invitation" in out
    assert SeatProfiles().all() == [] and "refresh_token" not in SeatProfiles().path.read_text()
    assert (sandbox / ".tik").is_dir()
    code, _, err = tik(capsys, "seat", "leave", "show")
    assert code == 1 and "no seat 'show'" in err


def test_leaving_needs_no_yes_once_the_newest_is_submitted(invite, capsys, tmp_path):
    for alias in ("jane", "john"):
        invitation = invite("Shots/SH010/anim", name=alias)[1]
        args = (invitation, "--alias", alias, "--sandbox", tmp_path / alias)
        assert tik(capsys, "seat", "join", *args)[0] == 0
        assert tik(capsys, "seat", "pull", "--seat", alias)[0] == 0
    code, _, err = tik(capsys, "seat", "leave")
    assert code == 1 and "say which seat to leave: jane, john" in err
    scene = tmp_path / "shot.blend"
    scene.write_text("scene")
    ids = []
    for _ in range(2):  # v001 is never submitted, v002 is: nothing newer is left behind
        args = ("Shots/SH010/anim/Animation", scene, "--work", "jane", "--dcc", "blender")
        code, out, err = tik(capsys, "seat", "save", *args, "--seat", "jane", "--json")
        assert code == 0, err
        ids.append(json.loads(out)["id"])
    submit = ("submit", ids[1], "--element", f"scene={scene}", "--seat", "jane")
    code, _, err = tik(capsys, "seat", *submit)
    assert code == 0, err
    code, _, err = tik(capsys, "seat", "leave", "jane")
    assert code == 0, err
    assert [p.alias for p in SeatProfiles().all()] == ["john"]
