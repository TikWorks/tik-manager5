"""The read methods the hub's browser uses: tree, details, presence, search, path lookup."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tik_manager5.core.records import Record
from tik_manager5.engine.errors import BatchRefused
from tik_manager5.sidecar.api import Dispatcher
from tik_manager5.sidecar.errors import InvalidParams, error_for

from ..engine.conftest import FakeSceneHandler
from .conftest import ARDA


def _extract(directory):
    (directory / "cache.abc").write_bytes(b"abc")
    return [("cache", directory / "cache.abc")]


def test_project_tree(api, opened):
    c = opened["call"]
    engine = api.project(opened["handle"]).engine
    v1 = engine.new_work_version(opened["work"]["id"], FakeSceneHandler())
    publish_id = engine.publish(v1.id, _extract, "cache").parent_id
    nodes = c("project.tree")["nodes"]
    by_id = {n["id"]: n for n in nodes}
    # Ordered by id. A publish's id is derived from its work's, so it sorts anywhere
    # within the millisecond its work was created: leave it out of the order check.
    assert [n["kind"] for n in nodes if n["kind"] != "publish"] == [
        "project",
        "subproject",
        "subproject",
        "task",
        "category",
        "work",
    ]
    assert [n["id"] for n in nodes if n["kind"] == "publish"] == [publish_id]
    assert by_id[opened["shot"]["id"]] == {
        "id": opened["shot"]["id"],
        "kind": "subproject",
        "parent_id": opened["seq"]["id"],
        "name": "SH010",
        "label": "SH010",
        "type": "shot",
        "status": None,
        "deleted": False,
        "conflicts": [],
        "trackers": [],
        "locked_by": "",
        "omitted": None,
        "deleted_info": None,
        "created_by": by_id[opened["shot"]["id"]]["created_by"],
    }
    assert by_id[opened["shot"]["id"]]["created_by"]
    assert by_id[opened["task"]["id"]]["type"] == ""
    # TM5-157: task kind and assignees on tasks, version counts on works (no file reads).
    assert by_id[opened["task"]["id"]]["task_kind"] == "shot"
    assert by_id[opened["task"]["id"]]["assignees"] == []
    work_node = by_id[opened["work"]["id"]]
    assert (work_node["version_count"], work_node["latest_number"]) == (1, 1)
    assert work_node["version_authors"] == [work_node["created_by"]]
    assert by_id[opened["category"]["id"]]["name"] == "Animation"
    assert by_id[opened["work"]["id"]]["type"] == "maya"
    assert by_id[publish_id]["parent_id"] == opened["work"]["id"]
    assert by_id[publish_id]["name"] == "anim_Animation_main"
    assert by_id[publish_id]["version_count"] == 1

    c("annotations.set", target_id=opened["shot"]["id"], field="label", value="Shot 10")
    c("annotations.set", target_id=publish_id, field="deleted", value=True)
    nodes = c("project.tree")["nodes"]
    assert {n["id"]: n["label"] for n in nodes}[opened["shot"]["id"]] == "Shot 10"
    assert publish_id not in {n["id"] for n in nodes}
    everything = c("project.tree", include_deleted=True)["nodes"]
    assert {n["id"]: n["deleted"] for n in everything}[publish_id] is True


def test_work_versions_details(api, opened, tmp_path):
    c = opened["call"]
    work_id = opened["work"]["id"]
    engine = api.project(opened["handle"]).engine
    v1 = engine.new_work_version(work_id, FakeSceneHandler(), notes="blocking")
    v2 = engine.new_work_version(work_id, FakeSceneHandler(thumbnail_ok=False))
    details = c("work_versions.details", work_id=work_id)["work_versions"]
    assert [d["record"]["body"]["number"] for d in details] == [1, 2]
    first, second = details
    assert first["record"]["id"] == v1.id
    assert first["abs_path"] == str(tmp_path / v1.body["scene_path"])
    assert first["scene_exists"] is True
    assert first["thumbnail_path"] == str(tmp_path / v1.body["thumbnail"])
    assert first["published"] is False and first["deleted"] is False
    assert first["out_of_date"] == 0  # no inputs (TM5-173)
    assert second["thumbnail_path"] is None

    (tmp_path / v2.body["scene_path"]).unlink()
    details = c("work_versions.details", work_id=work_id)["work_versions"]
    assert details[1]["scene_exists"] is False

    c("annotations.set", target_id=v2.id, field="deleted", value=True)
    assert len(c("work_versions.details", work_id=work_id)["work_versions"]) == 1
    everything = c("work_versions.details", work_id=work_id, include_deleted=True)
    assert len(everything["work_versions"]) == 2


def test_work_versions_details_refuses_paths_outside_the_root(api, opened, tmp_path):
    from tik_manager5.sidecar.api import _project_file

    engine = api.project(opened["handle"]).engine
    assert _project_file(engine, "../outside.ma") is None
    assert _project_file(engine, "") is None
    assert _project_file(engine, None) is None
    inside = _project_file(engine, "a/b.ma")
    assert inside == {"abs_path": str(tmp_path / "a" / "b.ma"), "exists": False}


def test_work_versions_details_wrong_kind(opened):
    from tik_manager5.engine.errors import WrongKind

    with pytest.raises(WrongKind):
        opened["call"]("work_versions.details", work_id=opened["task"]["id"])


def test_publish_versions_details(api, opened, tmp_path):
    c = opened["call"]
    work_id = opened["work"]["id"]
    engine = api.project(opened["handle"]).engine
    engine.set_setting("publish", "stable_paths", "none")  # on by default
    v1 = engine.new_work_version(work_id, FakeSceneHandler())

    def extract(directory):
        (directory / "cache.abc").write_bytes(b"abc")
        (directory / "preview.mov").write_bytes(b"mov")
        return [("cache", directory / "cache.abc"), ("preview", directory / "preview.mov")]

    empty = c("publish_versions.details", work_id=work_id)
    assert empty == {
        "publish_id": None,
        "live_id": None,
        "promoted_id": None,
        "stable": {},
        "publish_versions": [],
    }
    pub1 = engine.publish(v1.id, extract, "cache")
    pub2 = engine.publish(v1.id, extract, "cache", inputs=[pub1.id])
    engine.promote_publish_version(pub1.id)
    result = c("publish_versions.details", work_id=work_id)
    assert result["publish_id"] == pub1.parent_id
    assert result["live_id"] == pub2.id and result["promoted_id"] == pub1.id
    first, second = result["publish_versions"]
    assert first["record"]["id"] == pub1.id and first["is_live"] is False
    assert first["is_promoted"] is True and second["is_promoted"] is False
    assert second["is_live"] is True
    roles = {e["role"]: e for e in first["elements"]}
    assert roles["cache"]["entry"] is True and roles["preview"]["entry"] is False
    assert roles["cache"]["exists"] is True
    assert roles["cache"]["abs_path"] == str(tmp_path / roles["cache"]["path"])
    assert roles["cache"]["size"] == 3
    assert second["inputs"] == [
        {
            "id": pub1.id,
            "number": 1,
            "publish_id": pub1.parent_id,
            "publish_label": "anim_Animation_main",
            "sources": ["given"],
            "in_scene": None,
        }
    ]
    # The work version's thumbnail is kept in the package (TM5-167).
    assert Path(first["thumbnail_path"]).as_posix().endswith("v001/thumbnail.jpg")
    assert result["stable"] == {}
    # Its input is no longer the live publish version: the lists badge it (TM5-173).
    assert (first["out_of_date"], second["out_of_date"]) == (0, 1)

    engine.set_setting("publish", "stable_paths", "live_promoted")
    assert engine.publishing.refresh_stable_paths(pub1.parent_id) == []
    stable = c("publish_versions.details", work_id=work_id)["stable"]
    assert stable["live"]["publish_version_id"] == pub2.id and stable["live"]["number"] == 2
    assert stable["promoted"]["number"] == 1
    assert stable["live"]["path"].endswith("LIVE")
    unchecked = c("publish_versions.details", work_id=work_id, check_files=False)
    assert unchecked["stable"] == stable


def test_publish_versions_details_wrong_kind(opened):
    from tik_manager5.engine.errors import WrongKind

    with pytest.raises(WrongKind):
        opened["call"]("publish_versions.details", work_id=opened["category"]["id"])


def test_presence_who_has_open(api, rpc, opened, tmp_path):
    c = opened["call"]
    work_id = opened["work"]["id"]
    assert c("presence.who_has_open", work_ids=[work_id]) == {"works": {work_id: []}}

    # Adam opens the work from his own engine (same backend, another actor).
    adam = rpc.call("project.open", {"project_root": str(tmp_path), "principal": "adam"})
    adam_engine = api.project(adam["handle"]).engine
    v1 = adam_engine.new_work_version(work_id, FakeSceneHandler())
    adam_engine.open_presence(work_id, v1.id, dcc="maya")
    # The hub's own actor (the artist's DCC on this machine) is shown too, by default.
    mine = api.project(opened["handle"]).engine
    mine.open_presence(work_id, dcc="houdini")

    seen = c("presence.who_has_open", work_ids=[work_id])["works"][work_id]
    assert {s["user"] for s in seen} == {"adam", "arda"}
    adam_note = next(s for s in seen if s["user"] == "adam")
    assert adam_note["state"] == "assumed"  # first sight: not watched a full window yet
    assert adam_note["dcc"] == "maya"
    assert adam_note["actor"] == "adam@ws1"
    assert adam_note["beat"] == 1
    assert adam_note["work_version_id"] == v1.id and adam_note["work_version_number"] == 1
    arda_note = next(s for s in seen if s["user"] == "arda")
    assert arda_note["work_version_id"] is None and arda_note["work_version_number"] is None
    assert adam_note["since"]

    adam_engine.heartbeat(work_id)
    again = c("presence.who_has_open", work_ids=[work_id])["works"][work_id]
    assert next(s for s in again if s["user"] == "adam")["state"] == "live"

    others = c("presence.who_has_open", work_ids=[work_id], include_self=False)["works"]
    assert [s["user"] for s in others[work_id]] == ["adam"]

    adam_engine.close_presence(work_id)
    after = c("presence.who_has_open", work_ids=[work_id], include_self=False)["works"]
    assert after[work_id] == []


def test_presence_rejects_bad_ids(opened):
    with pytest.raises(InvalidParams):
        opened["call"]("presence.who_has_open", work_ids=["nope"])


def test_search_works(api, opened):
    c = opened["call"]
    engine = api.project(opened["handle"]).engine
    v1 = engine.new_work_version(opened["work"]["id"], FakeSceneHandler())
    other_task = c("create.task", parent_id=opened["seq"]["id"], name="layout", categories=["Lo"])
    (other_category,) = c("records.children", parent_id=other_task["id"], kind="category")[
        "records"
    ]
    other = c("create.work", category_id=other_category["id"], name="blockout", dcc="blender")

    by_work = c("search.works", query="MAIN")["hits"]
    assert [h["work"]["id"] for h in by_work] == [opened["work"]["id"]]
    hit = by_work[0]
    assert hit["matched"] == "work"
    assert hit["task_id"] == opened["task"]["id"]
    assert hit["category_id"] == opened["category"]["id"]
    assert [p["label"] for p in hit["path"]] == ["Demo", "SEQ01", "SH010", "anim", "Animation"]
    assert hit["latest"]["id"] == v1.id

    # Work names carry the task and category (anim_Animation_main): match on the work first.
    assert [h["matched"] for h in c("search.works", query="animation")["hits"]] == ["work"]
    by_subproject = c("search.works", query="seq01")["hits"]
    assert {h["work"]["id"] for h in by_subproject} == {opened["work"]["id"], other["id"]}
    assert all(h["matched"] == "subproject" for h in by_subproject)
    assert c("search.works", query="seq01", limit=1)["truncated"] is True
    assert c("search.works", query="blockout")["hits"][0]["latest"] is None

    c("annotations.set", target_id=opened["shot"]["id"], field="deleted", value=True)
    assert c("search.works", query="main")["hits"] == []
    with pytest.raises(InvalidParams):
        c("search.works", query="  ")


def test_context_for_path(api, opened, tmp_path):
    c = opened["call"]
    engine = api.project(opened["handle"]).engine
    v1 = engine.new_work_version(opened["work"]["id"], FakeSceneHandler())
    found = c("work_versions.context_for_path", path=str(tmp_path / v1.body["scene_path"]))
    assert found["work_version_id"] == v1.id and found["number"] == 1
    assert found["work_id"] == opened["work"]["id"]
    assert c("work_versions.context_for_path", path=str(tmp_path / "nothing.ma")) is None
    outside = str(tmp_path.parent / "outside.ma")
    assert c("work_versions.context_for_path", path=outside) is None


def test_hub_methods_over_file_store(tmp_path):
    """The same calls against the default FileStore, as the real hub uses them."""
    from tik_manager5.engine import Principal
    from tik_manager5.sidecar.api import SidecarApi

    rpc = Dispatcher(SidecarApi(Principal("arda", "Arda", "user"), host="ws1"))
    handle = rpc.call("project.open", {"project_root": str(tmp_path)})["handle"]
    project = rpc.call("create.project", {"handle": handle, "name": "Demo"})
    task = rpc.call(
        "create.task",
        {"handle": handle, "parent_id": project["id"], "name": "model", "categories": ["Model"]},
    )
    category = rpc.call("create.category", {"handle": handle, "task_id": task["id"], "name": "Rig"})
    rpc.call(
        "create.work",
        {"handle": handle, "category_id": category["id"], "name": "hero", "dcc": "maya"},
    )
    kinds = [n["kind"] for n in rpc.call("project.tree", {"handle": handle})["nodes"]]
    assert kinds == ["project", "task", "category", "category", "work"]
    hits = rpc.call("search.works", {"handle": handle, "query": "hero"})["hits"]
    assert len(hits) == 1


def test_details_without_file_checks(api, opened, tmp_path, monkeypatch):
    """check_files false: no file system call per version (a share is slow), and the
    existence fields are null for files.exist to fill in for what is on screen."""
    c = opened["call"]
    work_id = opened["work"]["id"]
    engine = api.project(opened["handle"]).engine
    v1 = engine.new_work_version(work_id, FakeSceneHandler())

    def extract(directory):
        (directory / "cache.abc").write_bytes(b"abc")
        return [("cache", directory / "cache.abc")]

    engine.publish(v1.id, extract, "cache")
    stats = []
    real = type(tmp_path).is_file
    monkeypatch.setattr(type(tmp_path), "is_file", lambda self: stats.append(self) or real(self))
    (detail,) = c("work_versions.details", work_id=work_id, check_files=False)["work_versions"]
    assert detail["scene_exists"] is None
    assert detail["abs_path"] == str(tmp_path / v1.body["scene_path"])
    assert detail["thumbnail_path"] == str(tmp_path / v1.body["thumbnail"])
    (pv,) = c("publish_versions.details", work_id=work_id, check_files=False)["publish_versions"]
    assert pv["elements"][0]["exists"] is None and pv["elements"][0]["abs_path"]
    assert stats == []

    scene = detail["abs_path"]
    outside = str(tmp_path.parent / "elsewhere.ma")
    folder = str(Path(scene).parent)  # a bundle element is a folder
    found = c("files.exist", paths=[scene, scene + ".gone", outside, folder])["exists"]
    assert found == {scene: True, scene + ".gone": False, outside: False, folder: True}

    # A missing path costs one stat, not one per kind of entry (a round trip on a share).
    gone = os.path.abspath(scene + ".gone")
    stats.clear()
    os_stats = []
    real_stat, real_path_stat = os.stat, Path.stat
    # Which one pathlib calls depends on the Python version: count both.
    monkeypatch.setattr(
        os, "stat", lambda path, *a, **k: os_stats.append(str(path)) or real_stat(path, *a, **k)
    )
    monkeypatch.setattr(
        Path, "stat", lambda self, *a, **k: stats.append(str(self)) or real_path_stat(self, *a, **k)
    )
    assert c("files.exist", paths=[gone])["exists"] == {gone: False}
    assert max(stats.count(gone), os_stats.count(gone)) == 1


def test_projects_index_in_a_local_cache(tmp_path):
    """With cache_dir, an opened project keeps its index in SQLite on local disk, so the
    next open reads only new events instead of every record on the share."""
    from tik_manager5.cache import LocalCache
    from tik_manager5.cache.location import cache_file
    from tik_manager5.sidecar.api import Dispatcher, SidecarApi

    root = tmp_path / "show"
    root.mkdir()
    caches = tmp_path / "caches"
    rpc = Dispatcher(SidecarApi(ARDA, host="ws1", cache_dir=caches))
    handle = rpc.call("project.open", {"project_root": str(root)})["handle"]
    rpc.call("create.project", {"handle": handle, "name": "Show"})
    engine = rpc.api.project(handle).engine
    assert isinstance(engine.index.cache, LocalCache)
    assert cache_file(caches, root, "arda@ws1").is_file()
    rpc.call("project.close", {"handle": handle})

    again = Dispatcher(SidecarApi(ARDA, host="ws1", cache_dir=caches))
    handle = again.call("project.open", {"project_root": str(root)})["handle"]
    names = [n["label"] for n in again.call("project.tree", {"handle": handle})["nodes"]]
    assert names == ["Show"]


def test_a_local_cache_keeps_no_connection_per_request_and_closes_with_its_handle(tmp_path):
    """The server answers each request on a new thread: a thread that ended leaves no open
    SQLite connection behind, and project.close releases the file handles (at once, or as
    soon as a snapshot being written is done)."""
    import threading

    from tik_manager5.sidecar.api import Dispatcher, SidecarApi

    root = tmp_path / "show"
    root.mkdir()
    rpc = Dispatcher(SidecarApi(ARDA, host="ws1", cache_dir=tmp_path / "caches"))
    handle = rpc.call("project.open", {"project_root": str(root)})["handle"]
    rpc.call("create.project", {"handle": handle, "name": "Show"})
    cache = rpc.api.project(handle).engine.index.cache
    for _ in range(20):
        thread = threading.Thread(target=rpc.call, args=("project.tree", {"handle": handle}))
        thread.start()
        thread.join()
    assert len(cache._conns) <= 2
    rpc.call("project.close", {"handle": handle})
    # A snapshot still being written (the tree reads above start one) leaves the close to a
    # background thread that runs once it is done (OpenProject.release): wait for it.
    _wait_until(lambda: cache._conns == [])


def _open_cached_project(tmp_path):
    from tik_manager5.sidecar.api import Dispatcher, SidecarApi

    root = tmp_path / "show"
    root.mkdir()
    rpc = Dispatcher(SidecarApi(ARDA, host="ws1", cache_dir=tmp_path / "caches"))
    handle = rpc.call("project.open", {"project_root": str(root)})["handle"]
    rpc.call("create.project", {"handle": handle, "name": "Show"})
    return rpc, handle


def _wait_until(condition, timeout=5.0):
    import time

    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def test_project_close_does_not_wait_for_a_request_holding_the_project(tmp_path):
    """project.close runs on the hub's UI thread (and close_all on a DCC's main thread):
    a send or verify holding the project lock must not freeze it. The cache closes once
    that request lets go."""
    import threading
    import time

    rpc, handle = _open_cached_project(tmp_path)
    project = rpc.api.project(handle)
    cache = project.engine.index.cache
    held, let_go = threading.Event(), threading.Event()

    def busy_request():
        with project.lock:
            held.set()
            let_go.wait(10)

    request = threading.Thread(target=busy_request)
    request.start()
    held.wait(5)
    try:
        started = time.monotonic()
        assert rpc.call("project.close", {"handle": handle}) is not None
        assert time.monotonic() - started < 0.5
        assert cache._conns  # still in use by the request
    finally:
        let_go.set()
        request.join()
    _wait_until(lambda: cache._conns == [])


def test_project_close_does_not_wait_for_a_snapshot_being_written(tmp_path):
    import threading
    import time

    rpc, handle = _open_cached_project(tmp_path)
    cache = rpc.api.project(handle).engine.index.cache
    let_go = threading.Event()
    writer = threading.Thread(target=let_go.wait, args=(10,), daemon=True)
    writer.start()
    cache._snapshot_thread = writer  # a snapshot slowly written to the share
    try:
        started = time.monotonic()
        rpc.api.close_all()
        assert time.monotonic() - started < 0.5
        assert cache._conns
    finally:
        let_go.set()
    _wait_until(lambda: cache._conns == [])


def test_close_all_can_wait_for_a_snapshot_being_written(tmp_path):
    """A sidecar about to exit waits for caches closing in the background, even those of
    projects engine.shutdown already closed, so a snapshot is not cut off halfway."""
    import threading
    import time

    rpc, handle = _open_cached_project(tmp_path)
    cache = rpc.api.project(handle).engine.index.cache
    let_go = threading.Event()
    writer = threading.Thread(target=let_go.wait, args=(10,), daemon=True)
    writer.start()
    cache._snapshot_thread = writer
    rpc.api.close_all()  # engine.shutdown: returns at once
    assert cache._conns
    threading.Timer(0.2, let_go.set).start()
    started = time.monotonic()
    rpc.api.close_all(wait=5)  # serve.run's shutdown
    assert time.monotonic() - started >= 0.15
    assert cache._conns == []
    assert not writer.is_alive()


def test_cache_files_differ_per_project_and_actor(tmp_path):
    from tik_manager5.cache.location import cache_file

    a = cache_file(tmp_path, "/mnt/a/show", "arda@ws1")
    assert a == cache_file(tmp_path, "/mnt/a/show/", "arda@ws1")
    assert a != cache_file(tmp_path, "/mnt/b/show", "arda@ws1")
    assert a != cache_file(tmp_path, "/mnt/a/show", "adam@ws1")
    assert a.name.startswith("show-") and a.suffix == ".sqlite"


def test_engines_with_different_cache_schemas_never_share_a_cache_file(tmp_path, monkeypatch):
    """A hub and a DCC on one workstation share an actor; after an update they may run
    different cache schemas. Neither may delete the file the other still has open."""
    import threading

    import tik_manager5.cache.local as local
    from tik_manager5.cache import LocalCache
    from tik_manager5.cache.location import cache_file
    from tik_manager5.store.memory import MemoryStore

    old = local.CACHE_SCHEMA_VERSION
    path_a = cache_file(tmp_path, "/mnt/a/show", "arda@ws1")
    assert path_a.name.endswith(f"-v{old}.sqlite")
    a = LocalCache(path_a, MemoryStore("arda@ws1"))
    a.refresh()
    monkeypatch.setattr(local, "CACHE_SCHEMA_VERSION", old + 1)
    path_b = cache_file(tmp_path, "/mnt/a/show", "arda@ws1")
    assert path_b != path_a
    b = LocalCache(path_b, MemoryStore("arda@ws1"))
    b.refresh()
    assert path_a.is_file()

    seen = []

    def read_version():
        seen.extend(a._conn().execute("SELECT version FROM schema_version").fetchall())

    thread = threading.Thread(target=read_version)
    thread.start()
    thread.join()
    assert seen == [(old,)]
    a.refresh()
    a.close()
    b.close()


def test_opening_a_project_removes_cache_files_of_older_schemas(tmp_path):
    """A version bump starts a new cache file; the old ones (and the unversioned file from
    before versioned names) go when the project opens, unless a process still has one open.
    A newer engine's file stays: the hub may already run the next version."""
    import sqlite3

    from tik_manager5.cache.local import CACHE_SCHEMA_VERSION
    from tik_manager5.cache.location import cache_file
    from tik_manager5.sidecar.api import SidecarApi
    from tik_manager5.store.memory import MemoryStore

    root = tmp_path / "show"
    root.mkdir()
    caches = tmp_path / "caches"
    caches.mkdir()
    current = cache_file(caches, root, "arda@ws1")
    prefix = current.name[: -len(f"-v{CACHE_SCHEMA_VERSION}.sqlite")]
    legacy = caches / f"{prefix}.sqlite"
    older = caches / f"{prefix}-v{CACHE_SCHEMA_VERSION - 1}.sqlite"
    in_use = caches / f"{prefix}-v{CACHE_SCHEMA_VERSION - 2}.sqlite"
    newer = caches / f"{prefix}-v{CACHE_SCHEMA_VERSION + 1}.sqlite"
    other = caches / "show-0123456789abcdef-v1.sqlite"
    for path in (older, newer, other):
        path.write_bytes(b"")
    held = sqlite3.connect(str(in_use), isolation_level=None)
    held.execute("PRAGMA journal_mode=WAL")
    held.execute("CREATE TABLE t (x)")
    # A process that crashed with the legacy file open left its -wal and -shm behind.
    for suffix in ("", "-wal", "-shm"):
        Path(str(legacy) + suffix).write_bytes(Path(str(in_use) + suffix).read_bytes())

    cache = SidecarApi(ARDA, host="ws1", cache_dir=caches)._cache_for(
        root, "arda@ws1", MemoryStore("arda@ws1")
    )
    try:
        assert cache is not None
        names = {p.name for p in caches.iterdir()}
        assert legacy.name not in names and older.name not in names
        assert not any(n.startswith(legacy.name + "-") for n in names)
        assert {current.name, newer.name, other.name, in_use.name} <= names
    finally:
        cache.close()
        held.close()


def test_publish_versions_dependencies(api, opened):
    c = opened["call"]
    work_id = opened["work"]["id"]
    engine = api.project(opened["handle"]).engine
    v1 = engine.new_work_version(work_id, FakeSceneHandler())

    def extract(directory):
        (directory / "cache.abc").write_bytes(b"abc")
        return [("cache", directory / "cache.abc")]

    pub1 = engine.publish(v1.id, extract, "cache")
    pub2 = engine.publish(v1.id, extract, "cache", inputs=[pub1.id])
    up = c("publish_versions.dependencies", record_id=pub2.id)
    (used,) = up["root"]["children"]
    assert used["id"] == pub1.id and used["out_of_date"] and up["out_of_date"] == 1
    down = c("publish_versions.dependencies", record_id=work_id, direction="down")
    assert down["root"]["kind"] == "publish" and down["root"]["children"] == []


def test_ingests_are_recorded_and_the_closure_reaches_them(api, opened):
    """TM5-175: a tool with no integration records an ingest; the closure lists it."""
    c = opened["call"]
    work_id = opened["work"]["id"]
    engine = api.project(opened["handle"]).engine
    v1 = engine.new_work_version(work_id, FakeSceneHandler())
    pub1 = engine.publish(v1.id, _extract, "cache")
    v2 = engine.new_work_version(work_id, FakeSceneHandler())
    note = c("work_versions.record_ingest", work_version_id=v2.id, input_id=pub1.id, mode="import")
    assert note["body"]["value"] == {"state": "in", "route": "sidecar", "mode": "import"}
    assert c("work_versions.record_ingest", work_version_id=v2.id, input_id=pub1.id) is None
    (item,) = c("publish_versions.tracked_inputs", record_id=v2.id)["inputs"]
    assert item["id"] == pub1.id and item["sources"] == ["ingest"]
    details = c("work_versions.details", work_id=work_id)["work_versions"]
    newest = next(d for d in details if d["record"]["id"] == v2.id)
    assert [i["id"] for i in newest["inputs"]] == [pub1.id]
    assert newest["inputs"][0]["sources"] == ["ingest"]

    found = c("publish_versions.closure", record_id=v2.id)
    assert [n["id"] for n in found["records"]] == [pub1.id]
    (entry,) = found["files"]
    assert entry["role"] == "cache" and entry["size"] == 3 and len(entry["sha256"]) == 64
    checked = c("publish_versions.closure", record_id=v2.id, verify=True)
    assert checked["files"][0]["ok"] and checked["totals"]["problems"] == 0
    bare = c("publish_versions.closure", record_id=v2.id, files=False)
    assert bare["files"] == []

    removed = c("work_versions.record_removal", work_version_id=v2.id, input_id=pub1.id)
    assert removed["body"]["value"]["state"] == "removed"
    assert c("publish_versions.tracked_inputs", record_id=v2.id)["inputs"] == []
    assert c("work_versions.record_removal", work_version_id=v2.id, input_id=pub1.id) is None


def test_omit_and_revive(api, opened):
    c = opened["call"]
    work_id = opened["work"]["id"]
    record = c("records.omit", record_id=work_id, reason="a duplicate")
    assert record["body"]["value"] == "omitted"
    node = next(n for n in c("project.tree")["nodes"] if n["id"] == work_id)
    assert node["status"] == "omitted"
    assert (node["omitted"]["by"], node["omitted"]["reason"]) == ("arda", "a duplicate")
    engine = api.project(opened["handle"]).engine
    engine.set_setting("publish", "omitted_closes", True)
    with pytest.raises(Exception, match="revive it to save new work versions"):
        engine.new_work_version(work_id, FakeSceneHandler())
    c("records.revive", record_id=work_id)
    node = next(n for n in c("project.tree")["nodes"] if n["id"] == work_id)
    assert node["status"] is None and node["omitted"] is None
    with pytest.raises(Exception, match="expected a task or work or publish"):
        c("records.omit", record_id=opened["category"]["id"])


def test_delete_impact_reason_restore_with_parents_and_purge(api, opened, tmp_path):
    c = opened["call"]
    engine = api.project(opened["handle"]).engine
    v1 = engine.new_work_version(opened["work"]["id"], FakeSceneHandler())
    assert c("records.delete_impact", record_id=opened["task"]["id"])["counts"] == {
        "subproject": 0,
        "task": 0,
        "category": 1,
        "work": 1,
        "work_version": 1,
        "publish_version": 0,
    }
    c("work_versions.delete", work_version_id=v1.id, reason="bad save")
    c("structure.delete", record_id=opened["task"]["id"], reason="wrong task")
    tree = c("project.tree", include_deleted=True)["nodes"]
    task = next(n for n in tree if n["id"] == opened["task"]["id"])
    assert (task["deleted_info"]["by"], task["deleted_info"]["reason"]) == ("arda", "wrong task")
    c("work_versions.restore", work_version_id=v1.id, with_parents=True)
    assert not engine.is_deleted(opened["task"]["id"])
    (detail,) = c("work_versions.details", work_id=opened["work"]["id"])["work_versions"]
    assert detail["deleted_info"] is None

    c("works.delete", work_id=opened["work"]["id"], reason="duplicate")
    planned = c("purge.plan")
    (item,) = planned["items"]
    assert item["record_id"] == opened["work"]["id"] and item["reason"] == "duplicate"
    assert planned["size"] == item["size"] > 0
    done = c("purge.run", record_ids=[item["record_id"]])
    assert done["purged"] == [opened["work"]["id"]] and done["freed"] > 0
    assert not (tmp_path / v1.body["scene_path"]).exists()
    assert c("purge.plan")["items"] == []


def test_replace_a_thumbnail_and_read_the_history(api, opened, tmp_path):
    c = opened["call"]
    engine = api.project(opened["handle"]).engine
    v1 = engine.new_work_version(opened["work"]["id"], FakeSceneHandler())
    grab = tmp_path / "grab.png"
    grab.write_bytes(b"\x89PNG")
    done = c("records.replace_thumbnail", record_id=v1.id, source_path=str(grab), source="screen")
    assert (
        done["abs_path"].endswith(".png")
        and done["path"] == done["annotation"]["body"]["value"]["path"]
    )
    (detail,) = c("work_versions.details", work_id=opened["work"]["id"])["work_versions"]
    assert detail["thumbnail_path"] == done["abs_path"]
    history = c("records.thumbnails", record_id=v1.id)["thumbnails"]
    assert [(h["source"], h["current"], h["exists"]) for h in history] == [
        ("screen", True, True),
        ("saved", False, True),
    ]
    with pytest.raises(Exception, match="source"):
        c("records.replace_thumbnail", record_id=v1.id, source_path=str(grab), source="camera")


def test_read_a_versions_previews(api, opened):
    c = opened["call"]
    engine = api.project(opened["handle"]).engine
    v1 = engine.new_work_version(opened["work"]["id"], FakeSceneHandler())
    (detail,) = c("work_versions.details", work_id=opened["work"]["id"])["work_versions"]
    assert (detail["previews"], detail["preview_media"]) == (0, None)
    folder = engine.new_preview_folder(v1.id)
    frames = folder / "frames"
    frames.mkdir()
    for frame in (1, 2):
        (frames / f"cam.{frame:04d}.jpg").write_bytes(b"jpg")
    engine.record_preview(v1.id, folder, [("preview", frames)], label="first")
    (folder2 := engine.new_preview_folder(v1.id)).joinpath("cam.mp4").write_bytes(b"mp4")
    engine.record_preview(v1.id, folder2, [("review", folder2 / "cam.mp4")])
    (detail,) = c("work_versions.details", work_id=opened["work"]["id"])["work_versions"]
    assert detail["previews"] == 2 and detail["preview_media"].endswith("cam.mp4")
    previews = c("records.previews", record_id=v1.id)["previews"]
    assert [p["label"] for p in previews] == ["", "first"]
    assert previews[0]["movies"][0]["exists"] and previews[0]["sequences"] == []
    (sequence,) = previews[1]["sequences"]
    assert (sequence["first"], sequence["last"], sequence["exists"]) == (1, 2, True)
    assert sequence["abs_first_file"].endswith("cam.0001.jpg")


def test_create_tasks_checks_every_parent_first(api, opened):
    c = opened["call"]
    project_id = opened["project"]["id"]
    shot_id = opened["shot"]["id"]
    with pytest.raises(BatchRefused) as refused:
        c("create.tasks", parent_ids=[project_id, shot_id], name="anim")
    data = error_for(refused.value)["data"]
    assert data["type"] == "BatchRefused"
    assert [p["record_id"] for p in data["problems"]] == [shot_id]
    names = {n["name"] for n in c("project.tree")["nodes"] if n["kind"] == "task"}
    assert names == {"anim"}  # nothing created at the root either
    made = c("create.tasks", parent_ids=[project_id, shot_id], name="fx", categories=["FX"])
    assert [t["parent_id"] for t in made["tasks"]] == [project_id, shot_id]


def test_a_list_reads_each_input_publish_once(api, opened, monkeypatch):
    c = opened["call"]
    engine = api.project(opened["handle"]).engine
    work_id = opened["work"]["id"]
    v1 = engine.new_work_version(work_id, FakeSceneHandler())
    pub1 = engine.publish(v1.id, _extract, "cache")
    pub2 = engine.publish(v1.id, _extract, "cache")
    for _ in range(4):
        engine.new_work_version(work_id, FakeSceneHandler(stamps=[pub1.id]))
    reads = []
    real = engine.ctx.store.read_pointer

    def counted(name):
        reads.append(name)
        return real(name)

    monkeypatch.setattr(engine.ctx.store, "read_pointer", counted)
    rows = c("work_versions.details", work_id=work_id)["work_versions"]
    assert [row["out_of_date"] for row in rows] == [0, 1, 1, 1, 1]
    assert reads.count(f"live/{pub2.parent_id}") == 1


def test_details_read_storage_and_conflicts_once_for_the_works_versions(api, opened, monkeypatch):
    """One storage_state call for all the rows (one presence read), and conflicts only
    for the work's own versions, not the whole project."""
    c = opened["call"]
    work_id = opened["work"]["id"]
    engine = api.project(opened["handle"]).engine
    versions = [engine.new_work_version(work_id, FakeSceneHandler()) for _ in range(3)]
    expected = engine.local.storage_state([v.id for v in versions])
    states, scopes = [], []
    real_state, real_conflicts = engine.local.storage_state, engine.index.conflicted_fields
    monkeypatch.setattr(
        engine.local, "storage_state", lambda ids: states.append(list(ids)) or real_state(ids)
    )
    monkeypatch.setattr(
        engine.index,
        "conflicted_fields",
        lambda ids=None: scopes.append(ids) or real_conflicts(ids),
    )
    details = c("work_versions.details", work_id=work_id)["work_versions"]
    assert states == [[v.id for v in versions]] and scopes == states
    assert [d["storage"] for d in details] == [expected[v.id] for v in versions]


def test_details_report_conflicts_of_their_own_versions_only(api, rpc, opened, tmp_path):
    c = opened["call"]
    work_id = opened["work"]["id"]
    engine = api.project(opened["handle"]).engine
    mine = engine.new_work_version(work_id, FakeSceneHandler())
    task = c("create.task", parent_id=opened["seq"]["id"], name="lay", categories=["Lo"])
    (category,) = c("records.children", parent_id=task["id"], kind="category")["records"]
    other_work = c("create.work", category_id=category["id"], name="blk", dcc="maya")
    theirs = engine.new_work_version(other_work["id"], FakeSceneHandler())
    adam = api.project(
        rpc.call("project.open", {"project_root": str(tmp_path), "principal": "adam"})["handle"]
    ).engine
    for target in (mine, theirs):
        for eng, status in ((engine, "wip"), (adam, "review")):
            body = {"field": "status", "value": status, "supersedes": []}
            eng.ctx.write(Record.new("annotation", target.id, eng.principal.id, body))
    details = c("work_versions.details", work_id=work_id)["work_versions"]
    assert [d["conflicts"] for d in details] == [["status"]]
    other = c("work_versions.details", work_id=other_work["id"])["work_versions"]
    assert [d["conflicts"] for d in other] == [["status"]]


def test_presence_reads_works_in_parallel_outside_the_project_lock(api, opened, monkeypatch):
    """Each work's notes are a folder listing on the share: they are read side by side,
    and another request can take the project lock meanwhile."""
    import threading

    from tik_manager5.core.ids import new_id

    project = api.project(opened["handle"])
    engine = project.engine
    work_id = opened["work"]["id"]
    engine.open_presence(work_id, dcc="maya")
    ids = [work_id] + [new_id() for _ in range(5)]
    both = threading.Barrier(2, timeout=5)  # two reads at once, or it breaks
    lock_free, real = [], engine.store.read_presence

    def read(scope_id):
        if scope_id in ids[:2]:
            both.wait()
        lock_free.append(_lock_free(project.lock))
        return real(scope_id)

    monkeypatch.setattr(engine.store, "read_presence", read)
    works = opened["call"]("presence.who_has_open", work_ids=ids)["works"]
    assert list(works) == ids and all(lock_free) and len(lock_free) == len(ids)
    assert [s["dcc"] for s in works[work_id]] == ["maya"]
    assert all(works[i] == [] for i in ids[1:])


def _lock_free(lock) -> bool:
    """Whether another thread could take ``lock`` now (an RLock lets its holder in)."""
    import threading

    got = []

    def probe():
        free = lock.acquire(blocking=False)
        if free:
            lock.release()
        got.append(free)

    thread = threading.Thread(target=probe)
    thread.start()
    thread.join()
    return got[0]
