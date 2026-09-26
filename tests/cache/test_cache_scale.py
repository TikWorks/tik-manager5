from __future__ import annotations

import time

import pytest

from tests.cache.helpers import annotate, make
from tik.cache import LocalCache
from tik.store.memory import MemoryStore

SHOTS = 200
TASKS_PER_SHOT = 4
WORKS_PER_TASK = 2
VERSIONS_PER_WORK = 10
PUBLISHES_PER_SHOT = 3
BUDGET_S = 0.020


def _build(store: MemoryStore):
    project = make(store, "project", None, {"name": "Big", "settings": {}})
    seq = make(store, "folder", project.id, {"name": "sq010", "folder_type": "sequence"})
    sample_works = []
    for s in range(SHOTS):
        shot = make(store, "folder", seq.id, {"name": f"sh{s:04d}", "folder_type": "shot"})
        publishes = []
        for t in range(TASKS_PER_SHOT):
            task = make(store, "task", shot.id, {"name": f"task{t}", "step": "animation"})
            for w in range(WORKS_PER_TASK):
                work = make(store, "work", task.id, {"name": f"w{w}", "dcc": "maya"})
                if s % 50 == 0:
                    sample_works.append(work)
                for n in range(1, VERSIONS_PER_WORK + 1):
                    make(
                        store,
                        "version",
                        work.id,
                        {"number": n, "inputs": [p.id for p in publishes[-1:]]},
                    )
            if t == 0:
                product = make(store, "product", task.id, {"name": "anim", "product_type": "abc"})
                for n in range(1, PUBLISHES_PER_SHOT + 1):
                    publishes.append(
                        make(store, "publish", product.id, {"number": n, "inputs": []})
                    )
        annotate(store, shot, "status", "wip")
        if s % 2 == 0:
            annotate(store, shot, "label", f"Shot {s}")
        if s % 10 == 0:
            annotate(store, shot, "deleted", True)
    return project, seq, sample_works


def _timed(fn, *args):
    start = time.perf_counter()
    result = fn(*args)
    return result, time.perf_counter() - start


@pytest.mark.slow
def test_twenty_thousand_records(tmp_path):
    store = MemoryStore("arda@ws1")
    project, seq, sample_works = _build(store)
    total = sum(1 for _ in store.iter_records())
    assert total > 19_000

    cache = LocalCache(tmp_path / "big.sqlite", store)
    summary, rebuild_s = _timed(cache.rebuild)
    assert summary.new_records == total
    assert rebuild_s < 20, f"rebuild took {rebuild_s:.1f}s"

    shots, t = _timed(cache.children, seq.id, "folder")
    assert len(shots) == SHOTS - SHOTS // 10  # tombstoned shots are hidden
    assert t < BUDGET_S, f"children() took {t * 1000:.1f} ms"

    for work in sample_works:
        versions, t = _timed(cache.versions, work.id)
        assert [v.body["number"] for v in versions] == list(range(1, VERSIONS_PER_WORK + 1))
        assert t < BUDGET_S, f"versions() took {t * 1000:.1f} ms"
        latest, t = _timed(cache.latest_version, work.id)
        assert latest.body["number"] == VERSIONS_PER_WORK
        assert t < BUDGET_S

    task_children, t = _timed(cache.children, sample_works[0].parent_id)
    assert t < BUDGET_S and len(task_children) >= WORKS_PER_TASK
    found, t = _timed(cache.search, "shot 1", ["folder"])
    assert found and t < 0.2

    # Incremental catch-up after the rebuild only reads what is new.
    make(store, "version", sample_works[0].id, {"number": 11, "inputs": []})
    step, t = _timed(cache.refresh)
    assert (step.events, step.new_records) == (1, 1)
    assert t < 1.0
