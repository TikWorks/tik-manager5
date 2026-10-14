from __future__ import annotations

import time

import pytest

from tests.cache.helpers import annotate, make
from tik_manager5.cache import LocalCache
from tik_manager5.store.memory import MemoryStore

SHOTS = 200
TASKS_PER_SHOT = 4
WORKS_PER_TASK = 2
WORK_VERSIONS_PER_WORK = 10
PUBLISH_VERSIONS_PER_SHOT = 3
BUDGET_S = 0.020


def _build(store: MemoryStore):
    project = make(store, "project", None, {"name": "Big", "settings": {}})
    seq = make(store, "subproject", project.id, {"name": "sq010", "subproject_type": "sequence"})
    sample_works = []
    for s in range(SHOTS):
        shot = make(store, "subproject", seq.id, {"name": f"sh{s:04d}", "subproject_type": "shot"})
        publish_versions = []
        for t in range(TASKS_PER_SHOT):
            task = make(store, "task", shot.id, {"name": f"task{t}"})
            category = make(store, "category", task.id, {"name": "Animation"})
            for w in range(WORKS_PER_TASK):
                name = f"task{t}_Animation_w{w}"
                work = make(store, "work", category.id, {"name": name, "dcc": "maya"})
                if s % 50 == 0:
                    sample_works.append(work)
                for n in range(1, WORK_VERSIONS_PER_WORK + 1):
                    make(
                        store,
                        "work_version",
                        work.id,
                        {"number": n, "inputs": [p.id for p in publish_versions[-1:]]},
                    )
                if t == 0 and w == 0:
                    publish = make(store, "publish", work.id, {"name": name})
                    for n in range(1, PUBLISH_VERSIONS_PER_SHOT + 1):
                        publish_versions.append(
                            make(store, "publish_version", publish.id, {"number": n, "inputs": []})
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


def _best(fn, *args, runs=3):
    """Time a read-only query by its fastest run, so one slow tick on a shared CI runner
    does not fail the budget."""
    timings = [_timed(fn, *args) for _ in range(runs)]
    return timings[0][0], min(t for _, t in timings)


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

    shots, t = _best(cache.children, seq.id, "subproject")
    assert len(shots) == SHOTS - SHOTS // 10  # tombstoned shots are hidden
    assert t < BUDGET_S, f"children() took {t * 1000:.1f} ms"

    for work in sample_works:
        work_versions, t = _best(cache.work_versions, work.id)
        numbers = [v.body["number"] for v in work_versions]
        assert numbers == list(range(1, WORK_VERSIONS_PER_WORK + 1))
        assert t < BUDGET_S, f"work_versions() took {t * 1000:.1f} ms"
        latest, t = _best(cache.latest_work_version, work.id)
        assert latest.body["number"] == WORK_VERSIONS_PER_WORK
        assert t < BUDGET_S

    category_children, t = _best(cache.children, sample_works[0].parent_id)
    assert t < BUDGET_S and len(category_children) >= WORKS_PER_TASK
    found, t = _best(cache.search, "shot 1", ["subproject"])
    assert found and t < 0.2

    # Incremental catch-up after the rebuild only reads what is new.
    make(store, "work_version", sample_works[0].id, {"number": 11, "inputs": []})
    summary, t = _timed(cache.refresh)
    assert (summary.events, summary.new_records) == (1, 1)
    assert t < 1.0
