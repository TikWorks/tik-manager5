"""The gateway over HTTP: sessions, refusals, uploads, inputs; every request audited."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import socket
import threading
from urllib.parse import urlsplit

import pytest

from tik_gateway import server as server_module
from tik_gateway import service as service_module
from tik_gateway.service import Settings
from tik_manager5.inbox import reject
from tik_manager5.seats import (
    GatewayClient,
    SeatError,
    SeatForbidden,
    SeatRefused,
    SeatUnauthorized,
    SeatUnreachable,
    decode_invitation,
    encode_invitation,
)
from tik_manager5.seats import sandbox as sandbox_module
from tik_manager5.seats.sandbox import Sandbox

from .conftest import run_gateway_cli, start_gateway


def _raw(url: str, method: str, path: str, body: bytes = b"", headers=None):
    parts = urlsplit(url)
    conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        return response.status, json.loads(response.read() or b"{}")
    finally:
        conn.close()


def test_a_refused_body_still_gets_its_answer(gateway):
    """A POST refused before its body was read still gets the refusal, and the connection
    closes: Windows resets a connection closed with unread bytes in it, which lost the
    answer now and then, and a kept-alive connection would read the body as a request."""
    body = json.dumps({"x": "a" * 30000}).encode()
    for _ in range(40):
        assert _raw(gateway.url, "POST", "/v1/work_versions", body)[0] == 401
    parts = urlsplit(gateway.url)
    conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=5)
    try:
        conn.request("POST", "/v1/work_versions", body=body)
        response = conn.getresponse()
        response.read()
        assert response.status == 401
        assert response.getheader("Connection", "").lower() == "close"
    finally:
        conn.close()


def test_health_needs_no_token_and_everything_else_does(gateway):
    status, doc = _raw(gateway.url, "GET", "/v1/health")
    assert status == 200 and doc["service"] == "tik-gateway"
    status, doc = _raw(gateway.url, "GET", "/v1/view")
    assert status == 401 and doc["error"] == "unauthorized"
    status, doc = _raw(gateway.url, "GET", "/v1/view", headers={"Authorization": "Bearer x.y.z"})
    assert status == 401
    rows = gateway.db.audit_rows()
    assert [r["status"] for r in rows] == [200, 401, 401]
    assert rows[0]["action"] == "health"


def test_a_bad_or_reused_invitation_is_refused(invite):
    _seat, invitation = invite("Shots/SH010/anim")
    url, token = decode_invitation(invitation)
    GatewayClient(url).join(token)
    with pytest.raises(SeatUnauthorized):
        GatewayClient(url).join(token)
    with pytest.raises(SeatUnauthorized):
        GatewayClient(url).join("not-a-token")


def test_a_join_that_fails_midway_leaves_the_invitation_for_a_retry(invite, served, monkeypatch):
    """The project folder briefly out of reach while joining must not burn the one-time
    invitation (nor leave a session behind); it still works once, and once only."""
    from tik_gateway.service import GatewayError, GatewayService

    _project, gateway = served
    seat_id, invitation = invite("Shots/SH010/anim")
    url, token = decode_invitation(invitation)

    def unreachable(self, project_id):
        raise GatewayError(500, "internal", "the project is not reachable")

    monkeypatch.setattr(GatewayService, "host", unreachable)
    with pytest.raises(SeatError):
        GatewayClient(url).join(token)
    count = "SELECT COUNT(*) FROM sessions WHERE seat_id = ?"
    assert gateway.db._one(count, (seat_id,))[0] == 0
    monkeypatch.undo()
    GatewayClient(url).join(token)
    assert gateway.db._one(count, (seat_id,))[0] == 1
    with pytest.raises(SeatUnauthorized):
        GatewayClient(url).join(token)


def test_an_idle_connection_is_dropped(gateway, monkeypatch):
    """A client that connects and sends nothing must not hold a server thread forever."""
    import socket

    from tik_gateway.server import _Handler

    monkeypatch.setattr(_Handler, "timeout", 0.3)
    host, port = gateway.server.server_address[:2]
    with socket.create_connection((host, port), timeout=5) as idle:
        assert idle.recv(1) == b""  # the server closed it; before, this timed out


def test_the_invitation_string_round_trips():
    text = encode_invitation("https://gw.example.com/", "abc")
    assert decode_invitation(text) == ("https://gw.example.com", "abc")
    for bad in ("hello", "tik-invite:!!!", "tik-invite:e30"):
        with pytest.raises(ValueError):
            decode_invitation(bad)


def test_a_seat_sees_its_task_and_inputs_only(joined, served):
    seat_id, client = joined
    studio, _gateway = served
    status = client.seat()
    assert [a["path"] for a in status["assignments"]] == ["Shots/SH010/anim"]
    assert studio.rig_pv.id in status["inputs"]
    ids = {r["id"] for r in client.view()["records"]}
    assert studio.anim.id in ids and studio.rig_pv.id in ids
    assert studio.lighting.id not in ids and studio.other_pv.id not in ids
    # Jane's assignment (another seat on the same task) is not Bob's to see
    assert studio.assignment.id not in ids
    assert client.record(studio.shot.id)["id"] == studio.shot.id  # names above the task
    with pytest.raises(SeatForbidden):
        client.record(studio.other_pv.id)
    with pytest.raises(SeatForbidden):
        client.record("not-an-id")
    with pytest.raises(SeatForbidden):
        client.record("01900000-0000-7000-8000-000000000000")  # unknown answers like hidden


def test_uploads_are_checked_and_bound_to_their_target(joined, served, tmp_path):
    _seat_id, client = joined
    studio, gateway = served
    category = studio.category(studio.anim)
    work = client.create_work(category.id, "bob", "blender")
    scene = tmp_path / "a.blend"
    scene.write_text("scene")
    # an upload for another task's work is refused before a byte is stored
    other_work = studio.engine.children(studio.category(studio.lighting, "Lighting").id, "work")[0]
    with pytest.raises(SeatForbidden):
        client.upload(scene, other_work.id, "scene")
    # damaged bytes are refused
    parts = urlsplit(gateway.url)
    conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=5)
    conn.request(
        "POST",
        f"/v1/uploads?target={work['id']}&purpose=scene&name=a.blend",
        body=b"scene",
        headers={"Authorization": f"Bearer {client.access_token}", "X-Tik-Sha256": "0" * 64},
    )
    response = conn.getresponse()
    assert response.status == 400 and json.loads(response.read())["error"] == "damaged"
    conn.close()
    # an upload made for one work cannot be used for another
    other = client.create_work(category.id, "bob2", "blender")
    upload = client.upload(scene, work["id"], "scene")
    with pytest.raises(SeatRefused):
        client._call(
            "POST", "/v1/work_versions", {"work_id": other["id"], "upload_id": upload["upload_id"]}
        )
    # a work version using an input the seat may not see is refused
    with pytest.raises(SeatForbidden):
        client.save_work_version(work["id"], scene, inputs=[studio.other_pv.id])
    record = client.save_work_version(work["id"], scene, inputs=[studio.rig_pv.id])
    assert record["body"]["number"] == 1
    # and a submission with such an input
    cache = tmp_path / "a.abc"
    cache.write_text("cache")
    with pytest.raises(SeatForbidden):
        client.submit(record["id"], [("cache", cache)], "cache", inputs=[studio.other_pv.id])
    answer = client.submit(record["id"], [("cache", cache)], "cache")
    assert answer["state"] == "quarantined"
    assert [s["id"] for s in client.submissions()] == [answer["id"]]


def test_scene_digests_are_reused_until_the_scene_changes(joined, served, tmp_path, monkeypatch):
    _seat_id, client = joined
    studio, _gateway = served
    calls = []
    real_hash = service_module._hash

    def counting(path):
        calls.append(path)
        return real_hash(path)

    monkeypatch.setattr(service_module, "_hash", counting)
    work = client.create_work(studio.category(studio.anim).id, "bob", "blender")
    scene = tmp_path / "a.blend"
    scene.write_bytes(b"first")
    record = client.save_work_version(work["id"], scene)

    def scene_sha() -> str:
        files = client.view()["files"]
        return next(f["sha256"] for f in files if f["record_id"] == record["id"])

    first = hashlib.sha256(b"first").hexdigest()
    assert scene_sha() == first and scene_sha() == first
    client.download(record["id"], "scene", tmp_path / "got.blend")
    assert (tmp_path / "got.blend").read_bytes() == b"first"
    assert len(calls) == 1  # two views and a download read the scene once
    # the scene changes on the studio's side: it is hashed again
    stored = studio.root / record["body"]["scene_path"]
    before = stored.stat().st_mtime_ns
    stored.write_bytes(b"second")
    os.utime(stored, ns=(before + 10**9, before + 10**9))
    assert scene_sha() == hashlib.sha256(b"second").hexdigest()
    assert len(calls) == 2


def test_listing_submissions_reads_the_store_a_fixed_number_of_times(joined, served, tmp_path):
    seat_id, client = joined
    studio, gateway = served
    work = client.create_work(studio.category(studio.anim).id, "bob", "blender")
    scene = tmp_path / "a.blend"
    scene.write_text("scene")
    record = client.save_work_version(work["id"], scene)
    cache = tmp_path / "a.abc"
    cache.write_text("cache")
    project_id = studio.engine.index.records("project")[0].id
    host = gateway.server.service.host(project_id)
    real_refresh = host.index.refresh
    refreshes = []

    def counting():
        refreshes.append(1)
        real_refresh()

    host.index.refresh = counting

    def counts() -> tuple[int, int, list]:
        refreshes.clear()
        status = client.seat()
        seat = len(refreshes)
        refreshes.clear()
        listed = client.submissions()
        assert [s["id"] for s in listed] == [s["id"] for s in status["submissions"]]
        return seat, len(refreshes), listed

    ids = [client.submit(record["id"], [("cache", cache)], "cache")["id"]]
    one = counts()
    assert [s["id"] for s in one[2]] == ids
    for _ in range(3):
        ids.append(client.submit(record["id"], [("cache", cache)], "cache")["id"])
    four = counts()
    assert [s["id"] for s in four[2]] == sorted(ids)
    assert four[:2] == one[:2]  # not once per submission
    # Another machine's change is still seen on the next request.
    studio.engine.refresh()
    reject(studio.engine, ids[0], "wrong frame range")
    states = {s["id"]: s["state"] for s in client.submissions()}
    assert states[ids[0]] == "rejected"
    assert {s["id"]: s["state"] for s in client.seat()["submissions"]} == states


def test_a_seat_cannot_submit_someone_elses_work_version(joined, served, tmp_path):
    _seat_id, client = joined
    studio, _gateway = served
    theirs = next(
        r for r in studio.engine.index.records("work_version") if r.body["author"] == "arda"
    )
    cache = tmp_path / "a.abc"
    cache.write_text("cache")
    with pytest.raises(SeatForbidden):
        client.submit(theirs.id, [("cache", cache)], "cache")


def test_access_tokens_run_out_and_are_refreshed(served, invite, tmp_path):
    studio, gateway = served
    gateway.server.service.settings = Settings(access_lifetime=1)
    _seat, invitation = invite("Shots/SH010/anim")
    url, token = decode_invitation(invitation)
    client = GatewayClient(url)
    answer = client.join(token)
    assert answer["expires_in"] == 1
    import time

    time.sleep(1.1)
    assert client.seat()["seat"]["id"] == answer["seat"]["id"]  # refreshed transparently
    rows = gateway.db.audit_rows(seat_id=answer["seat"]["id"])
    assert "refresh" in {r["action"] for r in rows}


def test_an_ended_assignment_ends_the_session(joined, served):
    seat_id, client = joined
    studio, _gateway = served
    studio.engine.refresh()
    for assignment in studio.engine.index.records("assignment"):
        if assignment.body["principal_id"] == seat_id:
            studio.engine.end_assignment(assignment.id)
    with pytest.raises(SeatForbidden):
        client.view()  # the token still verifies, but the seat sees nothing now
    client.access_token = None
    with pytest.raises(SeatUnauthorized) as err:
        client.view()  # and no new token is issued
    assert err.value.code == "revoked"


def test_rotating_the_key_refuses_every_access_token(joined, served, capsys, tmp_path):
    seat_id, client = joined
    studio, gateway = served
    client.view()
    old_token = client.access_token
    old_key = gateway.db.project(studio.project.id).token_key
    code, out, err = run_gateway_cli(capsys, "rotate-key", studio.root, "--db", gateway.db_path)
    assert code == 0, err
    assert studio.project.id in out
    assert gateway.db.project(studio.project.id).token_key != old_key
    with pytest.raises(SeatUnauthorized):
        GatewayClient(gateway.url, access_token=old_token).view()
    # the session itself is still good: the same client refreshes once and carries on
    assert client.view()["records"] and client.access_token != old_token
    run_gateway_cli(capsys, "rotate-key", studio.root, "--db", gateway.db_path)
    pulled = client.view()["files"][0]
    run_gateway_cli(capsys, "rotate-key", studio.root, "--db", gateway.db_path)
    target = client.download(pulled["record_id"], pulled["role"], tmp_path / "f")
    assert target.is_file()
    # a revoked seat is still refused: by the one refresh, not in a loop
    code, _out, err = run_gateway_cli(capsys, "revoke", seat_id, "--db", gateway.db_path)
    assert code == 0, err
    run_gateway_cli(capsys, "rotate-key", studio.root, "--db", gateway.db_path)
    with pytest.raises(SeatUnauthorized) as refused:
        client.view()
    assert refused.value.code == "revoked"
    code, _out, err = run_gateway_cli(capsys, "rotate-key", "nope", "--db", gateway.db_path)
    assert code == 1 and "does not serve" in err


def test_unknown_paths_and_bad_bodies(joined):
    _seat_id, client = joined
    with pytest.raises(Exception):  # noqa: B017 - 404 without a code reads as "not a gateway"
        client._call("GET", "/v1/nothing")
    with pytest.raises(SeatRefused):
        client._call("POST", "/v1/work_versions", {"work_id": "x"})


def test_list_seats_and_restart(served, invite, capsys, tmp_path):
    from .conftest import run_gateway_cli

    studio, gateway = served
    seat_id, _inv = invite("Shots/SH010/anim", "Assets/hero")
    code, out, _err = run_gateway_cli(capsys, "list-seats", "--db", gateway.db_path, "--json")
    seats = json.loads(out)["seats"]
    assert code == 0 and seats[0]["seat_id"] == seat_id
    assert sorted(seats[0]["tasks"]) == ["Assets/hero", "Shots/SH010/anim"]
    code, out, _err = run_gateway_cli(capsys, "list-seats", studio.root, "--db", gateway.db_path)
    assert "active" in out
    # a second gateway process on the same database serves the same seats
    second = start_gateway(gateway.db_path)
    try:
        assert GatewayClient(second.url).health()["ok"]
    finally:
        second.stop()
    code, _out, err = run_gateway_cli(
        capsys, "invite", studio.root, "--db", gateway.db_path, "--name", "X", "--task", "Nope"
    )
    assert code == 1 and "nothing named" in err


def _self_signed(folder):
    import shutil
    import subprocess

    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("openssl is not installed")
    cert, key = folder / "cert.pem", folder / "key.pem"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1"]
        + ["-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"]
        + ["-keyout", str(key), "-out", str(cert)],
        check=True,
        capture_output=True,
    )
    return cert, key


def test_tls_serves_https_and_a_stalled_handshake_does_not_block_others(tmp_path):
    import socket
    import threading

    from tik_gateway.server import make_server, tls_context

    cert, key = _self_signed(tmp_path)
    server = make_server(tmp_path / "g.sqlite3", "127.0.0.1", 0, tls=tls_context(cert, key))
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    thread.daemon = True
    thread.start()
    try:
        assert server.url.startswith("https://")
        host, port = server.server_address[:2]
        stalled = socket.create_connection((host, port))  # connects, never says hello
        try:
            client = GatewayClient(server.url, cafile=str(cert), timeout=5)
            assert client.health()["ok"] is True
        finally:
            stalled.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
        server.db.close()


def _answer_every_connection_with(reply: bytes, stall: bool = False) -> str:
    """A server on a free port that answers anything with ``reply`` and hangs up (or, with
    ``stall``, keeps the connection open and says nothing more)."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)
    held = []

    def serve() -> None:
        while True:
            conn, _ = sock.accept()
            conn.recv(65536)
            conn.sendall(reply)
            if stall:
                held.append(conn)
            else:
                conn.close()

    threading.Thread(target=serve, daemon=True).start()
    return f"http://127.0.0.1:{sock.getsockname()[1]}"


_CUT_OFF = b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{"ok"'


@pytest.mark.parametrize("reply", [b"SSH-2.0-x\r\n", _CUT_OFF])
def test_a_reply_that_is_not_http_or_is_cut_off_is_unreachable(reply):
    url = _answer_every_connection_with(reply)
    with pytest.raises(SeatUnreachable):
        GatewayClient(url, timeout=2).health()


def test_a_download_that_stalls_midway_is_unreachable_and_leaves_nothing(tmp_path):
    url = _answer_every_connection_with(_CUT_OFF, stall=True)
    client = GatewayClient(url, access_token="t", timeout=0.5)
    target = tmp_path / "in" / "plate.exr"
    with pytest.raises(SeatUnreachable, match="broke off"):
        client.download("rec", "scene", target)
    assert list(target.parent.iterdir()) == []


def _get_file(url: str, token: str):
    parts = urlsplit(url)
    conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=5)
    conn.request("GET", "/v1/files/rec?role=cache", headers={"Authorization": f"Bearer {token}"})
    return conn, conn.getresponse()


def test_a_file_that_fails_while_served_never_gets_a_second_answer(
    joined, served, tmp_path, monkeypatch
):
    """A file purged after it was checked is a clean 404; one that fails or shrinks after
    the headers went out ends the connection short instead of writing a 500 into its body
    and keeping a connection that is out of step."""
    _seat_id, client = joined
    _studio, gateway = served
    service = gateway.server.service
    stored = tmp_path / "cache.abc"
    stored.write_bytes(b"x" * 100)
    found = []
    monkeypatch.setattr(service, "file", lambda session, record_id, role: found[-1])
    # purged since the check: nothing but a 404 is sent
    found.append((tmp_path / "gone.abc", "0" * 64, 10))
    conn, response = _get_file(gateway.url, client.access_token)
    assert response.status == 404 and json.loads(response.read())["error"] == "not_found"
    conn.close()
    # shrank since the check: the body ends short and the connection closes
    found.append((stored, "0" * 64, 1000))
    conn, response = _get_file(gateway.url, client.access_token)
    assert response.status == 200
    with pytest.raises(http.client.IncompleteRead) as caught:
        response.read()
    assert caught.value.partial == b"x" * 100
    conn.close()
    # a read that fails midway: the connection closes, no 500 follows in the body
    real_open = open

    class Failing:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.handle.close()

        def read(self, n):
            if self.handle.tell():
                raise OSError(5, "Input/output error")
            return self.handle.read(10)

    def failing_open(path, *args, **kwargs):
        handle = real_open(path, *args, **kwargs)
        return Failing(handle) if path == stored else handle

    monkeypatch.setattr(server_module, "open", failing_open, raising=False)
    found.append((stored, "0" * 64, 100))
    conn, response = _get_file(gateway.url, client.access_token)
    assert response.status == 200
    with pytest.raises(http.client.IncompleteRead) as caught:
        response.read()
    assert caught.value.partial == b"x" * 10
    conn.close()
    assert all(r["status"] != 500 for r in gateway.db.audit_rows())


def test_a_pull_through_the_gateway_remembers_what_it_downloaded(joined, tmp_path, monkeypatch):
    # download() dates the checked bytes past the racy window before they land, so the
    # sandbox trusts their stamp at once and the next pull reads nothing again.
    _seat_id, client = joined
    box = Sandbox(tmp_path / "box", "seat1")
    first = box.pull(client)
    assert first.downloaded
    assert sorted(box._load_pulled()) == sorted(first.downloaded)
    hashed = []
    monkeypatch.setattr(sandbox_module, "_sha256", lambda path: hashed.append(path))
    second = box.pull(client)
    assert not second.downloaded and second.unchanged == len(first.downloaded)
    assert hashed == []
    # an edit right after the download gets the current time, never the back-dated one
    edited = box.root / first.downloaded[0]
    before = edited.stat()
    edited.write_bytes(b"x" * before.st_size)
    assert edited.stat().st_mtime_ns != before.st_mtime_ns
