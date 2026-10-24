"""Behaviour every StorePort implementation must satisfy.

Subclass ``StoreContract`` and implement ``make_store(actor)``; stores made in
one test must share one project so they act like several machines. Implement
``put_raw_record(store, data)`` too, to store a record document as a newer TM5
would write it; the tests that need it are skipped without it.
"""

from __future__ import annotations

import pytest

from tik_manager5.core.errors import (
    ClaimAlreadyRecorded,
    ClaimCollision,
    ClaimNotOwned,
    PointerConflict,
    RecordExists,
    RecordNotFound,
    SchemaTooNew,
)
from tik_manager5.core.ids import new_id
from tik_manager5.core.records import Record
from tik_manager5.store.port import ClaimState, Presence, StorePort


class StoreContract:
    def make_store(self, actor: str) -> StorePort:  # pragma: no cover - overridden
        raise NotImplementedError

    def put_raw_record(self, store: StorePort, data: dict) -> None:  # pragma: no cover
        pytest.skip("this store has no way to write a raw record document")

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

    @pytest.mark.parametrize("change", [{"kind": "future_kind"}, {"schema_version": 2}])
    def test_iter_records_refuses_or_skips_records_from_a_newer_tm5(self, change):
        store = self.make_store("a")
        t = Record.new("task", None, "arda")
        store.put_record(t)
        future = {**Record.new("task", None, "arda").to_dict(), **change}
        self.put_raw_record(store, future)
        w = Record.new("work", t.id, "arda")
        store.put_record(w)
        # By default a caller (about to write) refuses rather than miss it.
        with pytest.raises(SchemaTooNew):
            list(store.iter_records())
        everything = store.iter_records(skip_unreadable=True)
        assert {r.id for r in everything} == {t.id, w.id}
        tasks = store.iter_records(future.get("kind", "task"), skip_unreadable=True)
        assert {r.id for r in tasks} == ({t.id} if future["kind"] == "task" else set())
        with pytest.raises(SchemaTooNew):
            store.get_record(future["id"])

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
        e1 = a.append_event("work_version.created", new_id(), {"n": 1})
        a.append_event("work_version.created", None)
        b.append_event("note.added")
        assert e1.seq == 1 and e1.actor == "a"
        events = a.read_events()
        assert [(e.actor, e.seq) for e in events] == [("a", 1), ("a", 2), ("b", 1)]
        assert events[0].payload == {"n": 1}
        assert [(e.actor, e.seq) for e in b.read_events({"a": 1})] == [("a", 2), ("b", 1)]

    def test_abandon_claim(self):
        a, b = self.make_store("a"), self.make_store("b")
        stream = new_id()
        a.claim(stream, 1, "tok", {"user": "arda"})
        with pytest.raises(ClaimNotOwned):
            b.abandon_claim(stream, 1, "other")
        gone = a.abandon_claim(stream, 1, "tok", reason="extractor crashed")
        assert gone.state == ClaimState.ABANDONED
        assert gone.extra.get("abandon_reason") == "extractor crashed"
        assert b.list_claims(stream)[0].state == ClaimState.ABANDONED
        assert a.abandon_claim(stream, 1, "tok").state == ClaimState.ABANDONED  # idempotent
        with pytest.raises(ClaimNotOwned):
            a.promote_claim(stream, 1, "tok", new_id())  # released means released
        # The number is never reused.
        assert b.highest_claimed(stream) == 1
        with pytest.raises(ClaimCollision):
            b.claim(stream, 1, "tok-b", {"user": "anil"})

    def test_recorded_claim_cannot_be_abandoned(self):
        store = self.make_store("a")
        stream = new_id()
        store.claim(stream, 1, "tok", {"user": "arda"})
        store.promote_claim(stream, 1, "tok", new_id())
        with pytest.raises(ClaimAlreadyRecorded):
            store.abandon_claim(stream, 1, "tok")
        with pytest.raises(ClaimNotOwned):
            store.abandon_claim(stream, 2, "tok")

    def test_presence_notes(self):
        a, b = self.make_store("arda@ws1"), self.make_store("anil@ws2")
        scope = new_id()
        assert a.read_presence(scope) == []
        a.write_presence(scope, {"user": "arda", "host": "ws1", "pid": 11, "name": "Arda"})
        b.write_presence(scope, {"user": "anil", "host": "ws2", "pid": 22})
        notes = b.read_presence(scope)
        assert [n.actor for n in notes] == ["anil@ws2", "arda@ws1"]
        arda = notes[1]
        assert isinstance(arda, Presence)
        assert (arda.scope_id, arda.user, arda.host, arda.pid) == (scope, "arda", "ws1", 11)
        assert arda.info == {"name": "Arda"}
        assert arda.beat == 1 and arda.since and arda.heartbeat_at

        # A heartbeat keeps ``since`` and bumps the beat; it touches only our note.
        a.write_presence(scope, {"user": "arda", "host": "ws1", "pid": 11, "name": "Arda"})
        again = {n.actor: n for n in b.read_presence(scope)}
        assert again["arda@ws1"].beat == 2
        assert again["arda@ws1"].since == arda.since
        assert again["anil@ws2"].beat == 1

        # Clearing removes only our own note, and is harmless twice.
        a.clear_presence(scope)
        a.clear_presence(scope)
        assert [n.actor for n in a.read_presence(scope)] == ["anil@ws2"]
        assert a.read_presence(new_id()) == []

        # Opening again after a clear starts a fresh note.
        a.write_presence(scope, {"user": "arda"})
        fresh = {n.actor: n for n in b.read_presence(scope)}["arda@ws1"]
        assert fresh.beat == 1
