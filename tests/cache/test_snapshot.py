from __future__ import annotations

import gzip

import pytest

from tests.cache.helpers import annotate, make
from tik_manager5.cache import LocalCache
from tik_manager5.cache import local as local_module
from tik_manager5.cache.snapshot import SNAPSHOT_NAME, read_snapshot, read_snapshot_marks
from tik_manager5.store.fs import FileStore


@pytest.fixture
def store(tmp_path):
    return FileStore(tmp_path / "project" / ".tik", "arda@ws1")


def _project(store):
    project = make(store, "project", None, {"name": "Demo", "settings": {}})
    shot = make(store, "subproject", project.id, {"name": "sh010", "subproject_type": "shot"})
    task = make(store, "task", shot.id, {"name": "anim"})
    category = make(store, "category", task.id, {"name": "Animation"})
    work = make(store, "work", category.id, {"name": "anim_Animation_main", "dcc": "maya"})
    return project, shot, task, category, work


def _cache(tmp_path, store, name, **kwargs):
    cache = LocalCache(tmp_path / "caches" / f"{name}.sqlite", store, snapshots=True, **kwargs)
    return cache


def _view(cache):
    return sorted(
        (r.id, r.kind, cache.label(r.id), cache.is_deleted(r.id)) for r in cache.records()
    )


def test_a_cold_cache_loads_the_snapshot_and_catches_up(tmp_path, store, monkeypatch):
    _, shot, _, _, work = _project(store)
    annotate(store, shot, "label", "sh010_final")
    first = _cache(tmp_path, store, "first")
    assert first.refresh().rebuilt
    first.wait_for_snapshot()
    path = store.root / SNAPSHOT_NAME
    assert read_snapshot_marks(path) == first.marks()

    # Written after the snapshot: found through the event logs.
    v1 = make(store, "work_version", work.id, {"number": 1, "inputs": []})
    annotate(store, shot, "deleted", True)

    scans = []
    real = FileStore.iter_records
    monkeypatch.setattr(
        FileStore, "iter_records", lambda self, kind=None: scans.append(1) or real(self, kind)
    )
    second = _cache(tmp_path, store, "second")
    summary = second.refresh()
    assert summary.from_snapshot and summary.rebuilt
    assert scans == []  # no record folder was listed
    assert [v.id for v in second.work_versions(work.id)] == [v1.id]
    first.refresh()
    assert _view(second) == _view(first)
    assert second.label(shot.id) == "sh010_final" and second.is_deleted(shot.id)
    assert second.marks() == first.marks()


def test_a_damaged_or_partial_snapshot_is_ignored(tmp_path, store):
    _project(store)
    first = _cache(tmp_path, store, "first")
    first.refresh()
    first.wait_for_snapshot()
    path = store.root / SNAPSHOT_NAME
    whole = gzip.decompress(path.read_bytes())
    path.write_bytes(gzip.compress(whole[: len(whole) // 2]))  # still syncing
    assert read_snapshot(path) is None
    second = _cache(tmp_path, store, "second")
    summary = second.refresh()
    assert summary.rebuilt and not summary.from_snapshot
    second.wait_for_snapshot()  # it scanned, so it writes a whole one
    assert read_snapshot(path) is not None
    path.write_bytes(b"not gzip")
    summary = _cache(tmp_path, store, "third").refresh()
    assert summary.rebuilt and not summary.from_snapshot


def test_no_snapshot_from_a_cache_missing_records(tmp_path, store):
    _project(store)
    store.append_event("record.created", "01900000-0000-7000-8000-00000000abcd", {})
    cache = _cache(tmp_path, store, "first")
    cache.refresh()
    cache.wait_for_snapshot()
    assert cache.pending()
    assert not (store.root / SNAPSHOT_NAME).exists()


def test_a_new_snapshot_only_after_enough_events(tmp_path, store, monkeypatch):
    monkeypatch.setattr(local_module, "SNAPSHOT_AFTER", 3)
    work = _project(store)[-1]
    cache = _cache(tmp_path, store, "first")
    cache.refresh()
    cache.wait_for_snapshot()
    path = store.root / SNAPSHOT_NAME
    assert sum(read_snapshot_marks(path).values()) == 5
    make(store, "work_version", work.id, {"number": 1, "inputs": []})
    make(store, "work_version", work.id, {"number": 2, "inputs": []})
    cache.refresh()
    cache.wait_for_snapshot()
    assert sum(read_snapshot_marks(path).values()) == 5
    make(store, "work_version", work.id, {"number": 3, "inputs": []})
    cache.refresh()
    cache.wait_for_snapshot()
    assert sum(read_snapshot_marks(path).values()) == 8


def test_snapshots_are_off_unless_asked(tmp_path, store):
    _project(store)
    LocalCache(tmp_path / "c.sqlite", store).refresh()
    assert not (store.root / SNAPSHOT_NAME).exists()
