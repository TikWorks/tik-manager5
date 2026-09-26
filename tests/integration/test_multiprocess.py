"""Six processes, six principals, one work: 60 version ups with no lost or doubled numbers."""

from __future__ import annotations

import multiprocessing
from pathlib import Path

import pytest

from tik.engine import Engine, Principal
from tik.engine.versions import latest_pointer
from tik.store.port import ClaimState

from .scenario import FakeSceneHandler

WORKERS = 6
SAVES = 10


def _artist(root: str, index: int, work_id: str, start, results) -> None:
    principal = Principal(f"artist{index}")
    engine = Engine.open(root, principal, host=f"ws{index}")
    handler = FakeSceneHandler(content=f"artist{index}")
    start.wait()
    for _ in range(SAVES):
        record = engine.version_up(work_id, handler)
        results.put((record.id, record.body["number"], principal.id))


@pytest.mark.slow
def test_six_processes_version_up_one_work(tmp_path):
    root = tmp_path / "proj"
    setup = Engine.open(root, Principal("lead"), host="ws0")
    project = setup.create_project("Demo")
    task = setup.create_task(project.id, "anim", "animation")
    work = setup.create_work(task.id, "main", "maya")

    ctx = multiprocessing.get_context("spawn")
    start = ctx.Event()
    results = ctx.Queue()
    procs = [
        ctx.Process(target=_artist, args=(str(root), i, work.id, start, results))
        for i in range(WORKERS)
    ]
    for p in procs:
        p.start()
    start.set()
    got = [results.get(timeout=180) for _ in range(WORKERS * SAVES)]
    for p in procs:
        p.join(timeout=60)
    assert [p.exitcode for p in procs] == [0] * WORKERS

    total = WORKERS * SAVES
    assert sorted(n for _, n, _ in got) == list(range(1, total + 1))

    checker = Engine.open(root, Principal("checker"), host="qc")
    versions = checker.index.versions(work.id)
    assert [v.body["number"] for v in versions] == list(range(1, total + 1))
    assert {v.id for v in versions} == {rid for rid, _, _ in got}
    by_author: dict[str, int] = {}
    for v in versions:
        by_author[v.body["author"]] = by_author.get(v.body["author"], 0) + 1
        scene = Path(root, v.body["scene_path"])
        assert scene.is_file()
        assert scene.read_text().startswith(v.body["author"])
    assert by_author == {f"artist{i}": SAVES for i in range(WORKERS)}

    claims = checker.store.list_claims(work.id)
    assert [c.number for c in claims] == list(range(1, total + 1))
    assert all(c.state == ClaimState.RECORDED and not c.conflicted for c in claims)
    assert {c.number: c.record_id for c in claims} == {v.body["number"]: v.id for v in versions}
    pointer = checker.store.read_pointer(latest_pointer(work.id))
    assert pointer.value == versions[-1].id
    assert checker.latest_version(work.id).id == versions[-1].id
    assert checker.abandoned_claims(work.id) == []
