"""The relay service: numbers, idempotent retries, signatures, restarts and concurrency."""

from __future__ import annotations

import http.client
import json
import multiprocessing
import socket
import threading
from urllib.parse import urlsplit

import pytest

from tik_manager5.core.ids import new_id
from tik_manager5.relay import protocol
from tik_manager5.relay.client import RelayClient, check_url
from tik_manager5.relay.errors import RelayRefused, RelayRejected, RelayUnreachable
from tik_relay.server import RelayDb

from .conftest import start_relay


def _raw_post(url: str, path: str, raw: bytes, headers: dict[str, str]) -> tuple[int, dict]:
    parts = urlsplit(url)
    conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=5)
    try:
        conn.request(
            "POST", path, body=raw, headers={"Content-Type": "application/json", **headers}
        )
        response = conn.getresponse()
        return response.status, json.loads(response.read() or b"{}")
    finally:
        conn.close()


def test_numbers_are_consecutive_per_stream(client):
    a, b = new_id(), new_id()
    assert [client.claim(a, "tok") for _ in range(3)] == [1, 2, 3]
    assert client.claim(b, "tok") == 1  # streams are independent
    assert client.status(a)["stream"] == {"stream": a, "last": 3, "claimed": 3, "abandoned": 0}
    assert client.status()["streams"] == 2


def test_hint_starts_above_what_the_machine_already_sees(client):
    stream = new_id()
    assert client.claim(stream, "tok", hint=5) == 6
    assert client.claim(stream, "tok", hint=2) == 7  # a lower hint never goes back
    assert client.claim(stream, "tok", hint=7) == 8


def test_retry_with_the_same_request_id_gets_the_same_number(client):
    stream, request = new_id(), new_id()
    assert client.claim(stream, "tok", request_id=request) == 1
    assert client.claim(stream, "tok", request_id=request) == 1  # a replayed request
    assert client.claim(stream, "tok") == 2  # nothing was burnt
    with pytest.raises(RelayRefused) as err:
        client.claim(stream, "someone-else", request_id=request)
    assert err.value.code == "request_reused"


def test_replayed_body_is_answered_alike(relay, project_secret):
    project_id, secret = project_secret
    body = {
        "op": "claim",
        "project": project_id,
        "stream": "s",
        "owner_token": "t",
        "hint": 0,
        "request_id": "r1",
    }
    raw = protocol.encode(body)
    headers = {
        protocol.PROJECT_HEADER: project_id,
        protocol.SIGNATURE_HEADER: protocol.sign(secret, raw),
    }
    first = _raw_post(relay.url, "/v1/claim", raw, headers)
    again = _raw_post(relay.url, "/v1/claim", raw, headers)
    assert first == (200, {"stream": "s", "number": 1, "replayed": False})
    assert again == (200, {"stream": "s", "number": 1, "replayed": True})


def test_bad_signature_is_rejected(relay, project_secret):
    project_id, _secret = project_secret
    wrong = RelayClient(relay.url, project_id, "not-the-secret")
    with pytest.raises(RelayRejected, match="does not accept this project's secret"):
        wrong.claim(new_id(), "tok")
    unknown = RelayClient(relay.url, "no-such-project", "whatever")
    with pytest.raises(RelayRejected):
        unknown.status()
    assert relay.server.db.status(project_id)["streams"] == 0  # nothing was claimed


def test_unsigned_tampered_and_mismatched_requests_are_refused(relay, project_secret):
    project_id, secret = project_secret
    body = {"op": "claim", "project": project_id, "stream": "s", "owner_token": "t",
            "request_id": "r"}  # fmt: skip
    raw = protocol.encode(body)
    signed = {protocol.PROJECT_HEADER: project_id}
    assert _raw_post(relay.url, "/v1/claim", raw, signed)[0] == 401  # no signature
    good = {**signed, protocol.SIGNATURE_HEADER: protocol.sign(secret, raw)}
    tampered = raw.replace(b'"s"', b'"x"')
    assert _raw_post(relay.url, "/v1/claim", tampered, good)[0] == 401
    # A body signed for one op cannot be sent to another.
    status, doc = _raw_post(relay.url, "/v1/abandon", raw, good)
    assert (status, doc["error"]) == (400, "bad_request")
    # Nor for another project.
    other = relay.server.db.add_project("proj-2")
    raw2 = protocol.encode({**body, "project": project_id})
    hdr2 = {
        protocol.PROJECT_HEADER: "proj-2",
        protocol.SIGNATURE_HEADER: protocol.sign(other, raw2),
    }
    assert _raw_post(relay.url, "/v1/claim", raw2, hdr2)[0] == 400
    assert relay.server.db.status(project_id)["streams"] == 0


def test_oversized_and_unknown_requests(relay, project_secret):
    project_id, secret = project_secret
    raw = b"x" * (protocol.MAX_BODY + 1)
    headers = {
        protocol.PROJECT_HEADER: project_id,
        protocol.SIGNATURE_HEADER: protocol.sign(secret, raw),
    }
    assert _raw_post(relay.url, "/v1/claim", raw, headers)[0] == 413
    assert _raw_post(relay.url, "/v1/nothing", b"{}", headers)[0] == 404
    bad = protocol.encode({"op": "claim", "project": project_id, "stream": "s", "hint": -1,
                           "owner_token": "t", "request_id": "r"})  # fmt: skip
    hdr = {**headers, protocol.SIGNATURE_HEADER: protocol.sign(secret, bad)}
    status, doc = _raw_post(relay.url, "/v1/claim", bad, hdr)
    assert (status, doc["error"]) == (400, "bad_request")


def test_a_refused_body_still_gets_its_answer(relay, project_secret):
    """Refused before its body was read, a request still gets the refusal: Windows resets a
    connection closed with unread bytes in it, which lost the answer now and then."""
    project_id, secret = project_secret
    raw = b"x" * (protocol.MAX_BODY + 1)
    headers = {
        protocol.PROJECT_HEADER: project_id,
        protocol.SIGNATURE_HEADER: protocol.sign(secret, raw),
    }
    for _ in range(40):
        assert _raw_post(relay.url, "/v1/claim", raw, headers)[0] == 413
        assert _raw_post(relay.url, "/v1/nothing", b"{}" * 2000, headers)[0] == 404


def test_a_refused_body_is_not_read_as_the_next_request(relay, project_secret):
    """A 404 before the body was read closes the connection: the body must never be taken
    for the next request on a kept-alive connection."""
    project_id, secret = project_secret
    parts = urlsplit(relay.url)
    conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=5)
    try:
        conn.request("POST", "/v1/nothing", body=b"GET /v1/health HTTP/1.1\r\n\r\n")
        response = conn.getresponse()
        response.read()
        assert response.status == 404
        assert response.getheader("Connection", "").lower() == "close"
    finally:
        conn.close()


def test_an_idle_or_stalled_connection_is_dropped(relay, project_secret, monkeypatch, caplog):
    """A client that sends nothing, or stops halfway through its body, must not hold a
    server thread and a descriptor forever."""
    from tik_relay.server import _Handler

    project_id, secret = project_secret
    monkeypatch.setattr(_Handler, "timeout", 0.3)
    host, port = relay.server.server_address[:2]
    with socket.create_connection((host, port), timeout=5) as idle:
        assert idle.recv(1) == b""  # the server closed it; before, this timed out
    with socket.create_connection((host, port), timeout=5) as stalled:
        stalled.sendall(
            b"POST /v1/claim HTTP/1.1\r\nHost: x\r\nContent-Length: 300\r\n"
            + f"{protocol.PROJECT_HEADER}: {project_id}\r\n\r\n".encode()
            + b'{"op": "cl'
        )
        assert stalled.recv(1) == b""  # dropped, with no answer: the client stalled
    assert "relay request failed" not in caplog.text
    assert RelayClient(relay.url, project_id, secret, timeout=5).status()["streams"] == 0


def test_abandon(client):
    stream = new_id()
    number = client.claim(stream, "tok")
    with pytest.raises(RelayRefused) as err:
        client.abandon(stream, number, "other")
    assert err.value.code == "not_owner"
    assert client.abandon(stream, number, "tok")["state"] == "abandoned"
    assert client.abandon(stream, number, "tok")["state"] == "abandoned"  # idempotent
    with pytest.raises(RelayRefused) as err:
        client.abandon(stream, 99, "tok")
    assert err.value.code == "not_found"
    assert client.claim(stream, "tok") == 2  # an abandoned number is never handed out again
    assert client.status(stream)["stream"]["abandoned"] == 1


def test_health_needs_no_secret(relay):
    parts = urlsplit(relay.url)
    conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=5)
    try:
        conn.request("GET", "/v1/health")
        response = conn.getresponse()
        assert response.status == 200
        doc = json.loads(response.read())
    finally:
        conn.close()
    assert doc == {"ok": True, "service": "tik-relay", "api": protocol.API_VERSION}


def test_unreachable_relay_fails_clearly():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]  # closed again: nothing listens there
    client = RelayClient(f"http://127.0.0.1:{port}", "p", "s", timeout=1, retries=1)
    with pytest.raises(RelayUnreachable, match="is not answering"):
        client.claim("stream", "tok")


def _answer_every_connection_with(reply: bytes) -> str:
    """A server on a free port that answers anything with ``reply`` and hangs up."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)

    def serve() -> None:
        while True:
            conn, _ = sock.accept()
            with conn:
                conn.recv(65536)
                conn.sendall(reply)

    threading.Thread(target=serve, daemon=True).start()
    return f"http://127.0.0.1:{sock.getsockname()[1]}"


@pytest.mark.parametrize(
    "reply",
    [
        b"\x15\x03\x01\x00\x02\x02\x46",  # a TLS alert: http:// for a TLS relay
        b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{"ok"',  # cut off mid-body
    ],
)
def test_a_reply_that_is_not_http_is_unreachable(reply):
    url = _answer_every_connection_with(reply)
    with pytest.raises(RelayUnreachable, match="is not answering"):
        RelayClient(url, "p", "s", timeout=2, retries=1).status()


def test_restart_keeps_state(tmp_path):
    db_path = tmp_path / "relay.sqlite3"
    first = start_relay(db_path)
    secret = first.server.db.add_project("p")
    client = RelayClient(first.url, "p", secret)
    stream = new_id()
    assert [client.claim(stream, "tok") for _ in range(3)] == [1, 2, 3]
    request = new_id()
    assert client.claim(stream, "tok", request_id=request) == 4
    first.stop()

    second = start_relay(db_path)
    try:
        client = RelayClient(second.url, "p", secret)
        assert client.claim(stream, "tok", request_id=request) == 4  # still idempotent
        assert client.claim(stream, "tok") == 5
    finally:
        second.stop()


def test_db_rotates_and_removes_secrets(tmp_path):
    db = RelayDb(tmp_path / "r.sqlite3")
    first = db.add_project("p", "Demo")
    second = db.add_project("p", "Demo")
    assert first != second and db.secret("p") == second
    assert db.projects() == [("p", "Demo")]
    assert db.remove_project("p") and db.secret("p") is None
    db.close()


def test_check_url():
    assert check_url(" http://relay.example:8765/ ") == "http://relay.example:8765"
    for bad in ("relay.example:8765", "ftp://x", "http://", "http://u:p@x", "http://x/?a=1"):
        with pytest.raises(ValueError):
            check_url(bad)


def test_many_threads_get_distinct_consecutive_numbers(relay, project_secret):
    project_id, secret = project_secret
    stream = new_id()
    threads, per_thread = 16, 10
    numbers: list[int] = []
    lock = threading.Lock()
    start = threading.Barrier(threads)

    def work(i: int) -> None:
        client = RelayClient(relay.url, project_id, secret, timeout=10)
        start.wait()
        for _ in range(per_thread):
            n = client.claim(stream, f"tok-{i}")
            with lock:
                numbers.append(n)

    pool = [threading.Thread(target=work, args=(i,)) for i in range(threads)]
    for t in pool:
        t.start()
    for t in pool:
        t.join(30)
    assert sorted(numbers) == list(range(1, threads * per_thread + 1))


def _claimer(url: str, project_id: str, secret: str, stream: str, count: int, start, out) -> None:
    client = RelayClient(url, project_id, secret, timeout=10)
    start.wait()
    out.put([client.claim(stream, f"tok-{multiprocessing.current_process().pid}")
             for _ in range(count)])  # fmt: skip


@pytest.mark.slow
def test_many_processes_get_distinct_consecutive_numbers(relay, project_secret):
    project_id, secret = project_secret
    stream = new_id()
    workers, per_worker = 6, 15
    ctx = multiprocessing.get_context("spawn")
    start = ctx.Event()
    out = ctx.Queue()
    procs = [
        ctx.Process(
            target=_claimer, args=(relay.url, project_id, secret, stream, per_worker, start, out)
        )
        for _ in range(workers)
    ]
    for p in procs:
        p.start()
    start.set()
    numbers = [n for _ in procs for n in out.get(timeout=60)]
    for p in procs:
        p.join(30)
        assert p.exitcode == 0
    assert sorted(numbers) == list(range(1, workers * per_worker + 1))


def test_two_relay_processes_on_one_database_never_hand_out_a_number_twice(tmp_path):
    """BEGIN IMMEDIATE: even two relays started on one file by mistake stay correct."""
    db_path = tmp_path / "shared.sqlite3"
    a, b = start_relay(db_path), start_relay(db_path)
    try:
        secret = a.server.db.add_project("p")
        stream = new_id()
        numbers: list[int] = []
        lock = threading.Lock()

        def work(url: str) -> None:
            client = RelayClient(url, "p", secret, timeout=10)
            for _ in range(20):
                n = client.claim(stream, "tok")
                with lock:
                    numbers.append(n)

        pool = [threading.Thread(target=work, args=(r.url,)) for r in (a, b, a, b)]
        for t in pool:
            t.start()
        for t in pool:
            t.join(30)
        assert sorted(numbers) == list(range(1, 81))
    finally:
        a.stop()
        b.stop()
