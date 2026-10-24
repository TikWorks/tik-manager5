"""The Kitsu adapter against the fake server: logins, reads, the publish comment, failures."""

from __future__ import annotations

import http.client
import http.server
import socket
import threading

import pytest

from tik_manager5.trackers import (
    TrackerAuthError,
    TrackerError,
    TrackerNotFound,
    TrackerUnavailable,
    open_tracker,
)
from tik_manager5.trackers.credentials import Credentials
from tik_manager5.trackers.kitsu import KitsuTracker

from .fake_kitsu import BOT_TOKEN, LOGIN, PASSWORD


def test_connect_with_password_and_list_projects(fake):
    kitsu = KitsuTracker(fake.url + "/api/", Credentials(LOGIN, PASSWORD))
    assert kitsu.url == fake.url
    user = kitsu.connect()
    assert (user.name, user.login) == ("Arda Kutlu", LOGIN)
    assert [(p.name, p.status) for p in kitsu.projects()] == [
        ("Archive 2024", "Closed"),
        ("Sintel Shorts", "Open"),
    ]
    assert ("POST", "/api/auth/login") in fake.requests


def test_connect_with_a_bot_token(fake):
    user = KitsuTracker(fake.url, Credentials(token=BOT_TOKEN)).connect()
    assert user.name == "Tik Pipeline"
    assert ("POST", "/api/auth/login") not in fake.requests


def test_bad_credentials(fake):
    with pytest.raises(TrackerAuthError, match="wrong login or password"):
        KitsuTracker(fake.url, Credentials(LOGIN, "nope")).connect()
    with pytest.raises(TrackerAuthError, match="did not accept|refused"):
        KitsuTracker(fake.url, Credentials(token="stolen")).connect()


def test_no_login_says_how_to_get_one(fake):
    with pytest.raises(TrackerAuthError, match="TIK_KITSU_LOGIN"):
        open_tracker("kitsu", fake.url).connect()


def test_server_down(closed_port):
    kitsu = KitsuTracker(f"http://127.0.0.1:{closed_port}", Credentials(LOGIN, PASSWORD), timeout=2)
    with pytest.raises(TrackerUnavailable, match="Could not reach Kitsu"):
        kitsu.connect()


def test_server_errors_are_unavailable(fake):
    kitsu = KitsuTracker(fake.url, Credentials(LOGIN, PASSWORD))
    kitsu.connect()
    fake.fail_with(503)
    with pytest.raises(TrackerUnavailable, match="503"):
        kitsu.projects()


def test_not_a_kitsu_server():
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
            KitsuTracker(url, Credentials(LOGIN, PASSWORD)).connect()
    finally:
        server.shutdown()
        server.server_close()


def test_bad_address():
    with pytest.raises(TrackerError, match="not a Kitsu address"):
        KitsuTracker("kitsu.example.com", Credentials(LOGIN, PASSWORD))


def test_pull_maps_kitsu_to_the_port(fake):
    snapshot = KitsuTracker(fake.url, Credentials(LOGIN, PASSWORD)).pull(fake.project["id"])
    assert snapshot.project.name == "Sintel Shorts"
    assert sorted(e.name for e in snapshot.of("asset_type")) == ["Character", "Environment", "Prop"]
    hero = next(e for e in snapshot.entities if e.name == "Hero")
    assert hero.entity == "asset" and hero.parent_id == fake.find("Hero")["entity_type_id"]
    tree = next(e for e in snapshot.entities if e.name == "Old Tree")
    assert tree.canceled
    sh10 = next(e for e in snapshot.entities if e.name == "SH0010")
    # TM4's metadata_pairing: frame_in/frame_out/fps -> start_frame/end_frame/fps.
    assert dict(sh10.metadata) == {"start_frame": "1001", "end_frame": "1048", "fps": "24"}
    assert sh10.parent_id == fake.find("SQ010")["id"]
    hero_tasks = [t for t in snapshot.tasks if t.entity_id == hero.id]
    # Ordered by the task type's priority, as Kitsu lists them.
    assert [(t.name, t.status) for t in hero_tasks] == [
        ("Modeling", "Work In Progress"),
        ("Shading", "Todo"),
        ("Rigging", "Todo"),
    ]


def test_unknown_project(fake):
    with pytest.raises(TrackerNotFound):
        KitsuTracker(fake.url, Credentials(LOGIN, PASSWORD)).pull("no-such-project")


def test_post_publish_comments_and_sets_a_status(fake):
    kitsu = KitsuTracker(fake.url, Credentials(LOGIN, PASSWORD))
    task = fake.task("SH0010", "Animation")
    posted = kitsu.post_publish(task["id"], "Published v001", "Waiting For Approval")
    assert posted.status == "Waiting For Approval"
    (comment,) = fake.comments
    assert (comment["id"], comment["object_id"], comment["text"]) == (
        posted.id,
        task["id"],
        "Published v001",
    )
    assert fake.status_name(task["task_status_id"]) == "Waiting For Approval"
    # No status: the task keeps the one it has (TM4 does the same).
    kitsu.post_publish(task["id"], "again")
    assert fake.status_name(fake.comments[-1]["task_status_id"]) == "Waiting For Approval"
    with pytest.raises(TrackerError, match="no task status"):
        kitsu.post_publish(task["id"], "x", "Approved by the moon")
    assert kitsu.statuses() == ["Todo", "Work In Progress", "Waiting For Approval", "Retake"]


def test_an_expired_access_token_is_renewed_then_the_password_is_used(fake):
    kitsu = KitsuTracker(fake.url, Credentials(LOGIN, PASSWORD))
    kitsu.connect()
    fake.tokens.clear()  # every access token expired: the refresh token renews it
    assert kitsu.project(fake.project["id"]).name == "Sintel Shorts"
    assert fake.requests.count(("POST", "/api/auth/login")) == 1
    assert fake.requests.count(("GET", "/api/auth/refresh-token")) == 1
    fake.tokens.clear()
    fake.refresh_tokens.clear()  # the session ended: a typed-in password logs in again
    assert kitsu.project(fake.project["id"]).name == "Sintel Shorts"
    assert fake.requests.count(("POST", "/api/auth/login")) == 2


def test_a_remembered_session_renews_itself_and_ends_without_a_password(fake):
    first = KitsuTracker(fake.url, Credentials(LOGIN, PASSWORD))
    first.connect()
    session = first.session()
    assert set(session) == {"token", "refresh_token"}
    renewed = []
    kitsu = KitsuTracker(fake.url, Credentials(LOGIN, **session))
    kitsu.on_session = renewed.append
    fake.tokens.clear()
    assert kitsu.project(fake.project["id"]).name == "Sintel Shorts"
    assert renewed and renewed[-1]["token"] != session["token"]
    assert fake.requests.count(("POST", "/api/auth/login")) == 1  # never the password
    fake.tokens.clear()
    fake.refresh_tokens.clear()
    with pytest.raises(TrackerAuthError, match="session at .* has ended. Sign in again"):
        kitsu.project(fake.project["id"])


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
    kitsu = KitsuTracker(
        "http://kitsu.test", Credentials(token=BOT_TOKEN), opener=lambda r, **kw: _Stalled(error)
    )
    with pytest.raises(TrackerUnavailable, match="Could not reach Kitsu"):
        kitsu.projects()
