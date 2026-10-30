from __future__ import annotations

import logging
import sqlite3
import threading
import time

import pytest

from tests.cache.helpers import FlakyStore, annotate, make, snapshot
from tik_manager5.cache import CACHE_SCHEMA_VERSION, AnnotationRef, LocalCache, pick_annotation
from tik_manager5.core.records import Record
from tik_manager5.store.memory import MemoryBackend, MemoryStore


@pytest.fixture
def backend():
    return MemoryBackend()


@pytest.fixture
def store(backend):
    return FlakyStore("arda@ws1", backend)


@pytest.fixture
def bob(backend):
    return MemoryStore("bob@ws2", backend)


def _project(store):
    project = make(store, "project", None, {"name": "Demo", "settings": {}})
    shot = make(store, "subproject", project.id, {"name": "sh010", "subproject_type": "shot"})
    task = make(store, "task", shot.id, {"name": "anim"})
    category = make(store, "category", task.id, {"name": "Animation"})
    work = make(store, "work", category.id, {"name": "anim_Animation_main", "dcc": "maya"})
    return project, shot, task, category, work


def _publish(store, work):
    return make(store, "publish", work.id, {"name": work.body["name"]})


def _work_version(store, work, number, inputs=(), **kwargs):
    body = {"number": number, "inputs": list(inputs)}
    return make(store, "work_version", work.id, body, **kwargs)


def test_first_refresh_builds_then_refresh_reads_only_new_events(tmp_path, store):
    project, shot, task, _category, work = _project(store)
    cache = LocalCache(tmp_path / "c.sqlite", store)
    assert not cache.is_built
    first = cache.refresh()
    assert first.rebuilt and first.new_records == 5
    assert cache.is_built
    assert cache.marks() == {"arda@ws1": 5}

    v1 = _work_version(store, work, 1)
    v2 = _work_version(store, work, 2)
    summary = cache.refresh()
    assert not summary.rebuilt
    assert (summary.events, summary.new_records, summary.pending) == (2, 2, 0)
    assert [v.id for v in cache.work_versions(work.id)] == [v1.id, v2.id]
    assert cache.marks() == {"arda@ws1": 7}

    again = cache.refresh()
    assert (again.events, again.new_records) == (0, 0)


def test_non_record_events_only_advance_marks(tmp_path, store):
    _project(store)
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.refresh()
    store.append_event("pointer.swapped", None, {"name": "latest/x"})
    summary = cache.refresh()
    assert (summary.events, summary.new_records) == (1, 0)
    assert cache.marks()["arda@ws1"] == 6


def test_reupsert_is_idempotent(tmp_path, store):
    project, shot, task, _category, work = _project(store)
    publish = _publish(store, work)
    pub = make(store, "publish_version", publish.id, {"number": 1, "inputs": []})
    _work_version(store, work, 1, inputs=[pub.id, pub.id])
    annotate(store, shot, "label", "Shot 10")
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.refresh()
    ids = [r.id for r in store.iter_records()]
    before = snapshot(cache, ids)

    # Forget the marks: every event is replayed and every record upserted a second time.
    conn = sqlite3.connect(cache.path)
    conn.execute("DELETE FROM marks")
    conn.commit()
    conn.close()
    replay = cache.refresh()
    assert replay.events == len(ids) and replay.new_records == 0
    assert snapshot(cache, ids) == before

    # A full rebuild over a built cache gives the same answers too.
    cache.rebuild()
    assert snapshot(cache, ids) == before
    count = sqlite3.connect(cache.path).execute("SELECT COUNT(*) FROM records").fetchone()[0]
    assert count == len(ids)


def test_not_ready_stays_pending_then_resolves(tmp_path, store):
    project, shot, task, _category, work = _project(store)
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.refresh()
    v1 = _work_version(store, work, 1)
    store.not_ready.add(v1.id)

    summary = cache.refresh()
    assert (summary.new_records, summary.pending) == (0, 1)
    assert cache.pending() == {v1.id: "not_ready"}
    assert cache.get(v1.id) is None
    # Still pending across a restart: the marks moved on, the pending row did not.
    cache.close()
    cache = LocalCache(tmp_path / "c.sqlite", store)
    for _ in range(10):  # not-ready is never given up on
        assert cache.refresh().pending == 1

    store.not_ready.clear()
    summary = cache.refresh()
    assert (summary.new_records, summary.pending) == (1, 0)
    assert cache.latest_work_version(work.id).id == v1.id


def test_not_found_is_retried_then_given_up(tmp_path, store, caplog):
    project, shot, task, _category, work = _project(store)
    cache = LocalCache(tmp_path / "c.sqlite", store, max_missing_attempts=3)
    cache.refresh()
    lagging = _work_version(store, work, 1)
    lost = _work_version(store, work, 2)
    store.hidden.update({lagging.id, lost.id})

    assert cache.refresh().pending == 2
    store.hidden.discard(lagging.id)  # the sync tool caught up
    summary = cache.refresh()
    assert (summary.new_records, summary.pending) == (1, 1)
    with caplog.at_level(logging.WARNING, logger="tik_manager5.cache.local"):
        summary = cache.refresh()
    assert (summary.pending, summary.dropped) == (0, 1)
    assert lost.id in caplog.text
    assert [v.id for v in cache.work_versions(work.id)] == [lagging.id]

    # A rebuild finds it once it is visible.
    store.hidden.clear()
    cache.rebuild()
    assert [v.id for v in cache.work_versions(work.id)] == [lagging.id, lost.id]


def test_rebuild_marks_missing_records_pending(tmp_path, store):
    project, shot, task, _category, work = _project(store)
    v1 = _work_version(store, work, 1)
    store.hidden.add(v1.id)
    cache = LocalCache(tmp_path / "c.sqlite", store)
    summary = cache.rebuild()
    assert summary.pending == 1
    store.hidden.clear()
    assert cache.refresh().new_records == 1
    assert cache.latest_work_version(work.id).id == v1.id


def test_record_written_during_rebuild_scan_is_not_missed(tmp_path, backend):
    class WritesDuringScan(FlakyStore):
        armed = False

        def iter_records(self, kind=None, *, skip_unreadable=False):
            yield from super().iter_records(kind, skip_unreadable=skip_unreadable)
            if self.armed:
                self.armed = False
                self.late = _work_version(self, self.work, 99)

    store = WritesDuringScan("arda@ws1", backend)
    project, shot, task, _category, work = _project(store)
    store.work = work
    store.armed = True
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.rebuild()
    assert cache.get(store.late.id) is None  # written after the scan passed
    assert cache.refresh().new_records == 1
    assert cache.latest_work_version(work.id).id == store.late.id


def test_deleting_the_cache_changes_nothing_but_speed(tmp_path, store, bob):
    project, shot, task, _category, work = _project(store)
    publish = _publish(store, work)
    p1 = make(store, "publish_version", publish.id, {"number": 1, "inputs": []})
    p2 = make(bob, "publish_version", publish.id, {"number": 2, "inputs": []}, by="bob", host="ws2")
    v1 = _work_version(store, work, 1, inputs=[p1.id])
    _work_version(bob, work, 2, inputs=[p1.id, p2.id], by="bob", host="ws2")
    annotate(store, shot, "label", "Shot Ten")
    annotate(bob, shot, "label", "Bob's name", by="bob", host="ws2")
    annotate(bob, v1, "deleted", True, by="bob", host="ws2")
    annotate(store, task, "status", "wip")
    make(store, "task", shot.id, {"name": "lookdev"}, event=False)

    path = tmp_path / "c.sqlite"
    cache = LocalCache(path, store)
    cache.refresh()
    ids = [r.id for r in store.iter_records()]
    before = snapshot(cache, ids)
    cache.close()

    for suffix in ("", "-wal", "-shm"):
        (tmp_path / f"c.sqlite{suffix}").unlink(missing_ok=True)
    fresh = LocalCache(path, store)
    assert fresh.label(shot.id) is None  # empty until rebuilt
    fresh.refresh()
    assert snapshot(fresh, ids) == before


def test_schema_mismatch_triggers_rebuild(tmp_path, store):
    project, shot, task, _category, work = _project(store)
    path = tmp_path / "c.sqlite"
    cache = LocalCache(path, store)
    cache.refresh()
    cache.close()
    conn = sqlite3.connect(path)
    conn.execute("UPDATE schema_version SET version=?", (CACHE_SCHEMA_VERSION + 1,))
    conn.execute("CREATE TABLE junk (x)")
    conn.commit()
    conn.close()

    reopened = LocalCache(path, store)
    tables = {
        r[0]
        for r in sqlite3.connect(path).execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert "junk" not in tables
    assert not reopened.is_built
    assert reopened.refresh().rebuilt
    assert reopened.label(work.id) == "anim_Animation_main"


def test_corrupt_file_triggers_rebuild(tmp_path, store):
    project, *_ = _project(store)
    path = tmp_path / "c.sqlite"
    path.write_bytes(b"this is not a sqlite database at all" * 100)
    cache = LocalCache(path, store)
    assert cache.refresh().rebuilt
    assert cache.label(project.id) == "Demo"


def test_foreign_sqlite_file_triggers_rebuild(tmp_path, store):
    project, *_ = _project(store)
    path = tmp_path / "c.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE something_else (x)")
    conn.commit()
    conn.close()
    cache = LocalCache(path, store)
    assert cache.refresh().rebuilt
    assert cache.get(project.id) == project


def test_annotations_per_actor_latest_with_two_actors(tmp_path, store, bob):
    project, shot, task, _category, work = _project(store)  # shot created_by "arda"
    # arda's clock is far ahead; bob's writes are "older" by wall clock but that never matters.
    a1 = annotate(store, shot, "label", "A1", created_at="2099-01-01T00:00:00.000Z")
    b1 = annotate(bob, shot, "label", "B1", by="bob", host="ws2")
    a2 = annotate(store, shot, "label", "A2", created_at="2000-01-01T00:00:00.000Z")
    b2 = annotate(bob, shot, "label", "B2", by="bob", host="ws2")
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.refresh()

    # One latest per actor, by the actor's event seq (a2 after a1 despite its created_at).
    latest = cache.annotations(shot.id, "label")
    assert {r.id for r in latest} == {a2.id, b2.id}
    # No writer recorded what it had seen: concurrent heads, the greatest id wins
    # (the target's creator gets no preference) and the conflict is reported.
    expected = max([a2, b2], key=lambda r: r.id)
    assert latest[0].id == expected.id
    assert cache.label(shot.id) == expected.body["value"]
    assert cache.resolve(shot.id, "label") == expected.body["value"]
    assert {r.id for r in cache.conflicts(shot.id, "label")} == {a2.id, b2.id}
    assert a1.id and b1.id

    # Same on a target nobody here created.
    t2 = make(store, "task", shot.id, {"name": "fx"}, by="carol", host="ws3")
    x = annotate(store, t2, "label", "from arda")
    y = annotate(bob, t2, "label", "from bob", by="bob", host="ws2")
    cache.refresh()
    expected = max([x, y], key=lambda r: r.id).body["value"]
    assert cache.label(t2.id) == expected


def test_same_principal_on_two_machines_are_two_actors(tmp_path, backend):
    ws1 = MemoryStore("arda@ws1", backend)
    ws2 = MemoryStore("arda@ws2", backend)
    project = make(ws1, "project", None, {"name": "Demo"})
    first = annotate(ws1, project, "status", "wip")
    second = annotate(ws2, project, "status", "done", host="ws2")
    cache = LocalCache(tmp_path / "c.sqlite", ws1)
    cache.refresh()
    assert {r.id for r in cache.annotations(project.id, "status")} == {first.id, second.id}
    assert (
        cache.resolve(project.id, "status")
        == max([first, second], key=lambda r: r.id).body["value"]
    )


def test_rebuild_scan_falls_back_to_created_by_at_host_for_eventless_records(tmp_path, store):
    project = make(store, "project", None, {"name": "Demo"})
    # Imported records with no events: one actor (arda@ws1), ordered by created_at.
    annotate(store, project, "label", "Later", created_at="2026-02-01T00:00:00.000Z", event=False)
    annotate(store, project, "label", "Earlier", created_at="2026-01-01T00:00:00.000Z", event=False)
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.refresh()
    assert len(cache.annotations(project.id, "label")) == 1
    assert cache.label(project.id) == "Later"


def test_annotation_before_its_target_is_applied_when_target_arrives(tmp_path, store, bob):
    project, shot, task, _category, work = _project(store)
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.refresh()
    late = make(bob, "subproject", project.id, {"name": "sh020"}, by="bob", host="ws2")
    annotate(store, late, "label", "renamed")
    store.hidden.add(late.id)  # bob's record has not synced yet, arda's annotation has
    cache.refresh()
    assert cache.get(late.id) is None
    store.hidden.clear()
    cache.refresh()
    assert cache.label(late.id) == "renamed"


def test_deleted_tombstone_and_revive(tmp_path, store, bob):
    project, shot, task, _category, work = _project(store)
    v1 = _work_version(store, work, 1)
    v2 = _work_version(store, work, 2)
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.refresh()
    annotate(store, v2, "deleted", True)
    cache.refresh()
    assert cache.is_deleted(v2.id)
    assert [v.id for v in cache.work_versions(work.id)] == [v1.id]
    assert cache.latest_work_version(work.id).id == v1.id
    assert cache.latest_work_version(work.id, include_deleted=True).id == v2.id
    assert [v.id for v in cache.children(work.id, include_deleted=True)] == [v1.id, v2.id]
    annotate(store, v2, "deleted", False)
    cache.refresh()
    assert not cache.is_deleted(v2.id)
    assert cache.latest_work_version(work.id).id == v2.id


def test_latest_work_version_by_number_even_with_events_out_of_order(tmp_path, store, bob):
    project, shot, task, _category, work = _project(store)
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.refresh()
    # bob claimed v3 and wrote it first; arda's v2 lands later, and bob's actor sorts after
    # arda's, so the cache reads v2 after v3 on one refresh and before it on the next.
    v3 = _work_version(bob, work, 3, by="bob", host="ws2")
    cache.refresh()
    v2 = _work_version(store, work, 2)
    v1 = _work_version(bob, work, 1, by="bob", host="ws2")
    cache.refresh()
    assert cache.latest_work_version(work.id).id == v3.id
    assert [v.id for v in cache.work_versions(work.id)] == [v1.id, v2.id, v3.id]
    # The pointer is a hint and never consulted.
    store.swap_pointer(f"latest/{work.id}", v2.id, None)
    assert cache.latest_work_version(work.id).id == v3.id


def test_graph_queries(tmp_path, store):
    project, shot, task, category, work = _project(store)
    publish = _publish(store, work)
    p1 = make(store, "publish_version", publish.id, {"number": 1, "inputs": []})
    p2 = make(store, "publish_version", publish.id, {"number": 2, "inputs": [p1.id]})
    v1 = _work_version(store, work, 1, inputs=[p2.id, p1.id])
    note = annotate(store, work, "note", "hello")
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.refresh()

    assert [p.id for p in cache.publish_versions(publish.id)] == [p1.id, p2.id]
    assert [r.id for r in cache.consumers_of(p1.id)] == sorted([p2.id, v1.id])
    assert [r.id for r in cache.children(task.id)] == [category.id]
    assert [r.id for r in cache.children(category.id, kind="work")] == [work.id]
    assert [r.id for r in cache.children(work.id)] == sorted([v1.id, publish.id])
    assert [r.id for r in cache.children(work.id, kind="publish")] == [publish.id]
    assert [r.id for r in cache.children(work.id, kind="annotation")] == [note.id]
    assert note.id not in [r.id for r in cache.children(work.id)]
    assert cache.get(v1.id) == v1
    assert cache.get("0190aaaa-0000-7000-8000-000000000000") is None
    assert cache.label(v1.id) is None


def test_pick_annotation_rule():
    def ann(id, actor, by, seq=None, at="2026-01-01"):
        return AnnotationRef(id, by, at, actor, seq, id)

    rows = [
        ann("a", "x", "arda", seq=5),
        ann("b", "x", "arda", seq=2, at="2099"),
        ann("z", "y", "bob", seq=1),
    ]
    # No supersedes: two concurrent heads, the greatest id first. The creator gets no say.
    assert [a.id for a in pick_annotation(rows)] == ["z", "a"]
    # "a" saw "z": it supersedes it, so it wins although its id is smaller.
    rows[0] = AnnotationRef("a", "arda", "2026-01-01", "x", 5, "a", ("z",))
    assert [a.id for a in pick_annotation(rows)] == ["a", "z"]
    assert pick_annotation([]) == []


def test_concurrent_readers_during_refresh(tmp_path, store):
    project, shot, task, _category, work = _project(store)
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.refresh()
    errors: list[BaseException] = []
    stop = threading.Event()

    def reader():
        try:
            while not stop.is_set():
                work_versions = cache.work_versions(work.id)
                numbers = [v.body["number"] for v in work_versions]
                assert numbers == sorted(numbers)
                cache.label(shot.id)
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=reader) for _ in range(4)]
    for t in threads:
        t.start()
    for n in range(1, 51):
        _work_version(store, work, n)
        if n % 5 == 0:
            cache.refresh()
    stop.set()
    for t in threads:
        t.join()
    cache.close()
    assert not errors
    assert len(cache.work_versions(work.id)) == 50


def test_scene_path_and_publish_versions_of_work_version_are_indexed(tmp_path, store, bob):
    _project_, _shot, task, _category, work = _project(store)
    v1 = make(
        store, "work_version", work.id, {"number": 1, "scene_path": "sh010/anim/main_v001.ma"}
    )
    v2 = make(
        store, "work_version", work.id, {"number": 2, "scene_path": "sh010/anim/main_v002.ma"}
    )
    publish = _publish(store, work)
    p1 = make(store, "publish_version", publish.id, {"number": 1, "work_version_id": v2.id})
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.refresh()

    assert cache.work_version_by_scene_path("sh010/anim/main_v001.ma") == v1
    assert cache.work_version_by_scene_path("SH010\\anim\\MAIN_v002.ma") == v2
    assert cache.work_version_by_scene_path("sh010/anim/nothing.ma") is None
    assert [r.id for r in cache.publish_versions_of_work_version(v2.id)] == [p1.id]
    assert cache.publish_versions_of_work_version(v1.id) == []

    # Another machine deletes v1 and publishes v2 again: seen after a refresh.
    annotate(bob, v1, "deleted", True, by="bob", host="ws2")
    p2 = make(bob, "publish_version", publish.id, {"number": 2, "work_version_id": v2.id}, by="bob")
    cache.refresh()
    assert cache.work_version_by_scene_path("sh010/anim/main_v001.ma") is None
    assert [r.id for r in cache.publish_versions_of_work_version(v2.id)] == sorted([p1.id, p2.id])
    plan = (
        cache._conn()
        .execute(
            "EXPLAIN QUERY PLAN SELECT id FROM records WHERE scene_key=? AND kind='work_version'",
            ("x",),
        )
        .fetchall()
    )
    assert any("records_scene_key" in str(row) for row in plan)


def test_schema_version_one_cache_is_rebuilt(tmp_path, store):
    """Version 1 had no scene_key column: such a file is deleted and rebuilt, not migrated."""
    _project_, _shot, _task, _category, work = _project(store)
    v1 = make(store, "work_version", work.id, {"number": 1, "scene_path": "a/main_v001.ma"})
    path = tmp_path / "c.sqlite"
    LocalCache(path, store).close()
    conn = sqlite3.connect(path)
    conn.execute("UPDATE schema_version SET version=1")
    conn.commit()
    conn.close()
    cache = LocalCache(path, store)
    cache.refresh()
    assert CACHE_SCHEMA_VERSION == 6
    assert cache.work_version_by_scene_path("a/main_v001.ma") == v1


def test_annotation_targets_use_the_field_index(tmp_path, store, bob):
    """A field lookup searches an index led by field instead of scanning every annotation."""
    _project_, shot, task, _category, _work = _project(store)
    other = make(store, "subproject", shot.parent_id, {"name": "sh020", "subproject_type": "shot"})
    annotate(store, task, "status", "wip")
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.refresh()
    assert cache.annotation_targets("parent") == set()
    assert cache.annotation_targets("status") == {task.id}

    # Another machine moves the task: seen after a refresh.
    annotate(bob, task, "parent", other.id, by="bob", host="ws2")
    cache.refresh()
    assert cache.annotation_targets("parent") == {task.id}
    plan = (
        cache._conn()
        .execute(
            "EXPLAIN QUERY PLAN SELECT DISTINCT target_id FROM annotations WHERE field=?",
            ("parent",),
        )
        .fetchall()
    )
    assert any("annotations_field" in str(row) for row in plan)
    assert not any("SCAN annotations" in str(row) for row in plan)


def test_cache_never_computes_record_revisions(tmp_path, store, monkeypatch):
    """The cache stores no revision hash, so indexing never re-serializes a record."""
    _project_, _shot, _task, _category, work = _project(store)
    v1 = _work_version(store, work, 1)
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.refresh()
    before = cache.records()
    v2 = _work_version(store, work, 2)

    def _no_revision(self):
        raise AssertionError("the cache computed a record revision")

    monkeypatch.setattr(Record, "revision", property(_no_revision))
    cache.refresh()
    assert cache.records() == sorted([*before, v2], key=lambda r: r.id)
    assert cache.rebuild().rebuilt
    assert cache.records() == sorted([*before, v2], key=lambda r: r.id)
    assert cache.children(work.id) == sorted([v1, v2], key=lambda r: r.id)
    columns = [r[1] for r in cache._conn().execute("PRAGMA table_info(records)")]
    assert "revision" not in columns


def test_refreshes_asked_at_once_share_one_read(tmp_path, store):
    work = _project(store)[-1]
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.refresh()
    reads = []
    started, release = threading.Event(), threading.Event()
    real = store.read_events

    def slow_read(after=None):
        reads.append(dict(after or {}))
        if len(reads) == 1:
            started.set()
            release.wait(5)
        return real(after)

    store.read_events = slow_read
    first = threading.Thread(target=cache.refresh)
    first.start()
    started.wait(5)
    # Asked while the first runs: they wait, then share one refresh begun after them.
    waiting = [threading.Thread(target=cache.refresh) for _ in range(4)]
    for thread in waiting:
        thread.start()
    time.sleep(0.2)  # they are waiting for the first one now
    v1 = _work_version(store, work, 1)
    release.set()
    for thread in [first, *waiting]:
        thread.join(5)
    assert len(reads) == 2
    assert [v.id for v in cache.work_versions(work.id)] == [v1.id]
    # One asked after that reads again.
    cache.refresh()
    assert len(reads) == 3


def _future_record(store, parent, change):
    """Store a record the way a newer TM5 would write it, with its event."""
    data = {**Record.new("task", parent.id, "arda").to_dict(), **change}
    store._backend.records[data["id"]] = data
    store.append_event("record.created", data["id"], {"kind": data["kind"]})
    return data["id"]


@pytest.mark.parametrize("change", [{"kind": "future_kind"}, {"schema_version": 2}])
@pytest.mark.parametrize("after", [1, 2])  # one later record is fetched alone, two side by side
def test_record_from_a_newer_tm5_is_dropped_not_fatal(tmp_path, store, change, after):
    project, shot, *_ = _project(store)
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.refresh()
    future = _future_record(store, shot, change)
    later = [make(store, "task", shot.id, {"name": f"t{i}"}) for i in range(after)]
    summary = cache.refresh()
    assert summary.dropped == 1
    assert cache.get(future) is None
    assert all(cache.get(r.id) is not None for r in later)
    assert cache.refresh().events == 0  # marks moved past it

    rebuilt = cache.rebuild()
    assert rebuilt.dropped == 1
    assert cache.get(future) is None
    assert all(cache.get(r.id) is not None for r in later)


def test_first_build_skips_a_record_from_a_newer_tm5(tmp_path, store):
    project, shot, *_ = _project(store)
    future = _future_record(store, shot, {"schema_version": 2})
    task = make(store, "task", shot.id, {"name": "light"})
    summary = LocalCache(tmp_path / "c.sqlite", store).refresh()
    assert summary.rebuilt and summary.dropped == 1
    cache = LocalCache(tmp_path / "c.sqlite", store)
    assert cache.get(task.id) is not None and cache.get(future) is None


def test_connections_of_finished_threads_are_closed(tmp_path, store):
    _project(store)
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.refresh()
    for _ in range(20):  # the sidecar serves each request on a new thread
        thread = threading.Thread(target=cache.records)
        thread.start()
        thread.join()
    last = threading.Thread(target=lambda: cache.is_built)
    last.start()
    last.join()
    assert len(cache._conns) <= 2  # this thread's, and the last one's until the next connects
    assert len(cache.records()) == 5
    cache.close()


class _GatedStore(MemoryStore):
    """Reads the share slowly in the thread named ``slow``: an SMB stall, or a long scan."""

    def __init__(self, actor, backend):
        super().__init__(actor, backend)
        self.reading = threading.Event()
        self.release = threading.Event()

    def _stall(self):
        if threading.current_thread().name == "slow":
            self.reading.set()
            assert self.release.wait(10)

    def iter_records(self, *args, **kwargs):
        self._stall()
        yield from super().iter_records(*args, **kwargs)

    def get_record(self, record_id):
        self._stall()
        return super().get_record(record_id)


def _in_thread(name, fn):
    got = []
    thread = threading.Thread(target=lambda: got.append(fn()), name=name, daemon=True)
    thread.start()
    return thread, got


def test_two_processes_building_one_file_do_not_wait_on_each_others_scan(tmp_path, backend):
    # The hub and a DCC on one workstation open the same cache file; each has its own
    # write lock, like two LocalCache objects here. Neither may hold the SQLite write lock
    # while it reads the share, and the second to finish must not clear the first's build.
    store = _GatedStore("arda@ws1", backend)
    _project(store)
    hub = LocalCache(tmp_path / "c.sqlite", store)
    dcc = LocalCache(tmp_path / "c.sqlite", store)
    slow, slow_got = _in_thread("slow", hub.refresh)
    assert store.reading.wait(5)
    fast, fast_got = _in_thread("fast", dcc.refresh)
    fast.join(5)
    assert fast_got and fast_got[0].rebuilt  # did not wait for the stalled scan
    store.release.set()
    slow.join(5)
    assert slow_got and not slow_got[0].rebuilt  # found it built, caught up instead
    assert len(hub.records()) == len(dcc.records()) == 5
    hub.close()
    dcc.close()


def test_a_stalled_catch_up_does_not_block_another_process(tmp_path, backend):
    store = _GatedStore("arda@ws1", backend)
    _project(store)
    hub = LocalCache(tmp_path / "c.sqlite", store)
    dcc = LocalCache(tmp_path / "c.sqlite", store)
    hub.refresh()
    task = make(store, "task", None, {"name": "light"})
    slow, slow_got = _in_thread("slow", hub.refresh)
    assert store.reading.wait(5)
    fast, fast_got = _in_thread("fast", dcc.refresh)
    fast.join(5)
    assert fast_got and fast_got[0].new_records == 1
    store.release.set()
    slow.join(5)
    assert slow_got and slow_got[0].new_records == 0  # indexed by the other meanwhile
    assert hub.get(task.id) is not None and hub.pending() == {}
    hub.close()
    dcc.close()
