"""The engine claiming numbers through a project's relay (``tik_manager5.engine.numbering``)."""

from __future__ import annotations

import http.server
import json
import socket
import threading

import pytest

from tik_manager5.engine import Engine, Numbering, Principal
from tik_manager5.engine.errors import WrongKind
from tik_manager5.relay.client import RelayClient
from tik_manager5.relay.errors import RelayRejected, RelaySecretMissing, RelayUnreachable
from tik_manager5.relay.local import LocalRelaySettings
from tik_manager5.store.fs.conflicts import claim_filename
from tik_manager5.store.port import ClaimState

from ..integration.scenario import FakeSceneHandler, extractor

ARDA = Principal("arda", "Arda")


def _closed_port_url() -> str:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{sock.getsockname()[1]}"


@pytest.fixture
def settings(tmp_path):
    return LocalRelaySettings(tmp_path / "relay.json", env={})


@pytest.fixture
def project(tmp_path, settings):
    """A project with one maya work, on disk, not using a relay yet."""
    root = tmp_path / "proj"
    engine = Engine.open(root, ARDA, host="ws1", numbering=Numbering(settings))
    project = engine.create_project("Demo")
    task = engine.create_task(project.id, "anim", ["Animation"])
    (category,) = engine.children(task.id, "category")
    work = engine.create_work(category.id, "main", "maya")
    return {"engine": engine, "project": project, "work": work, "root": root}


def _use_relay(project, relay, settings, secret: str | None = None) -> str:
    engine, project_id = project["engine"], project["project"].id
    if secret is None:
        secret = relay.server.db.add_project(project_id, "Demo")
    settings.set_secret(project_id, secret)
    engine.set_relay(project_id, relay.url)
    return secret


def _claim_doc(root, stream_id: str, number: int) -> dict:
    path = root / ".tik" / "claims" / stream_id / claim_filename(number)
    return json.loads(path.read_text(encoding="utf-8"))


def test_without_a_relay_claims_use_claim_files_alone(project):
    engine, work = project["engine"], project["work"]
    record = engine.new_work_version(work.id, FakeSceneHandler())
    assert record.body["number"] == 1
    assert "relay" not in _claim_doc(project["root"], work.id, 1)["extra"]
    assert engine.relay_status().state == "off"
    assert engine.relay_url(project["project"].id) is None


def test_numbers_come_from_the_relay_and_the_claim_file_is_still_written(project, relay, settings):
    engine, work = project["engine"], project["work"]
    _use_relay(project, relay, settings)
    numbers = [engine.new_work_version(work.id, FakeSceneHandler()).body["number"] for _ in "abc"]
    assert numbers == [1, 2, 3]
    status = relay.server.db.status(project["project"].id, work.id)["stream"]
    assert status["last"] == 3 and status["claimed"] == 3
    claim = _claim_doc(project["root"], work.id, 3)
    assert claim["state"] == ClaimState.RECORDED.value
    assert claim["extra"]["relay"] == "issued"
    # The scene files keep TM4's layout.
    assert (project["root"] / "anim" / "Animation" / "maya" / "anim_Animation_main"
            / "anim_Animation_main_v003.ma").is_file()  # fmt: skip


def test_relay_starts_above_claims_made_before_it(project, relay, settings):
    engine, work = project["engine"], project["work"]
    for _ in range(3):
        engine.new_work_version(work.id, FakeSceneHandler())
    _use_relay(project, relay, settings)
    assert engine.new_work_version(work.id, FakeSceneHandler()).body["number"] == 4


def test_a_local_claim_file_in_the_way_is_skipped(project, relay, settings):
    """The relay hands out 1, but this machine already has a v00001 claim (made offline
    elsewhere and synced here): the engine takes the next number and gives 1 back."""
    engine, work = project["engine"], project["work"]
    _use_relay(project, relay, settings)
    store = engine.store
    real_highest = store.highest_claimed
    store.claim(work.id, 1, "someone-offline", {"user": "adam"})
    store.highest_claimed = lambda stream_id: 0  # this machine had not seen it yet
    try:
        record = engine.new_work_version(work.id, FakeSceneHandler())
    finally:
        store.highest_claimed = real_highest
    assert record.body["number"] == 2
    status = relay.server.db.status(project["project"].id, work.id)["stream"]
    assert status == {"stream": work.id, "last": 2, "claimed": 1, "abandoned": 1}


def test_a_stream_whose_chain_does_not_reach_the_project_still_uses_the_relay(
    project, relay, settings, monkeypatch
):
    """A sync folder that brought a work's record before its task: the lineage stops short
    of the project record, and the claim still goes through the relay, never claim files
    alone."""
    engine, work = project["engine"], project["work"]
    _use_relay(project, relay, settings)
    index = engine.index
    real_lineage = index.lineage

    def short(record_id):
        return [r for r in real_lineage(record_id) if r != project["project"].id]

    monkeypatch.setattr(index, "lineage", short)
    assert Numbering.project_of(index, work.id) == project["project"].id
    claim = engine.ctx.claim_next(work.id, "token", ARDA.id)
    assert _claim_doc(project["root"], work.id, claim.number)["extra"]["relay"] == "issued"


def test_project_of_is_none_only_without_a_project_record():
    class Empty:
        def lineage(self, record_id):
            return [record_id]

        def find(self, record_id):
            return None

        def records(self, kind=None):
            return []

    assert Numbering.project_of(Empty(), "w1") is None


def test_unreachable_relay_fails_clearly_and_writes_nothing(project, relay, settings):
    engine, work = project["engine"], project["work"]
    _use_relay(project, relay, settings)
    engine.set_relay(project["project"].id, _closed_port_url())
    handler = FakeSceneHandler()
    with pytest.raises(RelayUnreachable) as err:
        engine.new_work_version(work.id, handler)
    message = str(err.value)
    assert "nothing was saved" in message and "tik relay offline" in message
    assert engine.store.highest_claimed(work.id) == 0  # no silent fallback to claim files
    assert not (project["root"] / "anim").exists()  # and no scene file
    assert engine.relay_status().state == "unreachable"


@pytest.fixture
def foreign_json():
    """Something at the relay's address that answers every POST 200 with a JSON object that
    is not a relay's answer; set ``reply`` to choose the object."""

    class Handler(http.server.BaseHTTPRequestHandler):
        reply: dict = {}

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            raw = json.dumps(Handler.reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield Handler, f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    "reply", [{}, {"number": None}, {"number": "x"}, {"number": True}, {"number": 0}]
)
def test_a_json_reply_without_a_number_is_not_a_relay(
    project, relay, settings, foreign_json, reply
):
    handler, url = foreign_json
    handler.reply = reply
    with pytest.raises(RelayUnreachable, match="not like a Tik relay"):
        RelayClient(url, "p", "s", retries=0).claim("s", "tok")
    engine, work = project["engine"], project["work"]
    _use_relay(project, relay, settings)
    engine.set_relay(project["project"].id, url)
    with pytest.raises(RelayUnreachable, match="could not get a version number"):
        engine.new_work_version(work.id, FakeSceneHandler())
    assert engine.store.highest_claimed(work.id) == 0


def test_offline_mode_claims_with_files_and_the_relay_catches_up(project, relay, settings):
    engine, work = project["engine"], project["work"]
    _use_relay(project, relay, settings)
    assert engine.new_work_version(work.id, FakeSceneHandler()).body["number"] == 1
    settings.set_offline(project["project"].id, True)
    assert engine.relay_status().state == "offline"
    assert engine.new_work_version(work.id, FakeSceneHandler()).body["number"] == 2
    assert _claim_doc(project["root"], work.id, 2)["extra"]["relay"] == "offline"
    settings.set_offline(project["project"].id, False)
    # The relay only handed out 1; the hint takes it past the offline claim.
    assert engine.new_work_version(work.id, FakeSceneHandler()).body["number"] == 3


def test_missing_and_wrong_secrets(project, relay, settings):
    engine, work = project["engine"], project["work"]
    project_id = project["project"].id
    relay.server.db.add_project(project_id)
    engine.set_relay(project_id, relay.url)
    with pytest.raises(RelaySecretMissing, match="tik relay use"):
        engine.new_work_version(work.id, FakeSceneHandler())
    assert engine.relay_status().state == "no_secret"
    settings.set_secret(project_id, "wrong")
    with pytest.raises(RelayRejected):
        engine.new_work_version(work.id, FakeSceneHandler())
    assert engine.relay_status().state == "rejected"
    assert engine.store.highest_claimed(work.id) == 0


def test_status_connected(project, relay, settings):
    _use_relay(project, relay, settings)
    status = project["engine"].relay_status()
    assert status.state == "connected" and status.url == relay.url
    assert status.to_dict()["configured"] is True


def test_turning_the_relay_off(project, relay, settings):
    engine, work = project["engine"], project["work"]
    _use_relay(project, relay, settings)
    engine.set_relay(project["project"].id, None)
    assert engine.relay_status().state == "off"
    engine.new_work_version(work.id, FakeSceneHandler())
    assert relay.server.db.status(project["project"].id)["streams"] == 0


def test_relay_is_set_on_the_project_only_and_must_be_an_address(project):
    engine, work = project["engine"], project["work"]
    with pytest.raises(WrongKind):
        engine.set_relay(work.id, "http://relay:8765")
    with pytest.raises(ValueError):
        engine.set_relay(project["project"].id, "relay:8765")
    record = engine.set_relay(project["project"].id, "http://relay.example:8765/")
    assert record.body["value"] == "http://relay.example:8765"


def test_publish_versions_are_numbered_by_the_relay_and_abandon_tells_it(project, relay, settings):
    engine, work = project["engine"], project["work"]
    _use_relay(project, relay, settings)
    work_version = engine.new_work_version(work.id, FakeSceneHandler())
    published = engine.publish(work_version.id, extractor({"geo": ("a.abc", b"a")}), "geo")
    assert published.body["number"] == 1
    ticket = engine.prepare_publish(work_version.id)
    assert ticket.number == 2
    claim = engine.abandon_publish(ticket, "extractor crashed")
    assert claim.state == ClaimState.ABANDONED
    status = relay.server.db.status(project["project"].id, published.parent_id)["stream"]
    assert status == {"stream": published.parent_id, "last": 2, "claimed": 1, "abandoned": 1}


def test_settings_file_and_environment(tmp_path):
    settings = LocalRelaySettings(tmp_path / "sub" / "relay.json", env={})
    assert settings.for_project("p").secret is None
    path = settings.set_secret("p", " s3cret \n")
    assert settings.for_project("p").secret == "s3cret"
    settings.set_offline("p", True)
    assert settings.for_project("p").offline and settings.for_project("p").secret == "s3cret"
    if hasattr(path, "stat") and not __import__("sys").platform.startswith("win"):
        assert path.stat().st_mode & 0o077 == 0  # only its user can read the secret
    env = LocalRelaySettings(path, env={"TIK_RELAY_SECRET": "farm", "TIK_RELAY_OFFLINE": "1"})
    assert env.for_project("other") == type(env.for_project("other"))("farm", True)
    path.write_text("not json", encoding="utf-8")
    assert settings.for_project("p").secret is None  # a broken file is ignored, not fatal
