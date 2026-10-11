"""Six processes, six principals, one work: 60 new work versions with no lost or doubled
numbers, and six first publishes at once that make one publish."""

from __future__ import annotations

import multiprocessing
from pathlib import Path

import pytest

from tik_manager5.engine import Engine, Principal
from tik_manager5.engine.work_versions import latest_pointer
from tik_manager5.store.port import ClaimState

from .scenario import FakeSceneHandler, extractor

WORKERS = 6
SAVES = 10


def _artist(root: str, index: int, work_id: str, start, results) -> None:
    principal = Principal(f"artist{index}")
    engine = Engine.open(root, principal, host=f"ws{index}")
    handler = FakeSceneHandler(content=f"artist{index}")
    start.wait()
    for _ in range(SAVES):
        record = engine.new_work_version(work_id, handler)
        results.put((record.id, record.body["number"], principal.id))


def _publisher(root: str, index: int, work_version_id: str, start, results) -> None:
    engine = Engine.open(root, Principal(f"artist{index}"), host=f"ws{index}")
    start.wait()
    record = engine.publish(work_version_id, extractor({"geo": (f"geo{index}.abc", b"abc")}), "geo")
    results.put((record.parent_id, record.body["number"]))


def _work(engine: Engine):
    project = engine.create_project("Demo")
    task = engine.create_task(project.id, "anim", ["Animation"])
    (category,) = engine.children(task.id, "category")
    return engine.create_work(category.id, "main", "maya")


@pytest.mark.slow
def test_six_processes_first_publish_one_publish(tmp_path):
    """Nobody has published the work yet; six machines publish it at once."""
    root = tmp_path / "proj"
    setup = Engine.open(root, Principal("lead"), host="ws0")
    work = _work(setup)
    work_version = setup.new_work_version(work.id, FakeSceneHandler())
    assert setup.publish_of(work.id) is None

    ctx = multiprocessing.get_context("spawn")
    start = ctx.Event()
    results = ctx.Queue()
    procs = [
        ctx.Process(target=_publisher, args=(str(root), i, work_version.id, start, results))
        for i in range(WORKERS)
    ]
    for p in procs:
        p.start()
    start.set()
    got = [results.get(timeout=180) for _ in range(WORKERS)]
    for p in procs:
        p.join(timeout=60)
    assert [p.exitcode for p in procs] == [0] * WORKERS

    checker = Engine.open(root, Principal("checker"), host="qc")
    publishes = list(checker.store.iter_records("publish"))
    assert len(publishes) == 1
    (publish,) = publishes
    assert publish.parent_id == work.id and checker.publish_of(work.id).id == publish.id
    assert {publish_id for publish_id, _ in got} == {publish.id}
    assert sorted(n for _, n in got) == list(range(1, WORKERS + 1))
    publish_versions = checker.index.publish_versions(publish.id)
    assert [pv.body["number"] for pv in publish_versions] == list(range(1, WORKERS + 1))
    assert checker.resolve(publish.id).id == publish_versions[-1].id
    for pv in publish_versions:
        assert checker.verify_publish_version(pv.id) == []


@pytest.mark.slow
def test_six_processes_new_work_versions_one_work(tmp_path):
    root = tmp_path / "proj"
    setup = Engine.open(root, Principal("lead"), host="ws0")
    work = _work(setup)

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
    work_versions = checker.index.work_versions(work.id)
    assert [v.body["number"] for v in work_versions] == list(range(1, total + 1))
    assert {v.id for v in work_versions} == {rid for rid, _, _ in got}
    by_author: dict[str, int] = {}
    for v in work_versions:
        by_author[v.body["author"]] = by_author.get(v.body["author"], 0) + 1
        scene = Path(root, v.body["scene_path"])
        assert scene.is_file()
        assert scene.read_text().startswith(v.body["author"])
    assert by_author == {f"artist{i}": SAVES for i in range(WORKERS)}

    claims = checker.store.list_claims(work.id)
    assert [c.number for c in claims] == list(range(1, total + 1))
    assert all(c.state == ClaimState.RECORDED and not c.conflicted for c in claims)
    assert {c.number: c.record_id for c in claims} == {
        v.body["number"]: v.id for v in work_versions
    }
    pointer = checker.store.read_pointer(latest_pointer(work.id))
    assert pointer.value == work_versions[-1].id
    assert checker.latest_work_version(work.id).id == work_versions[-1].id
    assert checker.abandoned_claims(work.id) == []
