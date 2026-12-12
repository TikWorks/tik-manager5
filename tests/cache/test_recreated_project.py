"""A project deleted from disk and made again at the same path is a new project.

The local cache is named by the project's path, so the new project finds the old one's
cache file. It must not show the old tree, hide the new project's records, or write the old
index into the new project's snapshot.
"""

from __future__ import annotations

import shutil

import pytest

from tests.cache.helpers import make
from tik_manager5.cache import LocalCache
from tik_manager5.cache.snapshot import SNAPSHOT_NAME, read_snapshot
from tik_manager5.store.fs import FileStore


@pytest.fixture
def tik(tmp_path):
    return tmp_path / "DEV" / ".tik"


def _old_project(store, events: int = 30):
    project = make(store, "project", None, {"name": "DEV", "settings": {}})
    parent = project.id
    for index in range(events):
        parent = make(
            store, "subproject", parent, {"name": f"sp{index}", "subproject_type": "asset"}
        ).id
    return project


def _names(cache):
    return sorted(cache.label(r.id) for r in cache.records())


@pytest.mark.parametrize("snapshots", [False, True])
def test_a_recreated_project_does_not_show_the_old_one(tmp_path, tik, snapshots):
    cache_path = tmp_path / "caches" / "DEV.sqlite"
    old = FileStore(tik, "arda@ws1")
    _old_project(old)
    cache = LocalCache(cache_path, old, snapshots=snapshots)
    cache.refresh()
    cache.wait_for_snapshot()
    cache.close()

    shutil.rmtree(tik.parent)
    new = FileStore(tik, "arda@ws1")
    project = make(new, "project", None, {"name": "DEV", "settings": {}})
    shot = make(new, "subproject", project.id, {"name": "sh010", "subproject_type": "shot"})

    cache = LocalCache(cache_path, new, snapshots=snapshots)
    summary = cache.refresh()
    assert summary.rebuilt
    assert _names(cache) == ["DEV", "sh010"]
    assert {r.id for r in cache.records()} == {project.id, shot.id}
    assert cache.marks() == {"arda@ws1": 2}
    cache.wait_for_snapshot()
    snap = read_snapshot(tik / SNAPSHOT_NAME)
    if snap is not None:
        assert {data["id"] for data, _, _ in snap.entries} <= {project.id, shot.id}
    cache.close()


def test_a_snapshot_of_another_project_is_not_loaded(tmp_path, tik):
    """A snapshot written by a cache that had the old project (before this fix) is ignored
    and replaced."""
    old = FileStore(tik, "arda@ws1")
    _old_project(old)
    writer = LocalCache(tmp_path / "caches" / "old.sqlite", old, snapshots=True)
    writer.refresh()
    writer.wait_for_snapshot()
    writer.close()
    stale = (tik / SNAPSHOT_NAME).read_bytes()

    shutil.rmtree(tik.parent)
    new = FileStore(tik, "arda@ws1")
    project = make(new, "project", None, {"name": "DEV", "settings": {}})
    (tik / SNAPSHOT_NAME).write_bytes(stale)

    cache = LocalCache(tmp_path / "caches" / "other-machine.sqlite", new, snapshots=True)
    summary = cache.refresh()
    assert not summary.from_snapshot
    assert [r.id for r in cache.records()] == [project.id]
    cache.wait_for_snapshot()
    snap = read_snapshot(tik / SNAPSHOT_NAME)
    assert snap is not None
    assert [data["id"] for data, _, _ in snap.entries] == [project.id]
    cache.close()


def test_the_same_project_reopens_without_a_rebuild(tmp_path, tik):
    store = FileStore(tik, "arda@ws1")
    _old_project(store, events=3)
    path = tmp_path / "caches" / "DEV.sqlite"
    cache = LocalCache(path, store)
    assert cache.refresh().rebuilt
    cache.close()
    cache = LocalCache(path, FileStore(tik, "arda@ws1"))
    assert not cache.refresh().rebuilt
    assert len(cache.records()) == 4
    cache.close()
