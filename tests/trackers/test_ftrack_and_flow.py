"""ftrack and Flow through everything Kitsu goes through: link, sync (dry run, apply, a rename
on the tracker, never deleting), push on publish, an unreachable server, the CLI and the
sidecar. Each test runs once against the fake ftrack and once against the fake Flow; both
serve the Sintel Shorts project the fake Kitsu serves, so the tree is the same."""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from typing import Any

import pytest

from tik_manager5.cli import main
from tik_manager5.core.annotations import tracker_field
from tik_manager5.engine import Engine
from tik_manager5.sidecar.api import Dispatcher, SidecarApi
from tik_manager5.trackers import link_project, open_tracker, require_link
from tik_manager5.trackers.credentials import Credentials, load_credentials, save_credentials
from tik_manager5.trackers.links import record_link, record_links
from tik_manager5.trackers.push import pending_publish_versions, push_pending
from tik_manager5.trackers.sync import Sync

from .conftest import ARDA
from .fake_trackers import (
    FLOW_SCRIPT,
    FLOW_SCRIPT_KEY,
    FTRACK_KEY,
    FTRACK_USER,
    FakeFlow,
    FakeFtrack,
)
from .test_push import _publish
from .test_sync import DEFINED, TREE, count_records, find, paths


@dataclass
class Tracked:
    name: str
    label: str
    fake: Any
    login: str
    key: str
    #: The publish status as a person types it, and as the tracker spells it.
    status: tuple[str, str]

    @property
    def credentials(self) -> Credentials:
        return Credentials(self.login, token=self.key)


@pytest.fixture(params=["ftrack", "flow"])
def tracked(request):
    if request.param == "ftrack":
        with FakeFtrack() as fake:
            yield Tracked(
                "ftrack",
                "ftrack",
                fake,
                FTRACK_USER,
                FTRACK_KEY,
                ("pending review", "Pending Review"),
            )
    else:
        with FakeFlow() as fake:
            yield Tracked(
                "flow", "Flow", fake, FLOW_SCRIPT, FLOW_SCRIPT_KEY, ("rev", "Pending Review")
            )


@pytest.fixture
def linked_to(engine, tracked):
    """The project linked to the fake's Sintel Shorts, with the user's login saved."""
    save_credentials(tracked.name, tracked.fake.url, login=tracked.login, token=tracked.key)
    link_project(engine, tracked.name, tracked.fake.url, tracked.fake.project_id, "Sintel Shorts")
    return engine


def _sync(engine: Engine, name: str) -> Sync:
    link = require_link(engine, name)
    return Sync(engine, open_tracker(name, link.url), link)


def _apply(engine: Engine, name: str):
    syncer = _sync(engine, name)
    return syncer.apply(syncer.plan())


def test_login_failure(tracked):
    with pytest.raises(Exception, match="refused") as caught:
        open_tracker(
            tracked.name, tracked.fake.url, Credentials(tracked.login, token="wrong")
        ).connect()
    assert type(caught.value).__name__ == "TrackerAuthError"


def test_projects_and_link(engine, tracked, root):
    port = open_tracker(tracked.name, tracked.fake.url, tracked.credentials)
    assert port.connect().login == tracked.login
    names = [p.name for p in port.projects()]
    assert names == ["Archive 2024", "Sintel Shorts"]
    link_project(engine, tracked.name, port.url, tracked.fake.project_id, "Sintel Shorts")
    link = require_link(engine, tracked.name)
    assert (link.tracker, link.project_id) == (tracked.name, tracked.fake.project_id)
    for path in (root / ".tik").rglob("*.json"):  # the link, never the key
        assert tracked.key not in path.read_text(encoding="utf-8")


def test_dry_run_previews_tm4s_layout_and_writes_nothing(linked_to, tracked):
    before = count_records(linked_to)
    plan = _sync(linked_to, tracked.name).plan()
    assert count_records(linked_to) == before
    assert [c.path for c in plan.changes if c.op != "define"] == TREE
    assert plan.counts() == {"create": len(TREE), "link": 0, "update": 0, "define": len(DEFINED)}
    hero = next(c for c in plan.changes if c.path == "Assets/Character/Hero")
    assert hero.detail == f"New task from {tracked.label} asset 'Hero'"
    (canceled,) = plan.findings
    assert (canceled.code, canceled.path) == ("canceled", "Assets/Prop/Old Tree")
    assert plan.pulled["shot"] == 3 and plan.pulled["task"] == 13
    assert paths(linked_to) == []


def test_apply_links_every_record_and_resync_changes_nothing(linked_to, tracked, root):
    result = _apply(linked_to, tracked.name)
    assert result.failed == [] and len(result.applied) == len(TREE) + len(DEFINED)
    assert paths(linked_to) == TREE
    hero = find(linked_to, "Assets/Character/Hero")
    link = record_link(linked_to.index, hero, tracked.name)
    assert (link.entity, link.id, link.name) == ("asset", tracked.fake.entity_id("Hero"), "Hero")
    animation = find(linked_to, "Shots/SQ010/SH0010/Animation")
    assert record_link(linked_to.index, animation, tracked.name).id == tracked.fake.task_id(
        "SH0010", "Animation"
    )
    sh10 = linked_to.metadata(find(linked_to, "Shots/SQ010/SH0010").id).values
    assert (sh10["start_frame"], sh10["end_frame"]) == (1001, 1048)
    before = count_records(linked_to)
    assert _sync(linked_to, tracked.name).plan().changes == []
    _apply(linked_to, tracked.name)
    assert count_records(linked_to) == before
    other = Engine.open(root, ARDA, host="ws2")
    assert len(record_links(other.index, tracked.name)) == len(TREE)


def test_a_rename_on_the_tracker_changes_the_label_only(linked_to, tracked):
    _apply(linked_to, tracked.name)
    hero = find(linked_to, "Assets/Character/Hero")
    work = linked_to.create_work(find(linked_to, "Assets/Character/Hero/Modeling").id, "", "maya")
    tracked.fake.rename("Hero", "Sintel")
    plan = _sync(linked_to, tracked.name).plan()
    (change,) = plan.changes
    assert (change.op, change.path) == ("update", "Assets/Character/Hero")
    assert f"Renamed on {tracked.label}: 'Hero' -> 'Sintel'" in change.detail
    _sync(linked_to, tracked.name).apply(plan)
    linked_to.refresh()
    assert linked_to.label(hero.id) == "Sintel"
    assert linked_to.get(hero.id).body["name"] == "Hero"  # folders keep their names
    assert linked_to.get(work.id).body["name"] == "Hero_Modeling"
    assert _sync(linked_to, tracked.name).plan().changes == []


def test_gone_or_cancelled_on_the_tracker_is_reported_never_deleted(linked_to, tracked):
    _apply(linked_to, tracked.name)
    tracked.fake.delete("SH0020")
    tracked.fake.delete_task("Hero", "Shading")
    tracked.fake.cancel("Sword")
    plan = _sync(linked_to, tracked.name).plan()
    assert plan.changes == []
    found = {(f.code, f.path) for f in plan.findings}
    assert ("missing", "Shots/SQ010/SH0020") in found
    assert ("missing", "Assets/Character/Hero/Shading") in found
    assert ("canceled", "Assets/Prop/Sword") in found
    _apply(linked_to, tracked.name)
    assert paths(linked_to) == TREE


def test_new_episodes_shots_and_tasks_are_added(linked_to, tracked):
    _apply(linked_to, tracked.name)
    tracked.fake.add_episode("EP01")
    tracked.fake.add_sequence("SQ030", episode="EP01")
    tracked.fake.add_shot("SH0040", "SQ030", start_frame=1001, end_frame=1010)
    tracked.fake.add_task("SH0040", "Animation")
    plan = _sync(linked_to, tracked.name).plan()
    assert [(c.op, c.path) for c in plan.changes] == [
        ("create", "Shots/EP01"),
        ("create", "Shots/EP01/SQ030"),
        ("create", "Shots/EP01/SQ030/SH0040"),
        ("create", "Shots/EP01/SQ030/SH0040/Animation"),
    ]
    _sync(linked_to, tracked.name).apply(plan)
    assert linked_to.subproject_type(find(linked_to, "Shots/EP01").id) == "episode"
    sh40 = linked_to.metadata(find(linked_to, "Shots/EP01/SQ030/SH0040").id).values
    assert sh40["end_frame"] == 1010


def _marker(engine, record_id, name):
    engine.refresh()
    return engine.index.value(record_id, tracker_field(name))


def test_a_publish_posts_a_version_a_note_and_the_status(linked_to, tracked):
    link = require_link(linked_to, tracked.name)
    port = open_tracker(tracked.name, link.url)
    from tik_manager5.trackers import pick_status

    status = pick_status(port, tracked.status[0])
    assert status == tracked.status[1]
    link_project(
        linked_to, tracked.name, link.url, link.project_id, link.project_name, publish_status=status
    )
    _apply(linked_to, tracked.name)
    publish_version, _work = _publish(linked_to, find(linked_to, "Shots/SQ010/SH0010/Animation"))
    (post,) = tracked.fake.posts
    assert post["task_id"] == tracked.fake.task_id("SH0010", "Animation")
    assert post["text"] == (
        "Published SH0010_Animation_main v001 from Tik Manager (arda).\n\nready for review"
    )
    assert post["version_name"].startswith("SH0010_Animation_main")
    assert tracked.fake.task_status("SH0010", "Animation") == tracked.status[1]
    assert linked_to.publish_messages == [
        f"{tracked.label}: Posted to {tracked.label} ({tracked.status[1]})."
    ]
    marker = _marker(linked_to, publish_version.id, tracked.name)
    assert marker == {
        "state": "posted",
        "task_id": post["task_id"],
        "comment_id": post["note_id"],
        "status": tracked.status[1],
        "version_id": post["version_id"],
    }
    # Open in Flow / ftrack (TM5-146): the publish version opens the version it posted.
    from tik_manager5.trackers import entity_url

    (page,) = entity_url(linked_to, publish_version.id)
    assert page["label"] == tracked.label
    number = str(post["version_id"]).rpartition(":")[2]
    assert page["url"].endswith(
        f"/detail/Version/{number}" if tracked.name == "flow" else f"slideEntityId={number}"
    )


def test_an_unreachable_tracker_keeps_the_publish_and_retries(linked_to, tracked):
    _apply(linked_to, tracked.name)
    tracked.fake.fail_with(503)
    publish_version, _ = _publish(linked_to, find(linked_to, "Assets/Character/Hero/Modeling"))
    (line,) = linked_to.publish_messages
    assert line.startswith(f"{tracked.label}: not posted yet ({tracked.label} at http://127.0.0.1:")
    assert _marker(linked_to, publish_version.id, tracked.name)["state"] == "pending"
    assert [r.id for r in pending_publish_versions(linked_to, tracked.name)] == [publish_version.id]
    tracked.fake.fail_with(None)
    (outcome,) = push_pending(linked_to, tracked.name)
    assert outcome.state == "posted"
    assert len(tracked.fake.posts) == 1
    assert pending_publish_versions(linked_to, tracked.name) == []


def _run(capsys, *argv, stdin=None, monkeypatch=None):
    if stdin is not None:
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def test_the_cli_journey(tmp_path, capsys, monkeypatch, tracked, tracker_config):
    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show")
    url = tracked.fake.url
    code, _, err = _run(
        capsys,
        "tracker", "login", "--tracker", tracked.name, "--url", url, "--login", tracked.login,
        "--token-stdin", stdin="wrong\n", monkeypatch=monkeypatch,
    )  # fmt: skip
    assert code == 1 and "refused" in err
    assert not tracker_config.exists()
    code, out, err = _run(
        capsys,
        "tracker", "login", "--tracker", tracked.name, "--url", url, "--login", tracked.login,
        "--token-stdin", stdin=tracked.key + "\n", monkeypatch=monkeypatch,
    )  # fmt: skip
    assert code == 0, err
    assert out.splitlines()[0].startswith(f"Logged in to {tracked.label} at {url} as ")
    saved = load_credentials(tracked.name, url)
    assert (saved.login, saved.token) == (tracked.login, tracked.key)

    code, out, _ = _run(capsys, "tracker", "projects", "--tracker", tracked.name, "--url", url)
    assert code == 0 and "Sintel Shorts" in out

    code, out, err = _run(
        capsys,
        "tracker", "link", root, "--tracker", tracked.name, "--url", url,
        "--project", "sintel shorts", "--status", tracked.status[0],
    )  # fmt: skip
    assert code == 0, err
    assert out.splitlines()[0] == (
        f"Linked to {tracked.label} project 'Sintel Shorts' at {url} "
        f"(publish comments on, status {tracked.status[1]})"
    )

    # sync, push and unlink use the tracker the project is linked to.
    code, out, _ = _run(capsys, "tracker", "sync", root, "--dry-run")
    assert code == 0
    lines = out.splitlines()
    assert lines[1] == "Would change: 27 new, 0 linked, 0 updated, 5 categories defined"
    assert (
        f"  + task       Assets/Character/Hero  (New task from {tracked.label} asset 'Hero')"
        in lines
    )
    code, out, _ = _run(capsys, "tracker", "sync", root)
    assert (
        code == 0
        and out.splitlines()[1] == "Changed: 27 new, 0 linked, 0 updated, 5 categories defined"
    )
    code, out, _ = _run(capsys, "tracker", "sync", root, "--json")
    assert code == 0 and json.loads(out)["counts"] == {
        "create": 0,
        "link": 0,
        "update": 0,
        "define": 0,
    }

    code, out, _ = _run(capsys, "tracker", "status", root, "--check")
    assert code == 0
    assert out.splitlines()[0] == f"{tracked.label}: project 'Sintel Shorts' at {url}"
    assert "  linked: 5 subprojects, 8 tasks, 12 categories" in out.splitlines()
    assert out.splitlines()[-1].startswith("  connection: ok, logged in as ")

    code, out, _ = _run(capsys, "tracker", "push", root)
    assert (code, out.strip()) == (0, "Nothing waits to be posted.")
    code, out, _ = _run(capsys, "tracker", "unlink", root)
    assert code == 0 and out.startswith(f"Unlinked from {tracked.label}")


def test_the_cli_says_when_the_tracker_is_down(tmp_path, capsys, monkeypatch, tracked, closed_port):
    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show")
    down = f"http://127.0.0.1:{closed_port}"
    save_credentials(tracked.name, down, login=tracked.login, token=tracked.key)
    code, _, err = _run(
        capsys, "tracker", "link", root, "--tracker", tracked.name, "--url", down, "--project", "x"
    )
    assert code == 1 and f"Could not reach {tracked.label}" in err


def test_logins_from_the_environment(monkeypatch, tracked):
    names = {
        "ftrack": ("TIK_FTRACK_API_USER", "TIK_FTRACK_API_KEY"),
        "flow": ("TIK_FLOW_SCRIPT_NAME", "TIK_FLOW_SCRIPT_KEY"),
    }[tracked.name]
    monkeypatch.setenv(names[0], tracked.login)
    monkeypatch.setenv(names[1], tracked.key)
    found = load_credentials(tracked.name, tracked.fake.url)
    assert (found.login, found.token, found.source) == (
        tracked.login,
        tracked.key,
        f"environment ({names[1]})",
    )
    assert open_tracker(tracked.name, tracked.fake.url).connect().login == tracked.login


def test_the_sidecar_journey(root, tracked, tracker_config):
    rpc = Dispatcher(SidecarApi(ARDA, host="ws1"))
    handle = rpc.call("project.open", {"project_root": str(root)})["handle"]
    rpc.call("create.project", {"handle": handle, "name": "Sintel"})
    base = {"tracker": tracked.name, "url": tracked.fake.url}
    response = rpc.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tracker.login",
            "params": {**base, "login": tracked.login, "token": "wrong"},
        }
    )
    assert response["error"]["data"]["type"] == "TrackerAuthError"
    logged = rpc.call("tracker.login", {**base, "login": tracked.login, "token": tracked.key})
    assert logged["credentials"]["found"] and logged["credentials"]["login"] == tracked.login
    projects = rpc.call("tracker.projects", base)["projects"]
    sintel = next(p for p in projects if p["name"] == "Sintel Shorts")
    linked = rpc.call(
        "tracker.link",
        {"handle": handle, **base, "project_id": sintel["id"], "publish_status": tracked.status[0]},
    )
    assert linked["link"]["publish_status"] == tracked.status[1]
    assert rpc.call("tracker.statuses", {"handle": handle, "tracker": tracked.name})["statuses"]
    preview = rpc.call("tracker.sync", {"handle": handle, "tracker": tracked.name})
    assert (preview["dry_run"], preview["label"], len(preview["changes"])) == (
        True,
        tracked.label,
        len(TREE) + len(DEFINED),
    )
    applied = rpc.call(
        "tracker.sync", {"handle": handle, "tracker": tracked.name, "dry_run": False}
    )
    assert applied["applied"] == len(TREE) + len(DEFINED) and applied["failed"] == []
    tree = rpc.call("project.tree", {"handle": handle})
    nodes = tree["nodes"] if isinstance(tree, dict) else tree
    hero = next(n for n in nodes if n.get("label") == "Hero")
    assert hero["trackers"][0]["tracker"] == tracked.name
    assert hero["trackers"][0]["label"] == tracked.label
    status = rpc.call("tracker.status", {"handle": handle})
    assert [link["tracker"] for link in status["links"]] == [tracked.name]
