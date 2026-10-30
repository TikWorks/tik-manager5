"""The per-machine transfer queue and auto-send (TM5-137, decision 0014): leased jobs that
survive the worker dying, backoff with jitter, auto-send latest, the status bar summary."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from tik_manager5.engine import Engine
from tik_manager5.localization import queue as queue_module
from tik_manager5.localization.db import LocalDB
from tik_manager5.localization.queue import (
    ACTIVE,
    MAX_ATTEMPTS,
    TransferQueue,
    backoff,
)

from .conftest import ARDA, FakeSceneHandler

SRC = Path(__file__).resolve().parents[2] / "src"


class Clock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def queue(tmp_path):
    return TransferQueue(LocalDB(tmp_path / "cache"), Clock())


def test_enqueue_never_queues_a_version_twice(queue):
    (first,) = queue.enqueue("p", "/root", "send", ["a"])
    again = queue.enqueue("p", "/root", "send", ["a", "b"])
    assert [j.id for j in again][0] == first.id and len(queue.jobs("p", ACTIVE)) == 2
    with pytest.raises(ValueError, match="unknown transfer"):
        queue.enqueue("p", "/root", "move", ["a"])


def test_a_lease_is_exclusive_and_a_lapsed_one_is_taken_over(queue):
    queue.enqueue("p", "/root", "send", ["a"])
    job = queue.lease("w1", "p", lease_seconds=10)
    assert job.state == "running" and job.attempts == 1
    assert queue.lease("w2", "p") is None
    assert queue.progress(job.id, "w1", 5, 10, lease_seconds=10)
    queue.clock.now += 11  # w1 died: its lease runs out
    taken = queue.lease("w2", "p", lease_seconds=10)
    assert taken.id == job.id and taken.attempts == 2
    # w1 wakes up: it no longer holds the job and cannot finish it.
    assert not queue.progress(job.id, "w1", 10)
    assert not queue.done(job.id, "w1")
    assert queue.done(job.id, "w2", "Sent v001 to the studio.")
    assert queue.job(job.id).state == "done"


def test_backoff_doubles_with_jitter_and_gives_up(queue):
    assert backoff(1, lambda: 1.0) == 5.0 and backoff(1, lambda: 0.0) == 2.5
    assert backoff(3, lambda: 1.0) == 20.0 and backoff(30, lambda: 1.0) == 600.0
    queue.enqueue("p", "/root", "send", ["a"])
    for attempt in range(1, MAX_ATTEMPTS + 1):
        job = queue.lease("w", "p")
        assert job is not None and job.attempts == attempt
        state = queue.failed(job.id, "w", "share dropped", rand=lambda: 1.0)
        if attempt < MAX_ATTEMPTS:
            assert state == "queued"
            assert queue.lease("w", "p") is None  # not due yet
            queue.clock.now = queue.job(job.id).next_try
    assert state == "failed" and queue.job(job.id).error == "share dropped"
    assert queue.retry([job.id]) == 1 and queue.job(job.id).attempts == 0


def test_release_cancel_and_prune(queue):
    queue.enqueue("p", "/root", "send", ["a", "b"])
    job = queue.lease("w", "p")
    queue.release(job.id, "w")
    assert queue.job(job.id).state == "queued" and queue.job(job.id).attempts == 0
    assert queue.cancel([job.id]) == 1
    assert queue.lease("w", "p").record_id == "b"
    assert queue.prune(keep=0) == 1


@pytest.fixture
def world(tmp_path):
    root = tmp_path / "project"
    root.mkdir()

    def make(folder=None):
        return Engine.open(
            root, ARDA, host="ARDA-PC", studio=None, local_files=folder or tmp_path / "cache"
        )

    arda = make()
    project = arda.create_project("Show")
    task = arda.create_task(project.id, "hero", ["Model"])
    (category,) = arda.children(task.id, "category")
    work = arda.create_work(category.id, "main", "maya")
    arda.new_work_version(work.id, FakeSceneHandler(content="at the studio"))
    arda.set_setting("localization", "policy", "required")
    return {"make": make, "arda": arda, "work": work, "root": root, "tmp": tmp_path}


def _temps(root: Path) -> list[Path]:
    return [p for p in root.rglob("*.tiksend")]


def test_queued_sends_run_and_finish(world):
    arda, work = world["arda"], world["work"]
    v2 = arda.new_work_version(work.id, FakeSceneHandler(content="two"))
    v3 = arda.new_work_version(work.id, FakeSceneHandler(content="three"))
    jobs = arda.queue_transfers("send", [v2.id, v3.id])
    assert [j.state for j in jobs] == ["queued", "queued"]
    seen = []
    results = arda.run_transfers(on_progress=lambda job, done, total: seen.append(job.id))
    assert [r["state"] for r in results] == ["done", "done"]
    assert results[0]["message"] == "Sent v002 to the studio."
    assert (world["root"] / v3.body["scene_path"]).read_text() == "three"
    assert {j.state for j in arda.transfer_jobs()} == {"done"}
    assert set(seen) == {j.id for j in jobs}
    assert arda.unsent_summary()["count"] == 0


def test_a_worker_pass_forgets_old_finished_jobs(world, monkeypatch):
    arda, work = world["arda"], world["work"]
    monkeypatch.setattr(queue_module, "KEEP_FINISHED", 1)
    v2 = arda.new_work_version(work.id, FakeSceneHandler(content="two"))
    v3 = arda.new_work_version(work.id, FakeSceneHandler(content="three"))
    arda.queue_transfers("send", [v2.id, v3.id])
    assert [r["state"] for r in arda.run_transfers()] == ["done", "done"]
    assert [j.record_id for j in arda.transfer_jobs()] == [v3.id]


def test_a_refusal_fails_at_once_with_its_sentence(world):
    arda, work = world["arda"], world["work"]
    v2 = arda.new_work_version(work.id, FakeSceneHandler(content="two"))
    (world["root"] / v2.body["scene_path"]).parent.mkdir(parents=True, exist_ok=True)
    (world["root"] / v2.body["scene_path"]).write_text("someone else's")
    arda.queue_transfers("send", [v2.id])
    (result,) = arda.run_transfers()
    assert result["state"] == "failed" and "different file" in result["message"]


def test_an_unreachable_studio_is_retried_later(world, monkeypatch):
    arda, work = world["arda"], world["work"]
    v2 = arda.new_work_version(work.id, FakeSceneHandler(content="two"))
    arda.queue_transfers("send", [v2.id])
    from tik_manager5.localization import send

    def offline(*_a, **_k):
        raise OSError("the network path was not found")

    monkeypatch.setattr(send, "copy_verified", offline)
    (result,) = arda.run_transfers()
    assert result["state"] == "queued" and "could not reach the studio" in result["message"]
    assert arda.run_transfers() == []  # backing off
    monkeypatch.undo()
    clock = Clock(time.time() + 3600)
    arda.local.queue_clock = clock
    (result,) = arda.run_transfers()
    assert result["state"] == "done"


def test_a_budget_gives_the_job_back_and_removes_its_temp(world, monkeypatch):
    from tik_manager5.localization import send

    arda, work = world["arda"], world["work"]
    v2 = arda.new_work_version(work.id, FakeSceneHandler(content="x" * 5000))
    arda.queue_transfers("send", [v2.id])
    monkeypatch.setattr(send, "_CHUNK", 1000)
    (result,) = arda.run_transfers(stop=lambda: bool(_temps(world["root"])))
    assert result["state"] == "queued"
    assert not _temps(world["root"])
    (job,) = arda.transfer_jobs()
    assert job.state == "queued" and job.attempts == 0
    assert not (world["root"] / v2.body["scene_path"]).exists()


_DYING_WORKER = """
import sys, time
sys.path.insert(0, {src!r})
from tik_manager5.engine import Engine, Principal
from tik_manager5.localization import send

send._CHUNK = 4096
real = send._copy_file

def slow(src, dst, progress=None):
    def step(count):
        time.sleep(0.05)
        if progress is not None:
            progress(count)
    real(src, dst, step)

send._copy_file = slow
engine = Engine.open({root!r}, Principal("arda", "Arda", "user"), host="ARDA-PC",
                     studio=None, local_files={cache!r})
engine.run_transfers(lease_seconds=2.0)
"""


def test_a_worker_killed_mid_send_is_resumed_without_a_partial_file(world):
    """The M7 test: a worker dies mid-copy; another resumes the job with no duplicate and
    no partial file left at the studio."""
    arda, work, root = world["arda"], world["work"], world["root"]
    content = "y" * 400_000
    v2 = arda.new_work_version(work.id, FakeSceneHandler(content=content))
    (job,) = arda.queue_transfers("send", [v2.id])
    script = world["tmp"] / "worker.py"
    script.write_text(
        textwrap.dedent(
            _DYING_WORKER.format(src=str(SRC), root=str(root), cache=str(world["tmp"] / "cache"))
        )
    )
    proc = subprocess.Popen([sys.executable, str(script)])
    try:
        deadline = time.time() + 60
        while time.time() < deadline:
            temps = _temps(root)
            if temps and temps[0].stat().st_size > 8192:
                break
            assert proc.poll() is None, "the worker finished before it could be killed"
            time.sleep(0.05)
        else:
            pytest.fail("the worker never started copying")
    finally:
        proc.kill()
        proc.wait()
    held = arda.local.queue().job(job.id)
    assert held.state == "running" and held.temps
    target = root / v2.body["scene_path"]
    assert not target.exists()  # the partial copy is only ever a hidden temp
    # Too early: the dead worker's lease still stands.
    assert arda.run_transfers() == []
    arda.local.queue_clock = Clock(time.time() + 10)
    (result,) = arda.run_transfers()
    assert result["state"] == "done"
    assert target.read_text() == content
    assert not _temps(root)
    arda.refresh()
    assert len(arda.index.annotations(v2.id, "storage")) == 1
    assert arda.local.queue().job(job.id).attempts == 2


def test_two_workers_never_send_one_version_twice(world):
    arda, work = world["arda"], world["work"]
    versions = [arda.new_work_version(work.id, FakeSceneHandler(content=f"v{i}")) for i in range(6)]
    arda.queue_transfers("send", [v.id for v in versions])
    other = world["make"]()
    results: list[list[dict]] = [[], []]

    def work_queue(engine, out):
        out.extend(engine.run_transfers())

    threads = [
        threading.Thread(target=work_queue, args=(engine, out))
        for engine, out in zip((arda, other), results)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    done = [r["job"] for out in results for r in out if r["state"] == "done"]
    assert sorted(done) == sorted({j.id for j in arda.transfer_jobs()})
    arda.refresh()
    for version in versions:
        assert len(arda.index.annotations(version.id, "storage")) == 1


def test_auto_send_latest_queues_each_save(world):
    arda, work = world["arda"], world["work"]
    arda.set_setting("localization", "auto_send_latest", True)
    v2 = arda.new_work_version(work.id, FakeSceneHandler(content="two"))
    (job,) = arda.transfer_jobs()
    assert job.record_id == v2.id and job.kind == "send"
    arda.run_transfers()
    assert arda.locate(v2.id).where == "origin"


def test_queue_unsent_latest_only(world):
    arda, work = world["arda"], world["work"]
    arda.new_work_version(work.id, FakeSceneHandler(content="two"))
    v3 = arda.new_work_version(work.id, FakeSceneHandler(content="three"))
    assert [j.record_id for j in arda.queue_unsent(latest_only=True)] == [v3.id]
    assert len(arda.queue_unsent()) == 2


def test_the_status_bar_summary_warns_before_max_unsent_days(world, monkeypatch):
    arda, work = world["arda"], world["work"]
    assert arda.unsent_summary()["level"] == "none"
    arda.new_work_version(work.id, FakeSceneHandler(content="two" * 100))
    summary = arda.unsent_summary()
    assert summary["count"] == 1 and summary["size"] == 300 and summary["level"] == "ok"
    arda.set_setting("localization", "max_unsent_days", 3)
    from tik_manager5.localization import locate

    real = locate.datetime

    class Later(real):
        @classmethod
        def now(cls, tz=None):
            return real.now(tz) + __import__("datetime").timedelta(days=2.5)

    monkeypatch.setattr(locate, "datetime", Later)
    summary = arda.unsent_summary()
    assert summary["level"] == "approaching" and summary["oldest_days"] >= 2.5
    overview = arda.local.overview()
    assert overview["summary"]["count"] == 1 and overview["jobs"]["pending"] == 0


def test_an_old_jobs_table_gets_the_temps_column(tmp_path):
    import sqlite3

    folder = tmp_path / "cache"
    (folder / ".tik-local").mkdir(parents=True)
    conn = sqlite3.connect(str(folder / ".tik-local" / "local.sqlite"))
    conn.execute(
        "CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, "
        "project_root TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL, record_id TEXT NOT NULL, "
        "state TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0, "
        "next_try REAL NOT NULL DEFAULT 0, lease_owner TEXT, lease_until REAL, "
        "bytes_done INTEGER NOT NULL DEFAULT 0, bytes_total INTEGER NOT NULL DEFAULT 0, "
        "error TEXT NOT NULL DEFAULT '', created REAL NOT NULL)"
    )
    conn.commit()
    conn.close()
    queue = TransferQueue(LocalDB(folder))
    (job,) = queue.enqueue("p", "/r", "send", ["a"])
    assert job.temps == []
    assert os.path.exists(folder / ".tik-local" / "local.sqlite")


def test_local_cache_transport(world):
    """The plugins' Transport (decision 0014): ingestors read local copies and pull what is
    missing; a local write of an unsent version is queued with Auto-send latest."""
    from tik_manager5.localization.transport import LocalCacheTransport
    from tik_manager5.plugins import FilesystemTransport, Transport

    from .test_publishing import _extract

    arda, work, root = world["arda"], world["work"], world["root"]
    arda.set_setting("localization", "publish_staging", "direct")
    (v1,) = arda.index.records("work_version")
    published = arda.publish(v1.id, _extract({"model": ("model.abc", b"abc")}), "model")
    transport = LocalCacheTransport(arda)
    assert isinstance(transport, Transport) and not transport.is_locked(root)
    element = root / published.body["elements"][0]["path"]
    local = transport.ensure_local(element)
    assert local != element and local.read_bytes() == b"abc"
    assert local.is_relative_to(arda.local_area().root)
    assert transport.ensure_local(local) == local
    outside = world["tmp"] / "elsewhere.abc"
    assert transport.ensure_local(outside) == outside
    # After a write: nothing without Auto-send latest; then queued once.
    v2 = arda.new_work_version(work.id, FakeSceneHandler(content="two"))
    scene = arda.local_area().path(v2.body["scene_path"])
    transport.after_write([scene])
    assert arda.transfer_jobs() == []
    arda.set_setting("localization", "auto_send_latest", True)
    transport.after_write([scene, arda.local_area().root / ".staging" / "x.abc"])
    assert [j.record_id for j in arda.transfer_jobs()] == [v2.id]
    assert FilesystemTransport().ensure_local(element) == element


def test_auto_send_latest_queues_copied_in_and_continued_versions(world):
    arda, work = world["arda"], world["work"]
    arda.set_setting("localization", "auto_send_latest", True)
    source = world["tmp"] / "brief.txt"
    source.write_text("brief")
    (category,) = arda.children(arda.get(work.parent_id).parent_id, "category")
    _work, copied, _ = arda.create_work_from_file(category.id, "brief", source)
    continued = arda.continue_from(copied.id, "again")
    assert copied.body["storage"] == continued.body["storage"] == "local"
    queued = {(j.record_id, j.kind) for j in arda.transfer_jobs(("queued",))}
    assert queued == {(copied.id, "send"), (continued.id, "send")}
