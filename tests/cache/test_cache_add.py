"""``LocalCache.add``/``records`` and the ``CacheIndex`` adapter details."""

from tik_manager5.cache import LocalCache
from tik_manager5.engine import CacheIndex, ProjectIndex
from tik_manager5.store.memory import MemoryStore

from .helpers import annotate, make


def test_add_is_visible_before_refresh_and_refresh_keeps_it(tmp_path):
    store = MemoryStore("arda@ws1")
    cache = LocalCache(tmp_path / "c.sqlite", store)
    cache.refresh()
    project = make(store, "project", None, {"name": "P"})
    cache.add(project)  # no event known: fallback actor
    assert cache.get(project.id) == project
    ann = annotate(store, project, "label", "Renamed", event=False)
    event = store.append_event("record.created", ann.id, {"kind": "annotation"})
    cache.add(ann, (event.actor, event.seq))
    assert cache.label(project.id) == "Renamed"
    cache.refresh()  # sees both events again; idempotent
    assert cache.label(project.id) == "Renamed"
    assert [r.id for r in cache.records("project")] == [project.id]
    assert {r.id for r in cache.records()} == {project.id, ann.id}


def test_add_before_build_is_ignored(tmp_path):
    store = MemoryStore("arda@ws1")
    cache = LocalCache(tmp_path / "c.sqlite", store)
    project = make(store, "project", None, {"name": "P"})
    cache.add(project)
    assert not cache.is_built
    cache.refresh()
    assert cache.get(project.id) == project


def test_cache_index_matches_project_index_edges(tmp_path):
    store = MemoryStore("arda@ws1")
    project = make(store, "project", None, {"name": "P"})
    subproject = make(store, "subproject", project.id, {"name": "F", "subproject_type": "asset"})
    annotate(store, subproject, "note", "one")
    annotate(store, subproject, "note", "two")
    grant = make(store, "grant", project.id, {"principal_id": "x", "scope_id": project.id})
    annotate(store, grant, "deleted", True)
    make(store, "project", None, {"name": "Q"})

    memory = ProjectIndex(store)
    cache = CacheIndex(LocalCache(tmp_path / "c.sqlite", store))
    # Written after both indexes were built, with no event: only get() finds it.
    hidden = make(store, "subproject", project.id, {"name": "H"}, event=False)
    for index in (memory, cache):
        assert sorted(r.body["name"] for r in index.children(None)) == ["P", "Q"]
        assert index.children(subproject.id) == []
        assert index.children(subproject.id, "annotation") == []
        assert sorted(r.body["value"] for r in index.notes(subproject.id)) == ["one", "two"]
        assert index.grants_for("x") == []
        assert index.lineage(subproject.id) == [subproject.id, project.id]
        assert index.get(hidden.id) == hidden
        assert index.label(hidden.id) == "H"
        assert index.find("not-an-id") is None
        # count() is len(records()), deleted ones and the lazily found one included.
        assert index.count() == len(index.records())
