"""The ftrack adapter against the fake ftrack: API key logins, reads, the publish, failures."""

from __future__ import annotations

import http.client
import http.server
import socket
import threading
import urllib.error

import pytest

from tik_manager5.trackers import (
    TRACKERS,
    TrackerAuthError,
    TrackerError,
    TrackerNotFound,
    TrackerUnavailable,
    open_tracker,
)
from tik_manager5.trackers.credentials import Credentials
from tik_manager5.trackers.ftrack import FtrackTracker

from .fake_trackers import FTRACK_KEY, FTRACK_USER, FakeFtrack, entities_of


@pytest.fixture
def ftrack():
    with FakeFtrack() as server:
        yield server


def _port(fake, **options) -> FtrackTracker:
    return FtrackTracker(fake.url, Credentials(FTRACK_USER, token=FTRACK_KEY), **options)


def test_registered():
    assert TRACKERS["ftrack"].label == "ftrack"
    assert TRACKERS["ftrack"].factory is FtrackTracker


def test_connect_and_list_projects(ftrack):
    port = _port(ftrack)
    assert port.url == ftrack.url and port.api == ftrack.url + "/api"
    user = port.connect()
    assert (user.name, user.login) == ("Arda Kutlu", FTRACK_USER)
    assert [(p.name, p.status) for p in port.projects()] == [
        ("Archive 2024", "Closed"),
        ("Sintel Shorts", "Open"),
    ]
    # One route for everything.
    assert {r for r in ftrack.requests} == {("POST", "/api")}


def test_a_key_typed_as_a_password_works(ftrack):
    user = FtrackTracker(ftrack.url, Credentials(FTRACK_USER, FTRACK_KEY)).connect()
    assert user.login == FTRACK_USER


def test_bad_or_missing_credentials(ftrack):
    with pytest.raises(TrackerAuthError, match="wrong user name or API key"):
        FtrackTracker(ftrack.url, Credentials(FTRACK_USER, token="nope")).connect()
    with pytest.raises(TrackerAuthError, match="TIK_FTRACK_API_KEY"):
        open_tracker("ftrack", ftrack.url).connect()
    with pytest.raises(TrackerAuthError, match="TIK_FTRACK_API_USER"):
        FtrackTracker(ftrack.url, Credentials(token=FTRACK_KEY)).connect()


def test_server_down(closed_port):
    port = FtrackTracker(
        f"http://127.0.0.1:{closed_port}", Credentials(FTRACK_USER, token=FTRACK_KEY), timeout=2
    )
    with pytest.raises(TrackerUnavailable, match="Could not reach ftrack"):
        port.connect()


def test_server_errors_are_unavailable(ftrack):
    port = _port(ftrack)
    port.connect()
    ftrack.fail_with(503)
    with pytest.raises(TrackerUnavailable, match="503"):
        port.projects()


def test_not_an_ftrack_server():
    class Html(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            # Read the request first: Windows resets a connection closed with unread
            # bytes in it, and the client would see that instead of this page.
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body = b"<html>hello</html>"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Html)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        with pytest.raises(TrackerError, match="not JSON"):
            FtrackTracker(url, Credentials(FTRACK_USER, token=FTRACK_KEY)).connect()
    finally:
        server.shutdown()
        server.server_close()


def test_bad_address():
    with pytest.raises(TrackerError, match="not an ftrack address"):
        FtrackTracker("studio.ftrackapp.com", Credentials(FTRACK_USER, token=FTRACK_KEY))


def test_pull_maps_ftrack_to_the_port(ftrack):
    snapshot = _port(ftrack, page_size=3).pull(ftrack.project_id)  # pages of 3
    assert snapshot.project.name == "Sintel Shorts"
    asset_types = entities_of(snapshot, "asset_type")
    assert sorted(e.name for e in asset_types) == ["Character", "Environment", "Prop"]
    hero = next(e for e in snapshot.entities if e.name == "Hero")
    character = next(e for e in asset_types if e.name == "Character")
    assert (hero.entity, hero.parent_id) == ("asset", character.id)
    assert next(e for e in snapshot.entities if e.name == "Old Tree").canceled  # "Omitted"
    sh10 = next(e for e in snapshot.entities if e.name == "SH0010")
    # fstart/fend/fps custom attributes -> TM4's start_frame/end_frame/fps.
    assert dict(sh10.metadata) == {"start_frame": 1001, "end_frame": 1048, "fps": 24}
    assert sh10.parent_id == ftrack.entity_id("SQ010")
    sq10 = next(e for e in snapshot.entities if e.name == "SQ010")
    assert sq10.parent_id == ftrack.project_id  # under the project: not an episode
    hero_tasks = [t for t in snapshot.tasks if t.entity_id == hero.id]
    # Named after the task type, ordered by the type's sort.
    assert [(t.name, t.status) for t in hero_tasks] == [
        ("Modeling", "In progress"),
        ("Shading", "Not started"),
        ("Rigging", "Not started"),
    ]
    assert len(snapshot.tasks) == 13


def test_episodes(ftrack):
    ftrack.add_episode("EP01")
    ftrack.add_sequence("SQ030", episode="EP01")
    snapshot = _port(ftrack).pull(ftrack.project_id)
    (episode,) = entities_of(snapshot, "episode")
    sq30 = next(e for e in entities_of(snapshot, "sequence") if e.name == "SQ030")
    assert sq30.parent_id == episode.id


def test_unknown_project(ftrack):
    with pytest.raises(TrackerNotFound):
        _port(ftrack).pull("no-such-project")


def test_post_publish_makes_a_version_a_note_and_sets_the_status(ftrack):
    port = _port(ftrack)
    task = ftrack.task_id("SH0010", "Animation")
    posted = port.post_publish(
        task, "Published v001", "Pending Review", work="SH0010_Animation_main", version=1
    )
    assert (posted.task_id, posted.status) == (task, "Pending Review")
    (post,) = ftrack.posts
    assert (post["note_id"], post["version_id"], post["task_id"], post["text"]) == (
        posted.id,
        posted.version_id,
        task,
        "Published v001",
    )
    assert post["version_name"] == "SH0010_Animation_main v1"
    assert ftrack.task_status("SH0010", "Animation") == "Pending Review"
    # Again: the same asset gets version 2; no status keeps the task's.
    again = port.post_publish(task, "again", work="SH0010_Animation_main", version=2)
    assert again.status == "Pending Review"
    assert ftrack.posts[-1]["version_name"] == "SH0010_Animation_main v2"
    with pytest.raises(TrackerError, match="no status"):
        port.post_publish(task, "x", "Approved by the moon")
    with pytest.raises(TrackerNotFound):
        port.post_publish("no-such-task", "x")
    assert port.statuses() == [
        "Not started",
        "In progress",
        "Pending Review",
        "Approved",
        "Omitted",
    ]
    assert port.resolve_status("pending review") == "Pending Review"


class _Stalled:
    """A response that was accepted but whose body never arrives (or is cut off)."""

    def __init__(self, error):
        self.error = error

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        raise self.error


@pytest.mark.parametrize(
    "error", [socket.timeout("timed out"), http.client.IncompleteRead(b"")], ids=repr
)
def test_a_stalled_answer_is_unavailable(error):
    # On Python 3.9 socket.timeout is not a TimeoutError, and urllib does not wrap errors
    # from reading the body: both must still come out as TrackerUnavailable.
    port = FtrackTracker(
        "http://ftrack.test",
        Credentials(FTRACK_USER, token=FTRACK_KEY),
        opener=lambda r, **kw: _Stalled(error),
    )
    with pytest.raises(TrackerUnavailable, match="Could not reach ftrack"):
        port.projects()


class _CutBody:
    """An error answer whose body is cut off mid-read (a proxy dropping the connection)."""

    def read(self, *args):
        raise http.client.IncompleteRead(b'{"err')

    def readline(self, *args):
        raise http.client.IncompleteRead(b"")

    def close(self):
        pass


def _cut_error(code):
    def opener(request, **kw):
        raise urllib.error.HTTPError(request.full_url, code, "Bad Gateway", {}, _CutBody())

    return opener


def test_a_failure_whose_body_is_cut_off_is_unavailable():
    port = FtrackTracker(
        "http://ftrack.test", Credentials(FTRACK_USER, token=FTRACK_KEY), opener=_cut_error(502)
    )
    with pytest.raises(TrackerUnavailable, match="failed"):
        port.projects()
    port = FtrackTracker(
        "http://ftrack.test", Credentials(FTRACK_USER, token=FTRACK_KEY), opener=_cut_error(400)
    )
    with pytest.raises(TrackerError):
        port.projects()
