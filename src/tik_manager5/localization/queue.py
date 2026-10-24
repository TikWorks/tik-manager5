"""The per-machine transfer queue (decision 0014, TM5-137): sends and pulls that survive
closing the application that asked for them.

Jobs live in the ``jobs`` table of ``<Local Cache Folder>/.tik-local/local.sqlite``, beside
the files they move. Any process on this machine (the hub's sidecar, a DCC bridge, ``tik
local run``) works the queue the same way:

1. **lease** a job in one ``BEGIN IMMEDIATE`` transaction: a queued job whose time has
   come, or a running job whose lease ran out (its worker died); the lease names this
   worker and runs for ``LEASE_SECONDS``;
2. remove the partial temps a dead worker left for that job (each temp a copy starts is
   remembered on the job), then run it: ``send`` is ``send_version``, ``pull`` is Make
   Available Locally; progress renews the lease;
3. mark it **done**, or **failed**: a problem that may pass (the share dropped) is retried
   with bounded exponential backoff and jitter; a refusal (the studio holds a different
   file, the version was marked lost) fails at once with its sentence.

A job is never run twice at once, and a send is idempotent anyway (a resend after a crash
only writes the annotation). Times here are this machine's clock only, for leases and
backoff; nothing is ordered across machines by them.
"""

from __future__ import annotations

import json
import os
import random
import secrets
import socket
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tik_manager5.core.errors import TikError
from tik_manager5.localization.db import LocalDB

if TYPE_CHECKING:
    from tik_manager5.engine import Engine

__all__ = [
    "ACTIVE",
    "KINDS",
    "LEASE_SECONDS",
    "MAX_ATTEMPTS",
    "Job",
    "TransferQueue",
    "backoff",
    "run_jobs",
    "worker_name",
]

KINDS = ("send", "pull")
#: A job in one of these is still to be done (``running`` with a lapsed lease is resumed).
ACTIVE = ("queued", "running")
LEASE_SECONDS = 60.0
MAX_ATTEMPTS = 6
BACKOFF_BASE = 5.0
BACKOFF_CAP = 600.0
#: How often progress is written to the DB (seconds); each write renews the lease.
PROGRESS_EVERY = 0.5
#: Finished (done or cancelled) jobs kept after each worker pass; older ones are forgotten.
KEEP_FINISHED = 200


def backoff(attempts: int, rand: Callable[[], float] = random.random) -> float:
    """Seconds to wait before attempt ``attempts + 1``: 5 s doubling to at most 10 min,
    with jitter (between half and all of it) so several machines do not retry together."""
    base = min(BACKOFF_CAP, BACKOFF_BASE * (2 ** max(0, attempts - 1)))
    return base * (0.5 + rand() / 2)


def worker_name() -> str:
    """This process as a lease owner: ``host:pid:token``."""
    return f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(3)}"


@dataclass
class Job:
    id: int
    project_id: str
    project_root: str
    kind: str
    record_id: str
    state: str
    attempts: int
    next_try: float
    lease_owner: str | None
    lease_until: float | None
    bytes_done: int
    bytes_total: int
    error: str
    created: float
    temps: list[str] = field(default_factory=list)

    @classmethod
    def from_row(cls, row: Any) -> Job:
        data = dict(row)
        raw = data.pop("temps", "") or ""
        try:
            temps = [str(t) for t in json.loads(raw)] if raw else []
        except ValueError:
            temps = []
        return cls(**data, temps=temps)

    def to_dict(self) -> dict[str, Any]:
        out = dict(self.__dict__)
        out.pop("temps")
        out.pop("lease_owner")
        return out


class TransferQueue:
    """The jobs table of one Local Cache Folder. ``clock`` is this machine's time (a test
    can move it)."""

    def __init__(self, db: LocalDB, clock: Callable[[], float] = time.time):
        self.db = db
        self.clock = clock

    # -- adding ----------------------------------------------------------------------------
    def enqueue(
        self, project_id: str, project_root: str, kind: str, record_ids: Iterable[str]
    ) -> list[Job]:
        """Queue ``kind`` for each version; one already queued or running is returned as
        it is, never queued twice. A failed or finished one is queued again."""
        if kind not in KINDS:
            raise ValueError(f"unknown transfer {kind!r}; expected one of {', '.join(KINDS)}")
        now = self.clock()
        ids = []
        with self.db.connect(write=True) as conn:
            for record_id in record_ids:
                row = conn.execute(
                    "SELECT id FROM jobs WHERE project_id=? AND kind=? AND record_id=? AND "
                    "state IN ('queued','running')",
                    (project_id, kind, record_id),
                ).fetchone()
                if row is not None:
                    ids.append(int(row[0]))
                    continue
                cursor = conn.execute(
                    "INSERT INTO jobs (project_id, project_root, kind, record_id, state, "
                    "next_try, created) VALUES (?,?,?,?, 'queued', ?, ?)",
                    (project_id, str(project_root), kind, record_id, now, now),
                )
                ids.append(int(cursor.lastrowid))
        return [j for j in (self.job(i) for i in ids) if j is not None]

    # -- reading ---------------------------------------------------------------------------
    def job(self, job_id: int) -> Job | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return Job.from_row(row) if row else None

    def jobs(self, project_id: str | None = None, states: Iterable[str] | None = None) -> list[Job]:
        """Jobs, oldest first (by id: the order they were queued on this machine)."""
        sql, args = "SELECT * FROM jobs WHERE 1=1", []
        if project_id is not None:
            sql += " AND project_id=?"
            args.append(project_id)
        wanted = list(states or [])
        if wanted:
            sql += f" AND state IN ({','.join('?' * len(wanted))})"
            args.extend(wanted)
        with self.db.connect() as conn:
            rows = conn.execute(sql + " ORDER BY id", args).fetchall()
        return [Job.from_row(r) for r in rows]

    # -- working ---------------------------------------------------------------------------
    def lease(
        self, owner: str, project_id: str | None = None, lease_seconds: float = LEASE_SECONDS
    ) -> Job | None:
        """Take the next job that is due: queued and past its ``next_try``, or running
        under a lease that ran out. None when nothing is due."""
        now = self.clock()
        sql = (
            "SELECT * FROM jobs WHERE ((state='queued' AND next_try<=?) OR "
            "(state='running' AND (lease_until IS NULL OR lease_until<?)))"
        )
        args: list[Any] = [now, now]
        if project_id is not None:
            sql += " AND project_id=?"
            args.append(project_id)
        with self.db.connect(write=True) as conn:
            row = conn.execute(sql + " ORDER BY next_try, id LIMIT 1", args).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE jobs SET state='running', lease_owner=?, lease_until=?, "
                "attempts=attempts+1, bytes_done=0 WHERE id=?",
                (owner, now + lease_seconds, row["id"]),
            )
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (row["id"],)).fetchone()
        return Job.from_row(row)

    def _owned(self, conn: Any, job_id: int, owner: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM jobs WHERE id=? AND state='running' AND lease_owner=?",
            (job_id, owner),
        ).fetchone()
        return row is not None

    def progress(
        self,
        job_id: int,
        owner: str,
        bytes_done: int,
        bytes_total: int | None = None,
        lease_seconds: float = LEASE_SECONDS,
    ) -> bool:
        """Record progress and renew the lease. False when this worker no longer holds
        the job (its lease ran out and another took it, or it was cancelled)."""
        with self.db.connect(write=True) as conn:
            if not self._owned(conn, job_id, owner):
                return False
            conn.execute(
                "UPDATE jobs SET bytes_done=?, bytes_total=COALESCE(?, bytes_total), "
                "lease_until=? WHERE id=?",
                (int(bytes_done), bytes_total, self.clock() + lease_seconds, job_id),
            )
        return True

    def add_temp(self, job_id: int, owner: str, path: str | os.PathLike[str]) -> None:
        """Remember a temp this job's copy started, so a resumed job can remove it."""
        with self.db.connect(write=True) as conn:
            row = conn.execute("SELECT temps FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                return
            temps = json.loads(row[0]) if row[0] else []
            temps.append(str(path))
            conn.execute("UPDATE jobs SET temps=? WHERE id=?", (json.dumps(temps), job_id))

    def clear_temps(self, job_id: int) -> None:
        with self.db.connect(write=True) as conn:
            conn.execute("UPDATE jobs SET temps='' WHERE id=?", (job_id,))

    def done(self, job_id: int, owner: str, message: str = "") -> bool:
        with self.db.connect(write=True) as conn:
            if not self._owned(conn, job_id, owner):
                return False
            conn.execute(
                "UPDATE jobs SET state='done', lease_owner=NULL, lease_until=NULL, "
                "bytes_done=bytes_total, error=?, temps='' WHERE id=?",
                (message, job_id),
            )
        return True

    def failed(
        self,
        job_id: int,
        owner: str,
        error: str,
        *,
        retry: bool = True,
        rand: Callable[[], float] = random.random,
    ) -> str:
        """A failed attempt: queued again after a backoff while ``retry`` and attempts are
        left, else ``failed`` for good. Returns the job's new state."""
        with self.db.connect(write=True) as conn:
            if not self._owned(conn, job_id, owner):
                return "lost_lease"
            attempts = conn.execute("SELECT attempts FROM jobs WHERE id=?", (job_id,)).fetchone()[0]
            state = "queued" if retry and attempts < MAX_ATTEMPTS else "failed"
            next_try = self.clock() + backoff(attempts, rand) if state == "queued" else 0
            conn.execute(
                "UPDATE jobs SET state=?, next_try=?, error=?, lease_owner=NULL, "
                "lease_until=NULL WHERE id=?",
                (state, next_try, error, job_id),
            )
        return state

    def release(self, job_id: int, owner: str) -> None:
        """Give a job back untried (the worker is stopping): queued, the attempt not
        counted."""
        with self.db.connect(write=True) as conn:
            if self._owned(conn, job_id, owner):
                conn.execute(
                    "UPDATE jobs SET state='queued', attempts=MAX(0, attempts-1), "
                    "lease_owner=NULL, lease_until=NULL, next_try=? WHERE id=?",
                    (self.clock(), job_id),
                )

    def retry(self, job_ids: Iterable[int]) -> int:
        """Queue failed or cancelled jobs again now, with their attempts reset."""
        ids = list(job_ids)
        with self.db.connect(write=True) as conn:
            count = 0
            for job_id in ids:
                count += conn.execute(
                    "UPDATE jobs SET state='queued', attempts=0, next_try=?, error='' "
                    "WHERE id=? AND state IN ('failed','cancelled')",
                    (self.clock(), job_id),
                ).rowcount
        return count

    def cancel(self, job_ids: Iterable[int]) -> int:
        """Cancel queued or running jobs; a running copy stops at its next progress step
        and its temp is removed."""
        ids = list(job_ids)
        with self.db.connect(write=True) as conn:
            count = 0
            for job_id in ids:
                count += conn.execute(
                    "UPDATE jobs SET state='cancelled', lease_owner=NULL, lease_until=NULL "
                    "WHERE id=? AND state IN ('queued','running')",
                    (job_id,),
                ).rowcount
        return count

    def prune(self, keep: int = KEEP_FINISHED) -> int:
        """Forget all but the newest ``keep`` finished jobs."""
        with self.db.connect(write=True) as conn:
            return conn.execute(
                "DELETE FROM jobs WHERE state IN ('done','cancelled') AND id NOT IN "
                "(SELECT id FROM jobs WHERE state IN ('done','cancelled') ORDER BY id DESC "
                "LIMIT ?)",
                (keep,),
            ).rowcount


# Running jobs --------------------------------------------------------------------------


class _Stopped(BaseException):
    """This worker ran out of time or was told to stop. A ``BaseException``, so no
    ``except Exception`` on the way swallows it."""


class _LostLease(BaseException):
    """This worker no longer holds the job (its lease lapsed and another took it, or it
    was cancelled)."""


def _remove_temps(temps: Iterable[str]) -> None:
    from tik_manager5.localization.send import TEMP_SUFFIX, _remove

    for temp in temps:
        path = Path(temp)
        if path.name.endswith(TEMP_SUFFIX):  # only ever a temp a copy of ours started
            _remove(path)


def _size_of_job(engine: Engine, job: Job) -> int:
    try:
        rows = engine.local.db().files(job.project_id)
    except Exception:  # noqa: BLE001 - only for the progress bar
        return 0
    return sum(int(r.size or 0) for r in rows if r.record_id == job.record_id)


def _run_one(engine: Engine, job: Job, progress: Callable[[int], None]) -> tuple[bool, str]:
    """Run one job: ``(ok, sentence)``. Raises what may pass (``OSError``) to be retried;
    a refusal comes back as ``(False, sentence)``."""
    if job.kind == "send":
        from tik_manager5.localization.send import send_version

        result = send_version(engine, job.record_id, progress)
        return bool(result.ok), result.message
    results = engine.make_available([job.record_id], progress)
    bad = [r for r in results if not r.ok]
    if bad:
        return False, "; ".join(r.message for r in bad)
    copied = sum(1 for r in results if r.outcome == "pulled")
    return True, f"{copied} file{'s' if copied != 1 else ''} copied to this machine."


def run_jobs(
    engine: Engine,
    *,
    owner: str | None = None,
    max_jobs: int | None = None,
    budget_seconds: float | None = None,
    stop: Callable[[], bool] | None = None,
    lease_seconds: float = LEASE_SECONDS,
    on_progress: Callable[[Job, int, int], None] | None = None,
) -> list[dict[str, Any]]:
    """Work this project's queue on this machine until nothing is due, ``max_jobs`` ran,
    ``budget_seconds`` passed or ``stop()`` says so. A job cut short by the budget or
    ``stop`` is given back untried and its temp removed. Returns ``[{job, ok, state,
    message}]``."""
    from tik_manager5.localization.send import ON_TEMP, SendRefused

    area = engine.local_area()
    if area is None:
        return []
    queue = engine.local.queue()
    owner = owner or worker_name()
    clock = queue.clock
    deadline = None if budget_seconds is None else clock() + budget_seconds
    out: list[dict[str, Any]] = []

    def over() -> bool:
        return (deadline is not None and clock() >= deadline) or bool(stop and stop())

    while not over() and (max_jobs is None or len(out) < max_jobs):
        job = queue.lease(owner, area.project_id, lease_seconds)
        if job is None:
            break
        if job.temps:
            _remove_temps(job.temps)
            queue.clear_temps(job.id)
        total = _size_of_job(engine, job)
        done = [0, clock()]

        def progress(count: int, job: Job = job, total: int = total, done=done) -> None:
            done[0] += count
            if over():
                raise _Stopped("stopped")
            if clock() - done[1] >= PROGRESS_EVERY:
                done[1] = clock()
                if not queue.progress(job.id, owner, done[0], total or None, lease_seconds):
                    raise _LostLease("cancelled, or taken over by another worker")
            if on_progress is not None:
                on_progress(job, done[0], total)

        queue.progress(job.id, owner, 0, total or None, lease_seconds)
        token = ON_TEMP.set(lambda path, job_id=job.id: queue.add_temp(job_id, owner, path))
        try:
            engine.refresh()
            ok, message = _run_one(engine, job, progress)
        except _Stopped as exc:
            queue.release(job.id, owner)
            out.append({"job": job.id, "ok": False, "state": "queued", "message": str(exc)})
            break
        except _LostLease as exc:
            out.append({"job": job.id, "ok": False, "state": "lost_lease", "message": str(exc)})
            continue
        except (SendRefused, TikError, ValueError, KeyError) as exc:
            state = queue.failed(job.id, owner, str(exc), retry=False)
            out.append({"job": job.id, "ok": False, "state": state, "message": str(exc)})
            continue
        except OSError as exc:
            message = f"could not reach the studio: {exc}"
            state = queue.failed(job.id, owner, message)
            out.append({"job": job.id, "ok": False, "state": state, "message": message})
            continue
        finally:
            ON_TEMP.reset(token)
        if ok:
            queue.done(job.id, owner, message)
            out.append({"job": job.id, "ok": True, "state": "done", "message": message})
        else:
            state = queue.failed(job.id, owner, message, retry=False)
            out.append({"job": job.id, "ok": False, "state": state, "message": message})
    queue.prune(KEEP_FINISHED)  # failed jobs stay, to be retried
    return out
