"""Latest change wins (docs/decisions/0003): decided by what each writer had seen, never clocks.

Every test runs on both index implementations (the ``index_kind`` fixture).
"""

from __future__ import annotations

from dataclasses import replace

from tik_manager5.core.records import Record

from .conftest import ANIL


def _offline(monkeypatch, *engines):
    """The engines stop catching up: their writes cannot see each other's (a sync lag)."""
    for eng in engines:
        monkeypatch.setattr(eng.ctx.index, "refresh", lambda: None)


def test_another_actor_restores_what_arda_deleted(make_engine, shot):
    arda = make_engine()
    anil = make_engine(ANIL)  # built before the delete: annotate catches it up
    sh20 = arda.create_subproject(shot["seq"].id, "SH020", "shot")
    deleted = arda.delete(sh20.id)
    restored = anil.restore(sh20.id)
    assert restored.body["supersedes"] == [deleted.id]
    for eng in (arda, anil):
        eng.refresh()
        assert not eng.is_deleted(sh20.id)
        assert sh20.id in [r.id for r in eng.children(shot["seq"].id)]
        assert eng.index.conflicts(sh20.id, "deleted") == []
    # And arda can delete it again: nobody's change is ignored for good.
    arda.delete(sh20.id)
    anil.refresh()
    assert anil.is_deleted(sh20.id)


def test_a_later_rename_by_someone_else_wins(make_engine, shot):
    arda = make_engine()
    anil = make_engine(ANIL)
    sh = shot["shot"].id
    arda.rename(sh, "Hero")
    anil.rename(sh, "Villain")
    for eng in (arda, anil):
        eng.refresh()
        assert eng.label(sh) == "Villain"
    arda.rename(sh, "Hero2")  # arda now saw anil's rename
    for eng in (arda, anil):
        eng.refresh()
        assert eng.label(sh) == "Hero2"
        assert eng.index.conflicts(sh, "label") == []


def test_concurrent_renames_pick_the_greatest_id_and_report_the_conflict(
    make_engine, shot, monkeypatch
):
    arda = make_engine()
    anil = make_engine(ANIL)
    sh = shot["shot"].id
    _offline(monkeypatch, arda, anil)
    a = arda.rename(sh, "Hero")
    b = anil.rename(sh, "Villain")
    assert a.body["supersedes"] == [] and b.body["supersedes"] == []
    monkeypatch.undo()
    winner, loser = sorted([a, b], key=lambda r: r.id, reverse=True)
    for eng in (arda, anil, make_engine(ANIL, actor="anil@other")):
        eng.refresh()
        assert eng.label(sh) == winner.body["value"]
        assert [r.id for r in eng.index.conflicts(sh, "label")] == [winner.id, loser.id]
    # Whoever edits next, having seen both, settles it.
    settled = anil.rename(sh, "Settled")
    assert settled.body["supersedes"] == sorted([a.id, b.id])
    arda.refresh()
    assert arda.label(sh) == "Settled"
    assert arda.index.conflicts(sh, "label") == []


def test_old_annotations_without_supersedes_still_resolve(make_engine, shot):
    """Annotations written before the rule (e.g. TM4 imports) supersede only their own actor's."""
    arda = make_engine()
    anil = make_engine(ANIL)
    sh = shot["shot"].id
    old = []
    for eng, value in ((arda, "wip"), (arda, "review"), (anil, "approved")):
        rec = Record.new("annotation", sh, eng.principal.id, {"field": "status", "value": value})
        old.append(eng.ctx.write(replace(rec, created_at="2000-01-01T00:00:00.000Z")))
    arda.refresh()
    heads = {r.id for r in arda.index.conflicts(sh, "status")}
    assert heads == {old[1].id, old[2].id}  # arda's "wip" is superseded by her "review"
    assert arda.status(sh) == max(old[1:], key=lambda r: r.id).body["value"]
    arda.annotate(sh, "status", "final")
    anil.refresh()
    assert anil.status(sh) == "final"
    assert anil.index.conflicts(sh, "status") == []


def test_notes_stay_a_log(make_engine, shot):
    arda = make_engine()
    anil = make_engine(ANIL)
    sh = shot["shot"].id
    first = arda.annotate(sh, "note", "one")
    anil.refresh()
    second = anil.annotate(sh, "note", "two")
    # The shown text follows the latest change, but every note stays in the log.
    assert second.body["supersedes"] == [first.id]
    arda.refresh()
    assert arda.index.current(sh, "note").body["value"] == "two"
    assert sorted(r.body["value"] for r in arda.index.notes(sh)) == ["one", "two"]


def test_cache_index_lists_every_annotation_of_a_field(tmp_path):
    from tik_manager5.cache import LocalCache
    from tik_manager5.engine import Engine, Principal, actor_for
    from tik_manager5.engine.cache_index import CacheIndex
    from tik_manager5.store.memory import MemoryBackend, MemoryStore

    arda = Principal("arda")
    store = MemoryStore(actor_for(arda, "ws"), MemoryBackend())
    index = CacheIndex(LocalCache(tmp_path / "c.sqlite", store))
    engine = Engine(store, tmp_path, arda, index=index)
    project = engine.create_project("Demo")
    sub = engine.create_subproject(project.id, "Assets", "global")
    engine.rename(sub.id, "Props")
    engine.rename(sub.id, "Sets")
    engine.annotate(sub.id, "status", "wip")
    labels = engine.index.annotations(sub.id, "label")
    assert sorted(r.body["value"] for r in labels) == ["Props", "Sets"]
