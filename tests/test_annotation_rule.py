"""ProjectIndex and LocalCache resolve annotations by the same rule
(tik_manager5.core.annotations)."""

from __future__ import annotations

import random
from dataclasses import replace

import pytest

from tik_manager5.cache import LocalCache
from tik_manager5.core.annotations import (
    AnnotationRef,
    annotation_actor,
    pick_annotation,
    resolve_annotations,
)
from tik_manager5.core.records import Record
from tik_manager5.engine import CacheIndex, Engine, Principal, ProjectIndex, actor_for
from tik_manager5.store.memory import MemoryBackend, MemoryStore

FIELDS = ("label", "status", "deleted", "subproject_type", "note", "tag", "metadata.fps")


def _ref(id, by, actor, seq, at="2026-01-01T00:00:00.000Z", value=None, supersedes=()):
    return AnnotationRef(id, by, at, actor, seq, value, tuple(supersedes))


def test_pick_annotation_rule():
    # Within one actor: seq wins over created_at; a known seq beats an unknown one.
    a = _ref("01", "arda", "arda@ws", 2, at="2000-01-01T00:00:00.000Z", value="new")
    b = _ref("02", "arda", "arda@ws", 1, at="2030-01-01T00:00:00.000Z", value="old")
    c = _ref("03", "arda", "arda@ws", None, at="2040-01-01T00:00:00.000Z", value="scan")
    assert [r.value for r in pick_annotation([a, b, c])] == ["new"]
    # Across actors, nothing superseded: concurrent heads, the greatest id first; clocks
    # and the target's creator are ignored.
    d = _ref("09", "adam", "adam@ws", 1, at="2099-01-01T00:00:00.000Z", value="other")
    res = resolve_annotations([a, d])
    assert [r.value for r in res.heads] == ["other", "new"] and res.conflicted
    # An annotation that saw the other's supersedes it, whatever the ids or clocks.
    e = replace(_ref("05", "arda", "arda@ws", 3, value="seen"), supersedes=("09",))
    res = resolve_annotations([a, d, e])
    assert res.winner.value == "seen" and not res.conflicted
    assert [r.value for r in pick_annotation([a, d, e])] == ["seen", "other"]


def test_an_edit_made_over_another_supersedes_it():
    """Causal order, not clocks: an annotation names the ones its writer saw."""
    mine = _ref("05", "arda", "arda@ws", 1, value="wip")
    over = _ref("02", "adam", "adam@ws", 1, value="approved", supersedes=["05"])
    # Adam saw Arda's value: his wins although Arda's has the greater id.
    assert resolve_annotations([mine, over]).winner.value == "approved"
    # Arda answers having seen Adam's: hers wins again.
    back = _ref("01", "arda", "arda@ws", 2, value="review", supersedes=["02"])
    assert resolve_annotations([mine, over, back]).winner.value == "review"
    # Concurrent edits (neither saw the other) are both heads: the greatest id wins.
    other = _ref("09", "bora", "bora@ws", 1, value="hold", supersedes=["05"])
    res = resolve_annotations([mine, over, other])
    assert [r.value for r in res.heads] == ["hold", "approved"] and res.conflicted
    # An actor's older annotation does not come back when its latest is superseded.
    old = _ref("03", "bora", "bora@ws", 0, value="older")
    res = resolve_annotations([old, other, over])
    assert [r.value for r in res.heads] == ["hold", "approved"]


def test_annotation_actor_fallback():
    assert annotation_actor("arda", "ws", None) == ("arda@ws", None)
    assert annotation_actor("arda", "ws", ("arda@ws", 4)) == ("arda@ws", 4)
    assert actor_for(Principal("arda"), "ws") == "arda@ws"
    assert actor_for("arda", "ws") == "arda@ws"


def _answers(index, targets):
    out = {}
    for tid in targets:
        for field in FIELDS:
            current = index.current(tid, field)
            out[(tid, field)] = (
                current.id if current else None,
                [r.id for r in index.latest_per_actor(tid, field)],
                index.value(tid, field),
                [r.id for r in index.conflicts(tid, field)],
            )
        out[(tid, "label()")] = index.label(tid)
        out[(tid, "deleted()")] = index.is_deleted(tid)
    out["conflicted_fields()"] = index.conflicted_fields()
    # Scoped to some targets (an unknown id among them): the same pairs, only theirs.
    subset = [targets[0], targets[-1], "not-indexed"]
    scoped = index.conflicted_fields(subset)
    assert scoped == [c for c in out["conflicted_fields()"] if c[0] in subset]
    assert index.conflicted_fields([]) == []
    out["conflicted_fields(subset)"] = scoped
    return out


@pytest.mark.parametrize("scan_only", [False, True], ids=["evented", "with_scan_only"])
@pytest.mark.parametrize("seed", range(5))
def test_same_writes_resolve_identically(tmp_path, seed, scan_only):
    """Random annotation writes from four actors; every index gives the same answers.

    ``scan_only`` adds records whose event never arrived. Only a rebuild (a full scan)
    can find those, so then the incremental indexes are rebuilt before comparing.
    """
    rng = random.Random(seed)
    backend = MemoryBackend()
    people = [
        (Principal("arda"), "ws1"),
        (Principal("arda"), "ws2"),  # same user, another machine: another actor
        (Principal("adam"), "ws1"),
        (Principal("bora"), "ws3"),
    ]
    engines = [Engine(MemoryStore(actor_for(p, host), backend), tmp_path, p) for p, host in people]
    early = CacheIndex(LocalCache(tmp_path / "early.sqlite", MemoryStore("early@x", backend)))
    root = engines[0]
    project = root.create_project("Demo")
    targets = [root.create_subproject(project.id, f"F{i}", "asset").id for i in range(3)]
    targets.append(engines[2].create_subproject(project.id, "Adams", "asset").id)

    values = {
        "label": ["A", "B", "C"],
        "status": ["wip", "review", "approved"],
        "subproject_type": ["asset", "shot"],
        "note": ["one", "two"],
        "tag": [["a"], ["b", "c"]],
        "metadata.fps": [24, 25, None],
    }
    for tick in range(120):
        eng = rng.choice(engines)
        tid = rng.choice(targets)
        field = rng.choice(FIELDS)
        value = rng.choice([True, False]) if field == "deleted" else rng.choice(values[field])
        if field == "label":
            value = f"{value}{targets.index(tid)}"  # sibling labels stay unique (engine rule)
        if tick % 7 == 3:
            # A clock that jumped backwards: the event seq must still decide.
            rec = Record.new("annotation", tid, eng.principal.id, {"field": field, "value": value})
            eng.ctx.write(replace(rec, created_at="2000-01-01T00:00:00.000Z"))
        elif scan_only and tick % 11 == 5:
            # A record whose event never arrived (only a scan finds it).
            rec = Record.new(
                "annotation",
                tid,
                eng.principal.id,
                {"field": field, "value": value},
                host=eng.ctx.host,
            )
            eng.store.put_record(rec)
        else:
            eng.annotate(tid, field, value)

    # Two edits of one metadata key that had not seen each other: a conflict every seed has.
    for eng, fps in ((engines[1], 30), (engines[3], 48)):
        body = {"field": "metadata.fps", "value": fps, "supersedes": []}
        eng.ctx.write(Record.new("annotation", targets[0], eng.principal.id, body))

    store = MemoryStore("reader@x", backend)
    memory = ProjectIndex(store)
    cache = CacheIndex(LocalCache(tmp_path / "cache.sqlite", store))
    expected = _answers(memory, targets)
    assert (targets[0], "metadata.fps") in expected["conflicted_fields()"]
    assert _answers(cache, targets) == expected

    # The writers' own incrementally-built indexes agree once caught up.
    for eng in engines:
        eng.index.rebuild() if scan_only else eng.refresh()
        assert _answers(eng.index, targets) == expected

    # A cache built before the writes and caught up only through refresh() agrees.
    early.rebuild() if scan_only else early.refresh()
    assert _answers(early, targets) == expected


def test_scoped_conflicted_fields_past_sqlite_variable_limit(tmp_path):
    """More target ids than one IN (...) query binds: the cache asks in chunks."""
    backend = MemoryBackend()
    arda = Engine(MemoryStore("arda@ws", backend), tmp_path, Principal("arda"))
    adam = Engine(MemoryStore("adam@ws", backend), tmp_path, Principal("adam"))
    project = arda.create_project("Demo")
    target = arda.create_subproject(project.id, "F", "asset").id
    for eng, status in ((arda, "wip"), (adam, "review")):
        body = {"field": "status", "value": status, "supersedes": []}
        eng.ctx.write(Record.new("annotation", target, eng.principal.id, body))
    cache = CacheIndex(LocalCache(tmp_path / "cache.sqlite", MemoryStore("reader@x", backend)))
    ids = [f"missing-{i:05d}" for i in range(1200)] + [target]
    assert cache.conflicted_fields(ids) == [(target, "status")] == cache.conflicted_fields()
    assert ProjectIndex(MemoryStore("r2@x", backend)).conflicted_fields(ids) == [(target, "status")]
