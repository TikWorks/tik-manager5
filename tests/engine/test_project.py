import pytest

from tik_manager5.cache import LocalCache
from tik_manager5.core import canonical
from tik_manager5.core.records import Record
from tik_manager5.engine import CacheIndex, Engine, IndexPort, Principal, ProjectIndex, actor_for
from tik_manager5.engine.errors import InvalidName, NameCollision, WrongKind
from tik_manager5.engine.grants import Grants
from tik_manager5.store.memory import MemoryBackend, MemoryStore

from .conftest import ADAM, ARDA


def test_hierarchy_and_children(engine, shot):
    assert [r.id for r in engine.children(shot["project"].id)] == [shot["seq"].id]
    assert [r.id for r in engine.children(shot["task"].id)] == [shot["category"].id]
    assert [r.id for r in engine.children(shot["category"].id, "work")] == [shot["work"].id]
    assert engine.label(shot["shot"].id) == "SH010"
    assert shot["seq"].kind == "subproject"
    assert shot["seq"].body == {"name": "SEQ01", "subproject_type": "sequence"}
    assert shot["task"].body == {"name": "anim"}
    assert shot["category"].kind == "category"
    assert shot["category"].body == {"name": "Animation"}
    assert shot["work"].body == {"name": "anim_Animation_main", "dcc": "maya"}


def test_create_category_and_task_categories(engine, shot):
    task = engine.create_task(shot["shot"].id, "model", ["Model", "Rig", "LookDev"])
    names = [c.body["name"] for c in engine.children(task.id, "category")]
    assert names == ["Model", "Rig", "LookDev"]
    layout = engine.create_category(shot["task"].id, "Layout")
    assert layout.kind == "category" and layout.parent_id == shot["task"].id
    with pytest.raises(NameCollision):
        engine.create_category(shot["task"].id, "animation")
    with pytest.raises(NameCollision):  # duplicates in one call are refused before writing
        engine.create_task(shot["shot"].id, "fx", ["Sim", "SIM"])
    assert "fx" not in [r.body["name"] for r in engine.children(shot["shot"].id)]
    with pytest.raises(WrongKind):
        engine.create_category(shot["shot"].id, "Layout")
    # A work with no name of its own is named <task>_<category>.
    bare = engine.create_work(layout.id, "", "maya")
    assert bare.body["name"] == "anim_Layout"


def test_every_record_emits_created_event(engine, shot):
    events = engine.store.read_events()
    created = {e.record_id: e for e in events if e.type == "record.created"}
    for record in shot.values():
        event = created[record.id]
        assert event.payload == {"kind": record.kind, "parent_id": record.parent_id}


def test_parent_kind_enforced(engine, shot):
    with pytest.raises(WrongKind):
        engine.create_work(shot["shot"].id, "w", "maya")
    with pytest.raises(WrongKind):  # a work's parent is a category, not a task
        engine.create_work(shot["task"].id, "w", "maya")
    with pytest.raises(WrongKind):
        engine.create_subproject(shot["task"].id, "f", "asset")


def test_sibling_name_collision_is_case_insensitive(engine, shot):
    with pytest.raises(NameCollision):
        engine.create_subproject(shot["seq"].id, "sh010", "shot")
    with pytest.raises(NameCollision):  # tasks and subprojects share a directory
        engine.create_task(shot["seq"].id, "Sh010")
    with pytest.raises(NameCollision):
        engine.create_work(shot["category"].id, "MAIN", "maya")
    # Same work name in another DCC lives in another folder.
    engine.create_work(shot["category"].id, "main", "houdini")


def test_deleted_sibling_still_collides(engine, shot):
    engine.annotate(shot["shot"].id, "deleted", True)
    with pytest.raises(NameCollision):
        engine.create_subproject(shot["seq"].id, "SH010", "shot")


def test_invalid_names_refused(engine, shot):
    with pytest.raises(InvalidName):
        engine.create_subproject(shot["project"].id, "..", "asset")
    with pytest.raises(InvalidName):
        engine.create_work(shot["category"].id, "w", "..")
    with pytest.raises(InvalidName):
        engine.create_category(shot["task"].id, "..")


def test_label_status_deleted(engine, shot):
    sh = shot["shot"].id
    engine.annotate(sh, "label", "Shot 10")
    engine.annotate(sh, "status", "wip")
    engine.annotate(sh, "status", "approved")
    assert engine.label(sh) == "Shot 10"
    assert engine.status(sh) == "approved"
    engine.annotate(sh, "deleted", True)
    assert engine.is_deleted(sh)
    assert engine.children(shot["seq"].id) == []
    assert len(engine.children(shot["seq"].id, include_deleted=True)) == 1
    engine.annotate(sh, "deleted", False)
    assert not engine.is_deleted(sh)


def test_annotation_values_validated(engine, shot):
    with pytest.raises(ValueError):
        engine.annotate(shot["shot"].id, "deleted", "yes")
    with pytest.raises(ValueError):
        engine.annotate(shot["shot"].id, "colour", "red")
    tag = engine.annotate(shot["shot"].id, "tag", ["b", "a", "a"])
    assert tag.body["value"] == ["a", "b"]
    assert engine.index.tags(shot["shot"].id) == ["a", "b"]


def test_latest_change_wins_over_the_creator(make_engine, shot):
    arda = make_engine()
    adam = make_engine(ADAM)
    sh = shot["shot"].id  # created by arda
    first = arda.annotate(sh, "status", "wip")
    second = adam.annotate(sh, "status", "approved")  # adam saw arda's value
    assert second.body["supersedes"] == [first.id]
    for eng in (arda, adam):
        eng.refresh()
        assert eng.status(sh) == "approved"
        assert eng.index.conflicts(sh, "status") == []
        latest = eng.index.latest_per_actor(sh, "status")
        assert sorted(r.body["value"] for r in latest) == ["approved", "wip"]


def test_a_writer_who_saw_the_value_wins(make_engine, shot):
    adam = make_engine(ADAM)
    other = make_engine(Principal("bora"))
    sh = shot["shot"].id
    adam.annotate(sh, "status", "a")
    last = other.annotate(sh, "status", "b")
    adam.refresh()
    assert adam.index.current(sh, "status").id == last.id


def test_actor_order_uses_event_seq_not_clock(engine, shot, tmp_path_factory):
    sh = shot["shot"].id
    # Two annotations from one actor whose created_at runs backwards (clock jump).
    first = Record.new("annotation", sh, "arda", {"field": "status", "value": "old"})
    second = Record.new("annotation", sh, "arda", {"field": "status", "value": "new"})
    second = Record.from_dict({**second.to_dict(), "created_at": "2000-01-01T00:00:00.000Z"})
    engine.ctx.write(first)
    engine.ctx.write(second)
    assert engine.status(sh) == "new"
    # A fresh index built only from the store agrees.
    assert ProjectIndex(engine.store).status(sh) == "new"
    cache = LocalCache(tmp_path_factory.mktemp("fresh") / "c.sqlite", engine.store)
    assert CacheIndex(cache).status(sh) == "new"


def test_index_catches_up_from_other_writers(make_engine, shot):
    arda = make_engine()
    adam = make_engine(ADAM)
    task = adam.create_task(shot["shot"].id, "fx", ["FX"])
    assert task.id not in {r.id for r in arda.index.children(shot["shot"].id)}
    arda.refresh()
    assert task.id in {r.id for r in arda.index.children(shot["shot"].id)}


def test_grant_requires_scope_in_project(engine, shot, tmp_path):
    with pytest.raises(ValueError, match="unknown capabilities"):
        Grants(engine=engine).set_role("x", None, scope_id=shot["shot"].id, capabilities=["fly"])
    # A scope from another project's store is not inside this one.
    other = Engine(MemoryStore(actor_for(ARDA, "ws"), MemoryBackend()), tmp_path / "other", ARDA)
    other.create_project("Other")
    with pytest.raises(ValueError, match="is not inside this project"):
        Grants(engine=engine).set_role(
            "x",
            None,
            scope_id=other.ctx.project_id(),
            capabilities=["read_meta"],
            project_engine=other,
        )


def test_engine_uses_requested_index(engine, index_kind):
    expected = CacheIndex if index_kind == "cache" else ProjectIndex
    assert isinstance(engine.index, expected)
    assert isinstance(engine.index, IndexPort)


def test_records_are_stamped_with_actor_host(engine, shot):
    """The store actor is ``<principal>@<host>`` and records carry that host."""
    assert engine.store.actor == actor_for(engine.principal, "ws") == "arda@ws"
    created = {e.record_id: e.actor for e in engine.store.read_events()}
    for record in shot.values():
        assert record.host == "ws"
        assert created[record.id] == f"{record.created_by}@{record.host}"


@pytest.mark.parametrize("change", [{"kind": "future_kind"}, {"schema_version": 2}])
def test_engine_without_a_cache_opens_a_project_holding_a_newer_tm5_s_record(tmp_path, change):
    root = tmp_path / "show"
    root.mkdir()
    first = Engine.open(root, ARDA, host="ws1")
    project = first.create_project("show")
    future = {**Record.new("task", project.id, "arda").to_dict(), **change}
    path = first.store.record_path(future["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(canonical.dumps(future))
    first.store.append_event("record.created", future["id"], {"kind": future["kind"]})
    task = first.create_task(project.id, "model", [])

    again = Engine.open(root, ARDA, host="ws2")  # an in-memory index, as the CLI uses
    assert again.store.get_record(task.id).id == task.id
    assert [r.id for r in again.children(project.id)] == [task.id]
    again.index.refresh()  # not asked for again, and still not fatal


def test_project_index_rebuild_fetches_only_what_the_scan_missed(engine, shot, monkeypatch):
    """The scan reads every record; only an id in the logs it missed is read one by one."""
    store = engine.store
    fetched = []
    get_record = store.get_record
    monkeypatch.setattr(store, "get_record", lambda rid: fetched.append(rid) or get_record(rid))
    index = ProjectIndex(store)
    assert fetched == []
    assert {r.id for r in index.records()} == {r.id for r in store.iter_records()}
    events = list(store.read_events())
    assert index.cursor() == {"arda@ws": max(e.seq for e in events)}
    created = next(e for e in events if e.record_id == shot["work"].id)
    assert index.event_of(shot["work"].id) == (created.actor, created.seq)
    # A record whose file the scan does not see yet (not synced) is fetched once.
    iter_records = store.iter_records
    monkeypatch.setattr(
        store,
        "iter_records",
        lambda **kw: (r for r in iter_records(**kw) if r.id != shot["work"].id),
    )
    index = ProjectIndex(store)
    assert fetched == [shot["work"].id]
    assert index.find(shot["work"].id) is not None


def test_project_index_records_by_kind(engine, shot):
    """``records(kind)`` matches a scan of every record, in the same order, after adds,
    refreshes and rebuilds."""
    engine.annotate(shot["work"].id, "status", "wip")
    engine.create_task(shot["shot"].id, "fx", ["FX"])
    index = ProjectIndex(engine.store)
    index.add(shot["task"])  # a duplicate add changes nothing

    def check():
        everything = index.records()
        kinds = {r.kind for r in everything} | {"grant", "no_such_kind"}
        for kind in kinds:
            assert index.records(kind) == [r for r in everything if r.kind == kind]

    check()
    engine.annotate(shot["work"].id, "status", "done")
    index.refresh()
    assert len(index.records("annotation")) == len(engine.index.records("annotation"))
    check()
    index.rebuild()
    check()
