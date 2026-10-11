"""Several processes saving into one stream on one folder: no lost or doubled numbers."""

import multiprocessing
import os
import secrets

import pytest

from tik_manager5.core.errors import ClaimCollision
from tik_manager5.core.ids import new_id
from tik_manager5.core.records import Record
from tik_manager5.store.fs import FileStore
from tik_manager5.store.port import ClaimState

WORKERS = 8
SAVES = 25


def _saver(root: str, actor: str, stream_id: str, start, hardlinks: bool) -> None:
    store = FileStore(root, actor, hardlinks=hardlinks)
    start.wait()
    for _ in range(SAVES):
        token = secrets.token_hex(8)
        while True:
            number = store.highest_claimed(stream_id) + 1
            try:
                store.claim(stream_id, number, token, {"user": actor})
                break
            except ClaimCollision:
                continue
        record = Record.new(
            "work_version", stream_id, actor, {"number": number, "author": actor}, id=new_id()
        )
        store.put_record(record)
        store.promote_claim(stream_id, number, token, record.id)
        store.append_event("record.created", record.id, {"kind": "work_version"})


@pytest.mark.slow
@pytest.mark.parametrize("hardlinks", [True, False], ids=["link", "o_excl"])
def test_parallel_saves(tmp_path, hardlinks):
    root = str(tmp_path / ".tik")
    stream_id = new_id()
    ctx = multiprocessing.get_context("spawn")
    start = ctx.Event()
    procs = [
        ctx.Process(target=_saver, args=(root, f"actor{i}", stream_id, start, hardlinks))
        for i in range(WORKERS)
    ]
    for p in procs:
        p.start()
    start.set()
    for p in procs:
        p.join(timeout=120)
    assert all(p.exitcode == 0 for p in procs), [p.exitcode for p in procs]

    store = FileStore(root, "checker")
    total = WORKERS * SAVES
    claims = store.list_claims(stream_id)
    assert [c.number for c in claims] == list(range(1, total + 1))
    assert not any(c.conflicted for c in claims)
    assert all(c.state == ClaimState.RECORDED for c in claims)

    records = list(store.iter_records("work_version"))
    assert len(records) == total
    by_id = {r.id: r for r in records}
    assert sorted(r.body["number"] for r in records) == list(range(1, total + 1))
    for c in claims:
        assert by_id[c.record_id].body["number"] == c.number

    events = store.read_events()
    per_actor: dict[str, list[int]] = {}
    for e in events:
        per_actor.setdefault(e.actor, []).append(e.seq)
    assert per_actor == {f"actor{i}": list(range(1, SAVES + 1)) for i in range(WORKERS)}
    assert {e.record_id for e in events} == set(by_id)

    # Nothing but the published files is left behind.
    leftovers = [
        name
        for _, _, files in os.walk(root)
        for name in files
        if name.endswith(".tmp") or name.endswith(".lock")
    ]
    assert leftovers == []


@pytest.mark.slow
def test_parallel_pointer_swaps(tmp_path):
    """Contending compare-and-swaps: every successful swap is seen, none is lost."""
    root = str(tmp_path / ".tik")
    ctx = multiprocessing.get_context("spawn")
    start = ctx.Event()
    procs = [ctx.Process(target=_swapper, args=(root, f"p{i}", start)) for i in range(4)]
    for p in procs:
        p.start()
    start.set()
    for p in procs:
        p.join(timeout=120)
    assert all(p.exitcode == 0 for p in procs)
    pointer = FileStore(root, "checker").read_pointer("live/counter")
    assert pointer is not None and int(pointer.value) == 4 * 20


def _swapper(root: str, actor: str, start) -> None:
    from tik_manager5.core.errors import PointerConflict

    store = FileStore(root, actor)
    start.wait()
    done = 0
    while done < 20:
        current = store.read_pointer("live/counter")
        value = int(current.value) if current else 0
        try:
            store.swap_pointer(
                "live/counter", str(value + 1), current.revision if current else None
            )
        except PointerConflict:
            continue
        done += 1
