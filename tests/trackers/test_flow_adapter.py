"""The Flow Production Tracking adapter against the fake Flow: script and user logins, reads,
the publish (Version, Note, status), failures."""

from __future__ import annotations

import http.client
import socket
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
from tik_manager5.trackers.flow import FlowTracker, web_login_poll

from .fake_trackers import (
    FLOW_LOGIN,
    FLOW_PASSWORD,
    FLOW_SCRIPT,
    FLOW_SCRIPT_KEY,
    FakeFlow,
    entities_of,
)

SCRIPT = Credentials(FLOW_SCRIPT, token=FLOW_SCRIPT_KEY)


@pytest.fixture
def flow():
    with FakeFlow() as server:
        yield server


def test_registered():
    assert TRACKERS["flow"].label == "Flow"
    assert TRACKERS["flow"].factory is FlowTracker


def test_script_login_and_projects(flow):
    port = FlowTracker(flow.url + "/", SCRIPT)
    assert port.api == flow.url + "/api/v1"
    user = port.connect()
    assert (user.name, user.login) == (f"script {FLOW_SCRIPT}", FLOW_SCRIPT)
    # Templates are left out; an archived project reads "Closed".
    assert [(p.name, p.status) for p in port.projects()] == [
        ("Archive 2024", "Closed"),
        ("Sintel Shorts", "Active"),
    ]
    assert ("POST", "/api/v1/auth/access_token") in flow.requests


def test_user_login(flow):
    user = FlowTracker(flow.url, Credentials(FLOW_LOGIN, FLOW_PASSWORD)).connect()
    assert (user.name, user.login) == ("Arda Kutlu", FLOW_LOGIN)
    assert user.id.startswith("HumanUser:")


def test_bad_or_missing_credentials(flow):
    with pytest.raises(TrackerAuthError, match="wrong script name or key"):
        FlowTracker(flow.url, Credentials(FLOW_SCRIPT, token="nope")).connect()
    with pytest.raises(TrackerAuthError, match="wrong login or password"):
        FlowTracker(flow.url, Credentials(FLOW_LOGIN, "nope")).connect()
    with pytest.raises(TrackerAuthError, match="TIK_FLOW_SCRIPT_KEY"):
        open_tracker("flow", flow.url).connect()
    with pytest.raises(TrackerAuthError, match="needs its script name"):
        FlowTracker(flow.url, Credentials(token=FLOW_SCRIPT_KEY)).connect()


def test_server_down(closed_port):
    port = FlowTracker(f"http://127.0.0.1:{closed_port}", SCRIPT, timeout=2)
    with pytest.raises(TrackerUnavailable, match="Could not reach Flow"):
        port.connect()


def test_server_errors_are_unavailable(flow):
    port = FlowTracker(flow.url, SCRIPT)
    port.connect()
    flow.fail_with(502)
    with pytest.raises(TrackerUnavailable, match="502"):
        port.projects()


def test_bad_address():
    with pytest.raises(TrackerError, match="not a Flow Production Tracking address"):
        FlowTracker("studio.shotgrid.autodesk.com", SCRIPT)


def test_pull_maps_flow_to_the_port(flow):
    snapshot = FlowTracker(flow.url, SCRIPT, page_size=4).pull(flow.project_id)  # pages of 4
    assert snapshot.project.name == "Sintel Shorts"
    assert [e.id for e in entities_of(snapshot, "asset_type")] == [
        "AssetType:Character",
        "AssetType:Environment",
        "AssetType:Prop",
    ]
    hero = next(e for e in snapshot.entities if e.name == "Hero")
    assert (hero.id, hero.entity, hero.parent_id) == (
        flow.entity_id("Hero"),
        "asset",
        "AssetType:Character",
    )
    assert next(e for e in snapshot.entities if e.name == "Old Tree").canceled  # omt
    sh10 = next(e for e in snapshot.entities if e.name == "SH0010")
    # TM4's ShotGrid pairing: sg_cut_in/sg_cut_out -> start_frame/end_frame.
    assert dict(sh10.metadata) == {"start_frame": 1001, "end_frame": 1048}
    assert sh10.parent_id == flow.entity_id("SQ010")
    hero_tasks = [t for t in snapshot.tasks if t.entity_id == hero.id]
    # Named after the pipeline step, in the steps' order; statuses by their names.
    assert [(t.name, t.status) for t in hero_tasks] == [
        ("Modeling", "In Progress"),
        ("Shading", "Waiting to Start"),
        ("Rigging", "Waiting to Start"),
    ]
    assert all(t.id.startswith("Task:") for t in snapshot.tasks)


def test_episodes_when_the_site_has_them(flow):
    flow.add_episode("EP01")
    flow.add_sequence("SQ030", episode="EP01")
    snapshot = FlowTracker(flow.url, SCRIPT).pull(flow.project_id)
    (episode,) = entities_of(snapshot, "episode")
    sq30 = next(e for e in entities_of(snapshot, "sequence") if e.name == "SQ030")
    assert sq30.parent_id == episode.id


def test_a_site_without_episodes():
    with FakeFlow(episodes=False) as flow:
        snapshot = FlowTracker(flow.url, SCRIPT).pull(flow.project_id)
        assert entities_of(snapshot, "episode") == []
        assert len(entities_of(snapshot, "sequence")) == 2


def test_unknown_project(flow):
    with pytest.raises(TrackerNotFound):
        FlowTracker(flow.url, SCRIPT).pull("999")
    with pytest.raises(TrackerNotFound):
        FlowTracker(flow.url, SCRIPT).pull("not-a-number")


def test_post_publish_makes_a_version_and_a_note_and_sets_the_status(flow):
    port = FlowTracker(flow.url, SCRIPT)
    task = flow.task_id("SH0010", "Animation")
    posted = port.post_publish(
        task, "Published v001\n\nnotes", "rev", work="SH0010_Animation_main", version=1
    )
    assert (posted.task_id, posted.status) == (task, "Pending Review")
    (post,) = flow.posts
    assert (post["note_id"], post["version_id"], post["task_id"]) == (
        posted.id,
        posted.version_id,
        task,
    )
    assert (post["version_name"], post["version_status"]) == ("SH0010_Animation_main_v001", "rev")
    assert post["text"] == "Published v001\n\nnotes"
    assert flow.task_status("SH0010", "Animation") == "Pending Review"
    # No status: the task keeps its own, the version gets none.
    again = port.post_publish(task, "again", work="SH0010_Animation_main", version=2)
    assert again.status == "Pending Review" and flow.posts[-1]["version_status"] is None
    with pytest.raises(TrackerError, match="no task status"):
        port.post_publish(task, "x", "Approved by the moon")
    with pytest.raises(TrackerNotFound):
        port.post_publish("Task:999", "x")
    assert port.statuses() == ["Waiting to Start", "In Progress", "Pending Review", "Final", "Omit"]
    assert port.resolve_status("REV") == "Pending Review"


def test_a_user_login_signs_the_version(flow):
    port = FlowTracker(flow.url, Credentials(FLOW_LOGIN, FLOW_PASSWORD))
    port.post_publish(flow.task_id("Hero", "Modeling"), "hi", work="Hero_Modeling", version=3)
    assert flow.posts[0]["author"] == {"type": "HumanUser", "id": flow.user["id"]}


def test_an_expired_token_logs_in_again(flow):
    port = FlowTracker(flow.url, SCRIPT)
    port.connect()
    flow.tokens.clear()  # the site forgot every token
    assert port.project(flow.project_id).name == "Sintel Shorts"
    assert flow.requests.count(("POST", "/api/v1/auth/access_token")) == 2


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
    def opener(request, **kw):
        return _Stalled(error)

    with pytest.raises(TrackerUnavailable, match="Could not reach Flow"):
        FlowTracker("http://flow.test", SCRIPT, opener=opener).projects()
    with pytest.raises(TrackerUnavailable, match="Could not reach Flow"):
        web_login_poll("http://flow.test", "r1", opener=opener)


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
    with pytest.raises(TrackerUnavailable, match="failed"):
        FlowTracker("http://flow.test", SCRIPT, opener=_cut_error(502)).projects()
