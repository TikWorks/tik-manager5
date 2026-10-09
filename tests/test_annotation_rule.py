"""ProjectIndex and LocalCache resolve annotations by the same rule (tik.core.annotations)."""

from __future__ import annotations

import random
from dataclasses import replace

import pytest

from tik.cache import LocalCache
from tik.core.annotations import AnnotationRef, annotation_actor, pick_annotation
from tik.core.records import Record
from tik.engine import CacheIndex, Engine, Principal, ProjectIndex, actor_for
from tik.store.memory import MemoryBackend, MemoryStore

FIELDS = ("label", "status", "deleted")


def _ref(id, by, actor, seq, at="2026-01-01T00:00:00.000Z", value=None, replaces=()):
    return AnnotationRef(id, by, at, actor, seq, value, tuple(replaces))


def test_pick_annotation_rule():
    # Within one actor: seq wins over created_at; a known seq beats an unknown one.
    a = _ref("01", "arda", "arda@ws", 2, at="2000-01-01T00:00:00.000Z", value="new")
    b = _ref("02", "arda", "arda@ws", 1, at="2030-01-01T00:00:00.000Z", value="old")
    c = _ref("03", "arda", "arda@ws", None, at="2040-01-01T00:00:00.000Z", value="scan")
    assert [r.value for r in pick_annotation([a, b, c], "arda")] == ["new"]
    # Across actors: the target creator first, then the greatest id; clocks ignored.
    d = _ref("09", "anil", "anil@ws", 1, at="2099-01-01T00:00:00.000Z", value="other")
    assert [r.value for r in pick_annotation([a, d], "arda")] == ["new", "other"]
    assert [r.value for r in pick_annotation([a, d], "bora")] == ["other", "new"]


def test_an_edit_made_over_another_replaces_it():
    """Causal order, not clocks: an annotation names the ones its writer saw."""
    mine = _ref("05", "arda", "arda@ws", 1, value="wip")
    over = _ref("02", "anil", "anil@ws", 1, value="approved", replaces=["05"])
    # Anil saw Arda's value: his wins although Arda created the target and has the greater id.
    assert [r.value for r in pick_annotation([mine, over], "arda")] == ["approved"]
    # Arda answers having seen Anil's: hers wins again.
    back = _ref("01", "arda", "arda@ws", 2, value="review", replaces=["02"])
    assert [r.value for r in pick_annotation([mine, over, back], "anil")] == ["review"]
    # Concurrent edits (neither saw the other) fall back to the tie-break.
    other = _ref("09", "bora", "bora@ws", 1, value="hold", replaces=["05"])
    assert [r.value for r in pick_annotation([mine, over, other], "arda")] == [
        "hold",
        "approved",
    ]
    # An actor's older annotation does not come back when its latest is replaced.
    old = _ref("03", "bora", "bora@ws", 0, value="older")
    assert [r.value for r in pick_annotation([old, other, over], "x")] == ["hold", "approved"]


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
            )
        out[(tid, "label()")] = index.label(tid)
        out[(tid, "deleted()")] = index.is_deleted(tid)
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
        (Principal("anil"), "ws1"),
        (Principal("bora"), "ws3"),
    ]
    engines = [Engine(MemoryStore(actor_for(p, host), backend), tmp_path, p) for p, host in people]
    early = CacheIndex(LocalCache(tmp_path / "early.sqlite", MemoryStore("early@x", backend)))
    root = engines[0]
    project = root.create_project("Demo")
    targets = [root.create_subproject(project.id, f"F{i}", "asset").id for i in range(3)]
    targets.append(engines[2].create_subproject(project.id, "Anils", "asset").id)

    values = {"label": ["A", "B", "C"], "status": ["wip", "review", "approved"]}
    for tick in range(60):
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

    store = MemoryStore("reader@x", backend)
    memory = ProjectIndex(store)
    cache = CacheIndex(LocalCache(tmp_path / "cache.sqlite", store))
    expected = _answers(memory, targets)
    assert _answers(cache, targets) == expected

    # The writers' own incrementally-built indexes agree once caught up.
    for eng in engines:
        eng.index.rebuild() if scan_only else eng.refresh()
        assert _answers(eng.index, targets) == expected

    # A cache built before the writes and caught up only through refresh() agrees.
    early.rebuild() if scan_only else early.refresh()
    assert _answers(early, targets) == expected
