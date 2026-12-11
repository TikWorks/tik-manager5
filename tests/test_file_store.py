import os
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from tik_manager5.core import canonical
from tik_manager5.core.errors import ClaimCollision, RecordNotReady
from tik_manager5.core.ids import new_id
from tik_manager5.core.records import Record
from tik_manager5.store.fs import FileStore
from tik_manager5.store.fs.names import decode_component, encode_component
from tik_manager5.store.port import ClaimState, Visibility

from .store_contract import StoreContract


class TestFileStore(StoreContract):
    @pytest.fixture(autouse=True)
    def _root(self, tmp_path):
        self.root = tmp_path / ".tik"

    def make_store(self, actor):
        return FileStore(self.root, actor)

    def put_raw_record(self, store, data):
        path = store.record_path(data["id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(canonical.dumps(data))


class TestFileStoreWithoutHardlinks(TestFileStore):
    """The O_CREAT|O_EXCL fallback used on filesystems without hard links."""

    def make_store(self, actor):
        return FileStore(self.root, actor, hardlinks=False)


@pytest.fixture
def root(tmp_path):
    return tmp_path / ".tik"


# Records -------------------------------------------------------------------
def test_record_path_is_sharded_by_month_and_id(root):
    store = FileStore(root, "a")
    rec = Record.new("task", None, "arda")
    store.put_record(rec)
    path = store.record_path(rec.id)
    assert path.is_file()
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    assert path.relative_to(root).parts == ("records", month, rec.id[-2:], f"{rec.id}.json")
    assert canonical.loads(path.read_bytes())["kind"] == "task"
    # No temp files are left behind.
    assert os.listdir(path.parent) == [path.name]


@pytest.mark.parametrize("content", [b"", b'{"kind":"task","id":"'])
def test_truncated_record_is_not_ready(root, content):
    store = FileStore(root, "a")
    rid = new_id()
    path = store.record_path(rid)
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    with pytest.raises(RecordNotReady):
        store.get_record(rid)
    # iter_records skips it instead of failing.
    assert list(store.iter_records()) == []


def test_receipt_visibility(root):
    assert FileStore(root, "a").put_record(Record.new("task", None, "a")).visibility == (
        Visibility.SHARED
    )
    local = FileStore(root, "a", visibility=Visibility.LOCAL)
    assert local.put_record(Record.new("task", None, "a")).visibility == Visibility.LOCAL


def test_capabilities(root):
    caps = FileStore(root, "a").capabilities
    assert caps.exclusive_claim
    assert not (caps.locks or caps.realtime or caps.enforced_permissions or caps.durable_ack)


# Claims --------------------------------------------------------------------
def test_claim_file_layout(root):
    store = FileStore(root, "a")
    stream = new_id()
    store.claim(stream, 6, "tok", {"user": "arda", "host": "ws1", "pid": 42, "dcc": "maya"})
    path = root / "claims" / stream / "v00006.claim"
    doc = canonical.loads(path.read_bytes())
    assert doc["state"] == "claiming"
    assert doc["owner_token"] == "tok"
    assert (doc["user"], doc["host"], doc["pid"], doc["record_id"]) == ("arda", "ws1", 42, None)
    assert doc["extra"] == {"dcc": "maya"}
    assert os.listdir(path.parent) == ["v00006.claim"]


def test_claim_replay_from_another_store_object(root):
    """An SMB reconnect replays our CREATE: the file exists, and it is ours."""
    stream = new_id()
    first = FileStore(root, "a").claim(stream, 1, "tok", {"user": "arda"})
    again = FileStore(root, "a").claim(stream, 1, "tok", {"user": "arda"})
    assert again == first


def test_claim_collision_reports_owner(root):
    stream = new_id()
    FileStore(root, "a").claim(stream, 1, "tok-a", {"user": "arda", "host": "ws1"})
    with pytest.raises(ClaimCollision) as info:
        FileStore(root, "b").claim(stream, 1, "tok-b", {"user": "adam"})
    assert info.value.owner == {"user": "arda", "host": "ws1"}


def test_claim_collision_with_unwritten_claim(root):
    """A claim file that stays empty still owns its number."""
    store = FileStore(root, "a")
    stream = new_id()
    folder = root / "claims" / stream
    folder.mkdir(parents=True)
    (folder / "v00001.claim").write_bytes(b"")
    with pytest.raises(ClaimCollision):
        store.claim(stream, 1, "tok", {})
    assert store.highest_claimed(stream) == 1
    [claim] = store.list_claims(stream)
    assert claim.number == 1 and claim.state == ClaimState.CLAIMING
    assert claim.extra == {"unreadable": True}


def test_abandoned_claim_is_derived(root):
    stream = new_id()
    store = FileStore(root, "a", abandon_after=timedelta(hours=24))
    store.claim(stream, 1, "tok", {"user": "arda"})
    store.claim(stream, 2, "tok2", {"user": "arda"})
    store.promote_claim(stream, 2, "tok2", new_id())
    # Age both claims by two days.
    old = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat().replace("+00:00", "Z")
    for n in (1, 2):
        path = root / "claims" / stream / f"v{n:05d}.claim"
        doc = canonical.loads(path.read_bytes())
        doc["claimed_at"] = old
        path.write_bytes(canonical.dumps(doc))
    states = {c.number: c.state for c in store.list_claims(stream)}
    assert states == {1: ClaimState.ABANDONED, 2: ClaimState.RECORDED}
    # The file itself still says "claiming": abandonment is a reader's view.
    assert canonical.loads((root / "claims" / stream / "v00001.claim").read_bytes())["state"] == (
        "claiming"
    )
    # A generous threshold sees it as live, and the number is never reused.
    assert FileStore(root, "a", abandon_after=timedelta(days=7)).list_claims(stream)[0].state == (
        ClaimState.CLAIMING
    )
    with pytest.raises(ClaimCollision):
        FileStore(root, "b").claim(stream, 1, "tok-b", {})


@pytest.mark.parametrize(
    "copy_name, vendor",
    [
        ("v00001 (Arda's conflicted copy 2026-09-25).claim", "dropbox"),
        ("v00001 (1).claim", "gdrive"),
        ("v00001-WS-ARDA.claim", "onedrive"),
    ],
)
def test_list_claims_surfaces_conflict_copies(root, copy_name, vendor):
    store = FileStore(root, "a")
    stream = new_id()
    store.claim(stream, 1, "tok-a", {"user": "arda"})
    folder = root / "claims" / stream
    doc = canonical.loads((folder / "v00001.claim").read_bytes())
    doc.update(owner_token="tok-b", user="adam")
    (folder / copy_name).write_bytes(canonical.dumps(doc))
    claims = store.list_claims(stream)
    assert [(c.number, c.owner_token, c.conflicted) for c in claims] == [
        (1, "tok-a", False),
        (1, "tok-b", True),
    ]
    assert store.highest_claimed(stream) == 1


def test_conflict_copy_counts_for_highest_claimed(root):
    store = FileStore(root, "a")
    stream = new_id()
    folder = root / "claims" / stream
    folder.mkdir(parents=True)
    (folder / "v00007 (1).claim").write_bytes(b"{}\n")
    assert store.highest_claimed(stream) == 7


# Pointers ------------------------------------------------------------------
def test_pointer_file_layout(root):
    store = FileStore(root, "a")
    work = new_id()
    receipt = store.swap_pointer(f"latest/{work}", "v1", None)
    path = root / "pointers" / "latest" / f"{work}.json"
    assert canonical.loads(path.read_bytes()) == {"value": "v1", "revision": receipt.revision}
    # Lock and temp files are gone.
    assert os.listdir(path.parent) == [path.name]


def test_pointer_same_value_gets_new_revision(root):
    store = FileStore(root, "a")
    r1 = store.swap_pointer("live/x", "v1", None).revision
    r2 = store.swap_pointer("live/x", "v2", r1).revision
    r3 = store.swap_pointer("live/x", "v1", r2).revision
    assert len({r1, r2, r3}) == 3


def test_stale_pointer_lock_is_broken(root):
    store = FileStore(root, "a", lock_stale_after=0.2)
    path = store.pointer_path("live/x")
    path.parent.mkdir(parents=True)
    (path.parent / f".{path.name}.lock").write_bytes(b'{"token":"crashed"}\n')
    assert store.swap_pointer("live/x", "v1", None).revision
    assert store.read_pointer("live/x").value == "v1"


@pytest.mark.parametrize("name", ["", "a//b", "/a", "a/"])
def test_bad_pointer_names(root, name):
    with pytest.raises(ValueError):
        FileStore(root, "a").pointer_path(name)


# Events --------------------------------------------------------------------
def test_event_lock_outlasts_an_smb_stall(root):
    store = FileStore(root, "a")
    assert store._append_stale_after > 35  # an SMB lease break stalls about 35 s (TM5-24)
    assert store.with_actor("b")._append_stale_after == store._append_stale_after


def test_append_that_lost_its_lock_takes_a_new_seq(root):
    # Two processes of one actor; the first stalls inside the lock (an SMB lease break)
    # long enough for the second to break the lock as stale and append.
    stalled = FileStore(root, "a@ws", append_lock_stale_after=0.2)
    other = FileStore(root, "a@ws", append_lock_stale_after=0.2)
    real_sync = stalled._sync_log_state
    holding = threading.Event()

    def slow_sync(folder, lock=None):
        synced = real_sync(folder, lock)
        if not holding.is_set():
            holding.set()
            time.sleep(0.6)
        return synced

    stalled._sync_log_state = slow_sync
    got = []
    thread = threading.Thread(target=lambda: got.append(stalled.append_event("x")))
    thread.start()
    assert holding.wait(5)
    second = other.append_event("y")
    thread.join()
    seqs = [e.seq for e in other.read_events()]
    assert sorted(seqs) == [1, 2]
    assert {second.seq, got[0].seq} == {1, 2}


def test_append_that_lost_its_lock_keeps_the_breakers_line(root, monkeypatch):
    # The stalled holder reads the log while the breaker's line is half written. It must
    # not cut that line as a torn tail once its own lock is gone.
    from tik_manager5.store.fs import atomic

    stalled = FileStore(root, "a@ws", append_lock_stale_after=0.2)
    FileStore(root, "a@ws").append_event("first")
    folder = root / "events" / encode_component("a@ws")
    segment = folder / "000000000001.jsonl"
    line = segment.read_bytes().replace(b'"seq":1', b'"seq":2').replace(b"first", b"second")
    assert b'"seq":2' in line
    half = len(line) // 2
    real_read = atomic.read_bytes_shared
    steps = []

    def read(path):
        path = os.fspath(path)
        if path == os.fspath(segment) and not steps:
            # Meanwhile the breaker took the lock and has written half its line.
            steps.append("half")
            (folder / ".append.lock").write_bytes(b"the breaker")
            with open(segment, "ab") as handle:
                handle.write(line[:half])
        elif path.endswith(".append.lock") and steps == ["half"]:
            # The breaker's write lands; a cut made before this would damage it.
            steps.append("whole")
            with open(segment, "ab") as handle:
                handle.write(line[half:])
            os.unlink(folder / ".append.lock")
        return real_read(path)

    monkeypatch.setattr(atomic, "read_bytes_shared", read)
    event = stalled.append_event("x")
    assert steps == ["half", "whole"]
    assert [e.type for e in stalled.read_events()] == ["first", "second", "x"]
    assert event.seq == 3


def test_events_roll_segments_and_resume(root):
    store = FileStore(root, "arda@ws1", events_per_segment=3)
    for _ in range(7):
        store.append_event("x")
    folder = root / "events" / encode_component("arda@ws1")
    assert sorted(os.listdir(folder)) == [
        "000000000001.jsonl",
        "000000000004.jsonl",
        "000000000007.jsonl",
    ]
    # A new process resumes the sequence.
    again = FileStore(root, "arda@ws1", events_per_segment=3)
    assert again.append_event("y").seq == 8
    assert [e.seq for e in again.read_events()] == list(range(1, 9))
    assert [e.seq for e in again.read_events({"arda@ws1": 5})] == [6, 7, 8]


def test_read_events_skips_old_segments(root, monkeypatch):
    store = FileStore(root, "a", events_per_segment=2)
    for _ in range(6):
        store.append_event("x")
    from tik_manager5.store.fs import atomic

    opened = []
    real = atomic.open_shared_read

    def spy(path):
        opened.append(os.path.basename(path))
        return real(path)

    monkeypatch.setattr(atomic, "open_shared_read", spy)
    assert [e.seq for e in store.read_events({"a": 4})] == [5, 6]
    assert opened == ["000000000005.jsonl"]


def _spy_reads(monkeypatch):
    """Count the bytes read from event segments."""
    from tik_manager5.store.fs import atomic

    read = []
    real = atomic.open_shared_read

    class Counted:
        def __init__(self, fh):
            self.fh = fh

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.fh.close()

        def seek(self, offset):
            return self.fh.seek(offset)

        def read(self):
            data = self.fh.read()
            read.append(len(data))
            return data

    monkeypatch.setattr(atomic, "open_shared_read", lambda path: Counted(real(path)))
    return read


def test_read_events_reads_only_what_was_added(root, monkeypatch):
    writer = FileStore(root, "a")
    reader = FileStore(root, "b")
    for _ in range(3):
        writer.append_event("x")
    read = _spy_reads(monkeypatch)
    assert [e.seq for e in reader.read_events()] == [1, 2, 3]
    assert read and read[-1] > 0
    read.clear()
    # Nothing new: the log is opened past what was read, and nothing comes back.
    assert reader.read_events({"a": 3}) == []
    assert read == [0]
    writer.append_event("y")
    read.clear()
    assert [(e.seq, e.type) for e in reader.read_events({"a": 3})] == [(4, "y")]
    assert 0 < read[0] < 200  # one line, not the whole log
    # A caller that has seen less (a rebuilt cache) still gets every event.
    assert [e.seq for e in reader.read_events({"a": 1})] == [2, 3, 4]
    assert [e.seq for e in reader.read_events()] == [1, 2, 3, 4]


def test_read_events_past_a_torn_line_and_a_new_segment(root):
    writer = FileStore(root, "a", events_per_segment=2)
    reader = FileStore(root, "b")
    writer.append_event("one")
    segment = root / "events" / "a" / "000000000001.jsonl"
    with open(segment, "ab") as fh:
        fh.write(b'{"actor":"a","seq":2,"ty')  # still being written
    assert [e.seq for e in reader.read_events()] == [1]
    with open(segment, "ab") as fh:
        fh.write(b'pe":"two","at":"","record_id":null,"payload":{}}\n')
    assert [(e.seq, e.type) for e in reader.read_events({"a": 1})] == [(2, "two")]
    writer = FileStore(root, "a", events_per_segment=2)
    writer.append_event("three")  # rolls over to a new segment
    assert [(e.seq, e.type) for e in reader.read_events({"a": 2})] == [(3, "three")]
    assert [e.seq for e in reader.read_events({"a": 3})] == []


def test_torn_event_line_is_ignored_and_repaired(root):
    store = FileStore(root, "a")
    store.append_event("one")
    store.append_event("two")
    segment = root / "events" / "a" / "000000000001.jsonl"
    with open(segment, "ab") as fh:
        fh.write(b'{"actor":"a","seq":3,"ty')  # crash mid-write
    reader = FileStore(root, "b")
    assert [e.seq for e in reader.read_events()] == [1, 2]
    # The writer (restarted) resumes at 3 and its new line is not glued to the torn one.
    restarted = FileStore(root, "a")
    assert restarted.append_event("three").seq == 3
    assert [(e.seq, e.type) for e in reader.read_events()] == [
        (1, "one"),
        (2, "two"),
        (3, "three"),
    ]


def test_append_notices_other_process_with_same_actor(root):
    a1, a2 = FileStore(root, "a"), FileStore(root, "a")
    assert a1.append_event("x").seq == 1
    assert a2.append_event("x").seq == 2
    assert a1.append_event("x").seq == 3


@pytest.mark.parametrize(
    "actor", ["arda", "Arda", "arda@WS-01", "CON", "nul.txt", ".hidden", "trail.", "a/b\\c:d", "ü"]
)
def test_actor_names_round_trip(root, actor):
    encoded = encode_component(actor)
    assert decode_component(encoded) == actor
    assert "/" not in encoded and "\\" not in encoded and ":" not in encoded
    assert not encoded.startswith(".") and not encoded.endswith(".")
    assert encoded.split(".")[0].lower() not in {"con", "nul"}
    store = FileStore(root, actor)
    store.append_event("x")
    assert [(e.actor, e.seq) for e in store.read_events()] == [(actor, 1)]


def test_actor_case_is_kept_apart(root):
    FileStore(root, "arda").append_event("x")
    FileStore(root, "Arda").append_event("y")
    assert [(e.actor, e.type) for e in FileStore(root, "z").read_events()] == [
        ("Arda", "y"),
        ("arda", "x"),
    ]


def test_empty_actor_is_rejected(root):
    with pytest.raises(ValueError):
        FileStore(root, "")


# Record packs (TM5-25) -----------------------------------------------------
@pytest.fixture
def packing(monkeypatch):
    from tik_manager5.store.fs import store as store_mod

    monkeypatch.setattr(store_mod, "_PACK_AFTER", 1)
    return store_mod


def _counting_reads(monkeypatch, store_mod):
    reads = []
    real = store_mod._read_or_none

    def counted(path):
        reads.append(path)
        return real(path)

    monkeypatch.setattr(store_mod, "_read_or_none", counted)
    return reads


def test_a_scan_packs_each_folder_and_the_next_scan_reads_the_pack(root, packing, monkeypatch):
    store = FileStore(root, "a")
    recs = [Record.new("task", None, "arda") for _ in range(20)]
    for rec in recs:
        store.put_record(rec)
    expected = sorted(r.id for r in recs)
    assert sorted(r.id for r in store.iter_records()) == expected
    for rec in recs:
        assert (store.record_path(rec.id).parent / ".pack.jsonl").is_file()

    reads = _counting_reads(monkeypatch, packing)
    again = list(FileStore(root, "b").iter_records())
    assert sorted(r.id for r in again) == expected and reads == []
    assert {r.id: r.to_dict() for r in again} == {r.id: r.to_dict() for r in recs}


def test_a_record_written_after_the_pack_is_read_from_its_file(root, packing, monkeypatch):
    store = FileStore(root, "a")
    first = Record.new("task", None, "arda")
    store.put_record(first)
    list(store.iter_records())
    later = Record.new("task", None, "arda")
    store.put_record(later)
    reads = _counting_reads(monkeypatch, packing)
    assert {r.id for r in store.iter_records()} == {first.id, later.id}
    assert reads == [store.record_path(later.id)]


def test_a_pack_never_brings_back_a_record_whose_file_is_gone(root, packing):
    store = FileStore(root, "a")
    rec = Record.new("task", None, "arda")
    store.put_record(rec)
    list(store.iter_records())
    store.record_path(rec.id).unlink()
    assert list(store.iter_records()) == []


def test_a_pack_entry_counts_only_under_its_own_file_name(root, packing):
    store = FileStore(root, "a")
    rec = Record.new("task", None, "arda")
    store.put_record(rec)
    folder = store.record_path(rec.id).parent
    impostor = Record.new("task", None, "mallory").to_dict()
    (folder / ".pack.jsonl").write_bytes(b"not json\n" + canonical.dumps(impostor) + b"\n")
    assert [r.id for r in store.iter_records()] == [rec.id]


def test_a_half_written_record_stays_out_of_the_pack(root, packing):
    store = FileStore(root, "a")
    rec = Record.new("task", None, "arda")
    store.put_record(rec)
    half = store.record_path(rec.id).with_name(f"{new_id()}.json")
    half.write_bytes(b'{"kind":"task","id":"')
    assert [r.id for r in store.iter_records()] == [rec.id]
    pack = (half.parent / ".pack.jsonl").read_bytes()
    assert half.stem.encode() not in pack


def test_a_folder_it_cannot_pack_still_reads(root, packing, monkeypatch):
    store = FileStore(root, "a")
    rec = Record.new("task", None, "arda")
    store.put_record(rec)

    def refuse(path, data):
        raise PermissionError(13, "read-only share")

    monkeypatch.setattr(store, "_replace", refuse)
    assert [r.id for r in store.iter_records()] == [rec.id]
    assert not (store.record_path(rec.id).parent / ".pack.jsonl").exists()


def test_a_store_that_writes_no_packs_still_reads_them(root, packing):
    recs = [Record.new("task", None, "arda") for _ in range(20)]
    reader = FileStore(root, "r", write_packs=False)
    assert not reader.with_actor("s")._write_packs
    for rec in recs:
        reader.put_record(rec)
    assert len(list(reader.iter_records())) == 20
    assert not list(root.glob("records/*/*/.pack.jsonl"))
    list(FileStore(root, "a").iter_records())
    assert sorted(r.id for r in reader.iter_records()) == sorted(r.id for r in recs)


def test_a_pack_has_one_record_per_line(root):
    store = FileStore(root, "a")
    # Folders are the id's last two hex digits and only folders with two or more records
    # get a pack: 40 records all landed alone about 1 run in 20, so use enough to share.
    recs = [Record.new("task", None, "arda") for _ in range(200)]
    for rec in recs:
        store.put_record(rec)
    list(store.iter_records())
    packs = list(root.glob("records/*/*/.pack.jsonl"))
    assert packs
    for pack in packs:
        lines = pack.read_bytes().split(b"\n")
        assert lines[-1] == b"" and all(lines[:-1])


def test_abandoned_claims_use_the_claims_already_listed(root, monkeypatch):
    from tik_manager5.engine import streams

    store = FileStore(root, "a")
    store.claim("s", 1, "tok", {"user": "arda"})
    claims = store.list_claims("s")

    def no_reread(stream_id):
        raise AssertionError("claims were read again")

    monkeypatch.setattr(store, "list_claims", no_reread)
    found = streams.abandoned_claims(store, "s", {2}, claims=claims)
    assert [c.number for c in found] == [1]


def test_a_claim_state_change_waits_longer_for_a_busy_file(root, monkeypatch):
    """TM5-24: with 50 artists on a NAS a claim file stayed busy past the usual 5 s;
    its record was already written, so promoting the claim keeps trying for longer."""
    from tik_manager5.store.fs import store as store_mod

    store = FileStore(root, "a")
    store.claim("s", 1, "tok", {"user": "arda"})
    store.claim("s", 2, "tok2", {"user": "arda"})
    budgets = []
    real = store_mod.atomic.replace

    def spy(src, dst, *, budget=5.0):
        budgets.append(budget)
        return real(src, dst, budget=budget)

    monkeypatch.setattr(store_mod.atomic, "replace", spy)
    store.promote_claim("s", 1, "tok", new_id())
    store.abandon_claim("s", 2, "tok2")
    assert budgets == [store_mod._CLAIM_BUDGET] * 2 and store_mod._CLAIM_BUDGET > 30
