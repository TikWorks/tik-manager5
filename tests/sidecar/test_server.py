"""The live HTTP sidecar on an ephemeral port, driven through SidecarClient."""

from __future__ import annotations

import http.client
import json
import os
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from tik_manager5.core.ids import new_id
from tik_manager5.engine import Principal
from tik_manager5.sidecar import errors as codes
from tik_manager5.sidecar.api import Dispatcher, SidecarApi
from tik_manager5.sidecar.client import SidecarClient, SidecarRpcError, SidecarTransportError
from tik_manager5.sidecar.discovery import DISCOVERY_NAME, read_discovery
from tik_manager5.sidecar.serve import run
from tik_manager5.sidecar.server import SidecarServer, is_loopback

POSIX = os.name == "posix"


@pytest.fixture
def server():
    api = SidecarApi(Principal("arda", "Arda"), host="ws1")
    srv = SidecarServer(Dispatcher(api), max_body=4096).start()
    yield srv
    srv.close()


def test_starting_makes_no_dns_lookup(monkeypatch):
    """A reverse lookup of 127.0.0.1 can stall for 30 s on macOS: the sidecar never makes one."""
    import socket

    def lookup(*args, **kwargs):
        raise AssertionError("the sidecar looked up a host name")

    monkeypatch.setattr(socket, "getfqdn", lookup)
    api = SidecarApi(Principal("arda", "Arda"), host="ws1")
    srv = SidecarServer(Dispatcher(api)).start()
    try:
        assert SidecarClient(srv.port, srv.token, timeout=10).call("engine.hello")
    finally:
        srv.close()


@pytest.fixture
def client(server):
    return SidecarClient(server.port, server.token, timeout=10)


def raw(server, body=b"", *, method="POST", path="/rpc", headers=None, host=None):
    """Send one request with full control over headers. Returns (status, parsed body)."""
    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", host if host is not None else f"127.0.0.1:{server.port}")
        default = {
            "Authorization": f"Bearer {server.token}",
            "Content-Type": "application/json",
            "Content-Length": str(len(body)),
        }
        for key, value in {**default, **(headers or {})}.items():
            if value is not None:
                conn.putheader(key, value)
        conn.endheaders()
        if body:
            conn.send(body)
        response = conn.getresponse()
        data = response.read()
        return response.status, (json.loads(data) if data else None)
    finally:
        conn.close()


PING = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "engine.ping"}).encode()


# Transport security --------------------------------------------------------------
def test_ping_ok(server):
    status, body = raw(server, PING)
    assert status == 200 and body == {"jsonrpc": "2.0", "id": 1, "result": {"pong": True}}
    status, _ = raw(server, PING, host=f"localhost:{server.port}")
    assert status == 200


@pytest.mark.parametrize(
    "auth",
    [None, "Bearer", "Bearer wrong", "Basic abc", "bearer {token}", "Bearer {token}x", "{token}"],
)
def test_auth_required(server, auth):
    header = auth.format(token=server.token) if auth else None
    status, body = raw(server, PING, headers={"Authorization": header})
    assert status == 401
    assert "token" in body["error"]


def test_client_with_wrong_token(server):
    bad = SidecarClient(server.port, "not-the-token", timeout=5)
    with pytest.raises(SidecarTransportError) as info:
        bad.call("engine.ping")
    assert info.value.status == 401


@pytest.mark.parametrize(
    "host", ["evil.example:{port}", "127.0.0.1:1", "127.0.0.1", "", "localhost.evil:{port}"]
)
def test_bad_host_rejected(server, host):
    status, body = raw(server, PING, host=host.format(port=server.port))
    assert status == 403 and "Host" in body["error"]


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://evil.example"},
        {"Origin": "null"},
        {"Sec-Fetch-Mode": "no-cors"},
        {"Sec-Fetch-Site": "cross-site"},
    ],
)
def test_browser_requests_rejected(server, headers):
    status, _ = raw(server, PING, headers=headers)
    assert status == 403


def test_oversized_body_rejected(server):
    big = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "engine.ping", "params": {"x": "a" * 5000}}
    ).encode()
    status, body = raw(server, big)
    assert status == 413
    # A lying Content-Length is refused before any body is read.
    status, _ = raw(server, b"", headers={"Content-Length": str(10**9)})
    assert status == 413


def test_other_transport_errors(server):
    assert raw(server, method="GET", headers={"Content-Length": None})[0] == 405
    assert raw(server, PING, path="/other")[0] == 404
    assert raw(server, PING, headers={"Content-Type": "text/plain"})[0] == 415
    assert raw(server, PING, headers={"Content-Length": None})[0] == 411
    chunked = {"Content-Length": None, "Transfer-Encoding": "chunked"}
    assert raw(server, b"", headers=chunked)[0] == 411


def _one_reply_server(reply: bytes) -> int:
    """A socket on 127.0.0.1 that reads one request, sends ``reply`` and hangs up."""
    import socket

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)

    def serve():
        conn, _ = listener.accept()
        with conn:
            conn.recv(65536)
            conn.sendall(reply)
        listener.close()

    threading.Thread(target=serve, daemon=True).start()
    return listener.getsockname()[1]


@pytest.mark.parametrize(
    "reply",
    [
        b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{"jsonrpc"',  # dies mid-reply
        b"garbage\r\n\r\n",  # not HTTP
        b"HTTP/1.1 200 OK\r\nContent-Length: 8\r\n\r\nnot json",
        b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\n[1]",
    ],
    ids=["incomplete", "bad-status", "not-json", "not-an-object"],
)
def test_a_broken_reply_is_a_transport_error(reply):
    """Whatever a dying or confused sidecar sends back, the client raises the documented
    SidecarTransportError, which callers turn into "the DCC is gone"."""
    client = SidecarClient(_one_reply_server(reply), "t", timeout=10)
    with pytest.raises(SidecarTransportError):
        client.call("engine.hello")


def test_a_refused_body_still_gets_its_answer(server):
    """A request refused before its body is read still gets the refusal. Windows resets a
    connection closed with unread bytes in it, which used to lose the response."""
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "engine.ping", "params": {"x": "a" * 4000}}
    ).encode()
    for _ in range(60):
        assert raw(server, body, headers={"Content-Type": "text/plain"})[0] == 415
        assert raw(server, body, headers={"Authorization": "Bearer wrong"})[0] == 401


def test_notification_gets_204(server):
    note = json.dumps({"jsonrpc": "2.0", "method": "engine.ping"}).encode()
    assert raw(server, note) == (204, None)


def test_keep_alive(server):
    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
    headers = {"Authorization": f"Bearer {server.token}", "Content-Type": "application/json"}
    try:
        for _ in range(3):
            conn.request("POST", "/rpc", body=PING, headers=headers)
            response = conn.getresponse()
            assert response.status == 200
            assert json.loads(response.read())["result"] == {"pong": True}
    finally:
        conn.close()


def test_is_loopback():
    assert is_loopback("127.0.0.1") and is_loopback("127.5.0.1") and is_loopback("::1")
    assert is_loopback("::ffff:127.0.0.1")
    assert not is_loopback("192.168.1.10")
    assert not is_loopback("10.0.0.1")
    assert not is_loopback("::ffff:10.0.0.1")
    assert not is_loopback("garbage")


# JSON-RPC over HTTP --------------------------------------------------------------
def test_rpc_errors(client):
    with pytest.raises(SidecarRpcError) as info:
        client.call("no.such_method")
    assert info.value.code == codes.METHOD_NOT_FOUND
    with pytest.raises(SidecarRpcError) as info:
        client.call("records.get", handle="p-x")
    assert info.value.code == codes.INVALID_PARAMS
    assert info.value.type == "InvalidParams"


def test_parse_error_over_http(server):
    status, body = raw(server, b"{not json")
    assert status == 200 and body["error"]["code"] == codes.PARSE_ERROR


def test_full_flow(client, tmp_path):
    hello = client.call("engine.hello")
    assert hello["principal"]["id"] == "arda" and hello["pid"] == os.getpid()

    opened = client.call("project.open", project_root=str(tmp_path))
    h = opened["handle"]
    assert opened["projects"] == []
    tip = client.call("events.cursor", handle=h)["cursor"]
    assert tip == {}

    project = client.call("create.project", handle=h, name="Demo")
    subproject = client.call(
        "create.subproject",
        handle=h,
        parent_id=project["id"],
        name="Chars",
        subproject_type="asset",
    )
    task = client.call(
        "create.task", handle=h, parent_id=subproject["id"], name="hero", categories=["Model"]
    )
    category = client.call("create.category", handle=h, task_id=task["id"], name="Rig")
    work = client.call("create.work", handle=h, category_id=category["id"], name="main", dcc="maya")
    assert work["body"] == {"name": "hero_Rig_main", "dcc": "maya"}

    roots = client.call("records.children", handle=h, parent_id=None)["records"]
    assert [r["id"] for r in roots] == [project["id"]]
    kids = client.call("records.children", handle=h, parent_id=category["id"])["records"]
    assert [k["id"] for k in kids] == [work["id"]]
    assert client.call("work_versions.list", handle=h, work_id=work["id"]) == {"records": []}

    client.call(
        "annotations.set", handle=h, target_id=subproject["id"], field="label", value="Cast"
    )
    assert client.call("records.label", handle=h, record_id=subproject["id"]) == {"label": "Cast"}

    polled = client.call("events.poll", handle=h, after=tip)
    assert len(polled["events"]) == 7
    assert polled["cursor"] == {"arda@ws1": 7}
    assert client.call("events.poll", handle=h, after=polled["cursor"])["events"] == []

    with pytest.raises(SidecarRpcError) as info:
        client.call("records.get", handle=h, record_id=new_id())
    assert info.value.code == codes.RECORD_NOT_FOUND
    assert info.value.type == "RecordNotFound"

    assert client.call("project.close", handle=h) == {"closed": True}
    with pytest.raises(SidecarRpcError) as info:
        client.call("records.get", handle=h, record_id=project["id"])
    assert info.value.type == "UnknownHandle"
    assert (tmp_path / ".tik").is_dir()


def test_concurrent_requests(client):
    errors = []

    def worker():
        try:
            for _ in range(10):
                assert client.call("engine.ping") == {"pong": True}
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors


# run(): discovery file, idle timeout, shutdown ------------------------------------
def _start_run(argv):
    result = {}
    thread = threading.Thread(target=lambda: result.setdefault("code", run(argv)), daemon=True)
    thread.start()
    return thread, result


def _wait_for(path: Path, timeout=10.0):
    deadline = time.monotonic() + timeout
    while not path.exists():
        if time.monotonic() > deadline:
            raise AssertionError(f"{path} never appeared")
        time.sleep(0.02)


def test_discovery_file_and_idle_timeout(tmp_path):
    runtime = tmp_path / "run"
    thread, result = _start_run(["--runtime-dir", str(runtime), "--idle-timeout", "1.0"])
    path = runtime / DISCOVERY_NAME
    _wait_for(path)
    info = read_discovery(path)
    assert set(info) >= {"pid", "port", "token", "started_at", "version"}
    assert info["pid"] == os.getpid()
    if POSIX:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(runtime.stat().st_mode) == 0o700

    client = SidecarClient.from_discovery(path, timeout=5)
    started = time.monotonic()
    for _ in range(8):  # requests keep it alive past the timeout
        assert client.call("engine.ping") == {"pong": True}
        time.sleep(0.2)
    assert thread.is_alive()
    thread.join(timeout=10)
    assert not thread.is_alive() and result["code"] == 0
    assert time.monotonic() - started >= 2.0
    assert not path.exists()
    with pytest.raises(SidecarTransportError):
        client.call("engine.ping")


def test_shutdown_method(tmp_path):
    runtime = tmp_path / "run"
    thread, result = _start_run(["--runtime-dir", str(runtime)])
    path = runtime / DISCOVERY_NAME
    _wait_for(path)
    client = SidecarClient.from_discovery(runtime, timeout=5)
    assert client.call("engine.shutdown") == {"shutting_down": True}
    thread.join(timeout=10)
    assert not thread.is_alive() and result["code"] == 0
    assert not path.exists()


def test_parent_stdin_closed_exits(tmp_path):
    runtime = tmp_path / "run"
    src = Path(__file__).parents[2] / "src"
    env = {**os.environ, "PYTHONPATH": str(src)}
    # A Windows venv's python.exe is a launcher that runs the real interpreter as a
    # child, which would report another pid; the engine needs only the standard library.
    python = getattr(sys, "_base_executable", None) or sys.executable
    proc = subprocess.Popen(
        [
            python,
            "-m",
            "tik_manager5.sidecar",
            "--runtime-dir",
            str(runtime),
            "--parent-stdin",
            "--test-mode",
            "--principal",
            "arda",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env=env,
    )
    try:
        ready = json.loads(proc.stdout.readline())
        assert ready["event"] == "ready" and ready["pid"] == proc.pid
        assert "token" not in ready
        info = read_discovery(ready["discovery"])
        assert info["port"] == ready["port"]
        client = SidecarClient.from_discovery(ready["discovery"], timeout=5)
        assert client.call("engine.hello")["principal"]["id"] == "arda"
        proc.stdin.close()
        assert proc.wait(timeout=15) == 0
        assert not Path(ready["discovery"]).exists()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_a_client_that_hangs_up_is_not_reported(server, capsys):
    """The hub cancelling a request (closing while a dcc.wait long poll is open) must not
    print a traceback: in a DCC, stderr is its script editor."""
    for exc in (
        ConnectionAbortedError(10053, "aborted"),
        BrokenPipeError(),
        ConnectionResetError(),
    ):
        try:
            raise exc
        except OSError:
            server._httpd.handle_error(None, ("127.0.0.1", 55056))
    assert capsys.readouterr().err == ""
    try:
        raise ValueError("a real bug")
    except ValueError:
        server._httpd.handle_error(None, ("127.0.0.1", 55056))
    assert "a real bug" in capsys.readouterr().err
