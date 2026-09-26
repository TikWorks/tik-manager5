"""Behaviour every StorePort implementation must satisfy.

Subclass ``StoreContract`` and implement ``make_store(actor)``; stores made in
one test must share one project so they act like several machines.
"""

from __future__ import annotations

import pytest

from tik.core.errors import (
    ClaimCollision,
    ClaimNotOwned,
    PointerConflict,
    RecordExists,
    RecordNotFound,
)
from tik.core.ids import new_id
from tik.core.records import Record
from tik.store.port import ClaimState, StorePort


class StoreContract:
    def make_store(self, actor: str) -> StorePort:  # pragma: no cover - overridden
        raise NotImplementedError

    def test_is_a_store_port(self):
        assert isinstance(self.make_store("a"), StorePort)

    def test_records_are_write_once(self):
        store = self.make_store("a")
        rec = Record.new("task", None, "arda", {"name": "anim"})
        receipt = store.put_record(rec)
        assert receipt.revision == rec.revision
        assert store.get_record(rec.id) == rec
        with pytest.raises(RecordExists):
            store.put_record(rec)

    def test_missing_record(self):
        with pytest.raises(RecordNotFound):
            self.make_store("a").get_record(new_id())

    def test_iter_records_by_kind(self):
        store = self.make_store("a")
        t = Record.new("task", None, "arda")
        w = Record.new("work", t.id, "arda")
        store.put_record(t)
        store.put_record(w)
        assert {r.id for r in store.iter_records("work")} == {w.id}
        assert {r.id for r in store.iter_records()} >= {t.id, w.id}

    def test_records_visible_to_other_actor(self):
        a, b = self.make_store("a"), self.make_store("b")
        rec = Record.new("task", None, "arda")
        a.put_record(rec)
        assert b.get_record(rec.id) == rec

    def test_claim_collision_between_actors(self):
        a, b = self.make_store("a"), self.make_store("b")
        stream = new_id()
        claim = a.claim(stream, 1, "tok-a", {"user": "arda"})
        assert claim.state == ClaimState.CLAIMING and claim.number == 1
        with pytest.raises(ClaimCollision):
            b.claim(stream, 1, "tok-b", {"user": "anil"})
        assert b.claim(stream, 2, "tok-b", {"user": "anil"}).number == 2
        assert a.highest_claimed(stream) == 2
        assert [c.number for c in a.list_claims(stream)] == [1, 2]

    def test_claim_replay_with_same_token_is_ours(self):
        store = self.make_store("a")
        stream = new_id()
        store.claim(stream, 1, "tok", {"user": "arda"})
        again = store.claim(stream, 1, "tok", {"user": "arda"})
        assert again.owner_token == "tok"

    def test_promote_claim(self):
        store = self.make_store("a")
        stream = new_id()
        store.claim(stream, 1, "tok", {"user": "arda"})
        with pytest.raises(ClaimNotOwned):
            store.promote_claim(stream, 1, "other", new_id())
        rid = new_id()
        promoted = store.promote_claim(stream, 1, "tok", rid)
        assert promoted.state == ClaimState.RECORDED and promoted.record_id == rid
        assert store.list_claims(stream)[0].state == ClaimState.RECORDED

    def test_highest_claimed_empty(self):
        assert self.make_store("a").highest_claimed(new_id()) == 0

    def test_pointer_swap(self):
        a, b = self.make_store("a"), self.make_store("b")
        name = f"latest/{new_id()}"
        assert a.read_pointer(name) is None
        r1 = a.swap_pointer(name, "v1", None)
        with pytest.raises(PointerConflict):
            b.swap_pointer(name, "vX", None)
        p = b.read_pointer(name)
        assert p is not None and p.value == "v1" and p.revision == r1.revision
        b.swap_pointer(name, "v2", p.revision)
        with pytest.raises(PointerConflict):
            a.swap_pointer(name, "v3", r1.revision)
        assert a.read_pointer(name).value == "v2"

    def test_events_are_per_actor(self):
        a, b = self.make_store("a"), self.make_store("b")
        e1 = a.append_event("version.created", new_id(), {"n": 1})
        a.append_event("version.created", None)
        b.append_event("note.added")
        assert e1.seq == 1 and e1.actor == "a"
        events = a.read_events()
        assert [(e.actor, e.seq) for e in events] == [("a", 1), ("a", 2), ("b", 1)]
        assert events[0].payload == {"n": 1}
        assert [(e.actor, e.seq) for e in b.read_events({"a": 1})] == [("a", 2), ("b", 1)]
