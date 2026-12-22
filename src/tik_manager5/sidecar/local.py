"""``local.*`` sidecar methods: local work (decision 0014).

Where each version's file is, Ask to Send and Mark as Lost; the localization in effect
and this machine's Local Cache Folder; Send to Studio; Local Files; the transfer queue
(TM5-137), worked on a background thread with its own engine so a long send never holds
the project.

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is
imported.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from tik_manager5.core import sqlite as sqlite3
from tik_manager5.sidecar.api import HANDLE, Param, SidecarApi, _engine, method, record_dict
from tik_manager5.sidecar.errors import InvalidParams

LOG = logging.getLogger(__name__)

RECORD = Param("record_id", "id", description="A work version or publish version.")


def _checked(fn, *args):
    try:
        return fn(*args)
    except ValueError as exc:
        raise InvalidParams(str(exc)) from None


@method(
    "local.locate",
    "Where a work version's scene, or a publish version's element, is for this machine: "
    "at the studio, on this machine, on another machine (host and owner), not here yet, "
    "lost or missing, the path to read and a sentence. Runs a few stat calls.",
    (HANDLE, RECORD, Param("role", "string", required=False, nullable=True, default=None)),
    result="Location",
)
def _local_locate(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh()
        return _checked(engine.locate, p["record_id"], p["role"]).to_dict()


@method(
    "local.storage_state",
    "Where each version's file is, from records alone (no file system calls): for lists.",
    (HANDLE, Param("record_ids", "array", description="work version or publish version ids")),
    result="{states: {[id: string]: StorageState}}",
)
def _local_storage_state(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        ids = [i for i in p["record_ids"] if isinstance(i, str)]
        return {"states": engine.storage_state(ids)}


@method(
    "local.request_send",
    "Ask to Send: ask the owner of a version saved on their machine to send it to the "
    "studio (a sync_request annotation). Anyone who may read its files.",
    (HANDLE, RECORD, Param("note", "string", required=False, default="")),
    result="{annotation: Record}",
)
def _local_request_send(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        record = _checked(engine.request_send, p["record_id"], p["note"] or "")
        return {"annotation": record_dict(record)}


@method(
    "local.requests",
    "Pending Ask to Send requests on versions still unsent: this person's own (mine), or "
    "everyone's.",
    (HANDLE, Param("mine", "boolean", required=False, default=True)),
    result="{requests: SyncRequest[]}",
)
def _local_requests(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        owner = engine.principal.id if p["mine"] else None
        return {"requests": engine.sync_requests(owner)}


@method(
    "local.mark_lost",
    "Mark as Lost: a version's file is unrecoverable (its owner, or configure). Refused "
    "while the file is at the studio or on this machine.",
    (HANDLE, RECORD, Param("reason", "string", required=False, default="")),
    result="{annotation: Record}",
)
def _local_mark_lost(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        record = _checked(engine.mark_lost, p["record_id"], p["reason"] or "")
        return {"annotation": record_dict(record)}


@method(
    "local.mark_host_lost",
    "Mark every unsent version saved on one machine as lost (a dead workstation).",
    (HANDLE, Param("host", "string"), Param("reason", "string", required=False, default="")),
    result="{annotations: Record[]}",
)
def _local_mark_host_lost(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        written = _checked(engine.mark_host_lost, p["host"], p["reason"] or "")
        return {"annotations": [record_dict(r) for r in written]}


def _roots(api: SidecarApi) -> list[str]:
    """Every open project's folder: a Local Cache Folder may be inside none of them."""
    with api._lock:
        return [str(p.project_root) for p in api._projects.values()]


def check_folder(api: SidecarApi, p: dict[str, Any], folder: str) -> dict[str, Any]:
    from tik_manager5.engine.settings import studio_folder
    from tik_manager5.localization.area import check_cache_folder, free_space

    studio = None
    if p.get("handle"):
        found = api.project(p["handle"]).engine.studio()
        studio = found.folder if found is not None else None
    else:
        studio = studio_folder()
    problems = check_cache_folder(folder, project_roots=_roots(api), studio_folder=studio)
    return {"folder": folder, "problems": problems, "free_bytes": free_space(folder)}


@method(
    "local.check_folder",
    "Check a folder as this machine's Local Cache Folder: writable, free space, not inside "
    "a project, the studio folder or a Dropbox/Drive/OneDrive/Syncthing folder. Created "
    "when missing.",
    (
        Param("handle", "string", required=False, nullable=True, default=None),
        Param("folder", "string"),
    ),
    result="{folder, problems: string[], free_bytes: integer | null}",
)
def _local_check_folder(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    return check_folder(api, p, p["folder"])


@method(
    "local.status",
    "The localization in effect for this person (in the open project with a handle), the "
    "project's policy, this machine's Local Cache Folder with its problems and free space, "
    "and this project's area.",
    (Param("handle", "string", required=False, nullable=True, default=None),),
    result="LocalStatus",
)
def _local_status(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine.settings import UserSettings, resolve
    from tik_manager5.localization.area import default_cache_folder
    from tik_manager5.localization.policy import effective

    if p.get("handle"):
        project, engine = _engine(api, p)
        with project.lock:
            found = engine.localization(fresh=True)
            settings = engine.settings()
            area = engine.local_area()
            folder = str(engine.local.folder)
            unsent = len(engine.unsent_versions(engine.ctx.host))
    else:
        settings = resolve(user=UserSettings.load())
        found = effective(settings, None)
        area, folder, unsent = None, found.cache_folder, 0
    checked = check_folder(api, p, folder)
    return {
        "effective": found.to_dict(),
        "policy_cache_publishes": bool(settings.get("localization", "cache_publishes", False)),
        "default_folder": str(default_cache_folder()),
        "folder": folder,
        "problems": checked["problems"],
        "free_bytes": checked["free_bytes"],
        "area": None if area is None else {"root": str(area.root), "exists": area.exists()},
        "unsent_here": unsent,
    }


@method(
    "local.send",
    "Send to Studio: copy each version's file from this machine to the project folder, "
    "verified by sha256 and placed atomically, never over a file this machine did not "
    "send, then record it. Safe to repeat. all: every version this person saved here and "
    "never sent (Send All).",
    (
        HANDLE,
        Param("record_ids", "array", required=False, default=[]),
        Param("all", "boolean", required=False, default=False),
    ),
    result="{results: SendResult[]}",
)
def _local_send(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh()
        if p["all"]:
            results = engine.send_all()
        else:
            ids = [i for i in p["record_ids"] or [] if isinstance(i, str)]
            if not ids:
                raise InvalidParams("name the versions to send, or all: true")
            results = engine.send(ids)
        return {"results": [r.to_dict() for r in results]}


@method(
    "local.overview",
    "For the hub: unsent versions counted on every subproject, task, category, work and "
    "publish above them, this person's unsent versions on this machine (Send All), the Ask "
    "to Send requests waiting for them, whose hub is open where, and the localization in "
    "effect. From records and presence notes only.",
    (HANDLE,),
    result="{counts: {[id]: integer}, mine_here: Id[], summary: UnsentSummary, jobs: "
    "JobsSummary, requests: SyncRequest[], hubs: {[host]: string[]}, effective}",
)
def _local_overview(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return engine.local.overview()


@method(
    "local.hub_heartbeat",
    "Say this person's hub has the project open (a presence note, refreshed every "
    "heartbeat interval), so the owner of an unsent version is shown as reachable; "
    "open: false clears it.",
    (HANDLE, Param("open", "boolean", required=False, default=True)),
    result="{}",
)
def _local_hub_heartbeat(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.local.hub_heartbeat(bool(p["open"]))
        return {}


@method(
    "local.latest_reachable",
    "The newest work version of a work this machine can open, and the newer ones it "
    "cannot (on another machine and not sent, lost...), newest first, each with its "
    "Location. Open and New Version start from it.",
    (HANDLE, Param("work_id", "id")),
    result="{record: Record | null, newer: Location[]}",
)
def _local_latest_reachable(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh()
        engine.authorize("read", p["work_id"])
        record, newer = engine.local.latest_reachable_located(p["work_id"])
        for r, _ in newer:
            engine.authorize("read", r.id)  # as Engine.locate does
        return {
            "record": record_dict(record) if record is not None else None,
            "newer": [
                {**location.to_dict(), "number": int(r.body.get("number", 0))}
                for r, location in newer
            ],
        }


@method(
    "local.pull",
    "Make Available Locally: copy versions from the studio into this machine's Local Cache "
    "Folder, verified by sha256. A work brings its newest work version and its live "
    "publish version; a category, task, subproject or the project every work below it. "
    "Never over a copy that is the only one or was changed since its send. "
    "with_dependencies also brings every version they depend on (the dependency closure "
    "of each work version and publish version, TM5-175).",
    (
        HANDLE,
        Param("record_ids", "array"),
        Param("with_dependencies", "boolean", required=False, default=False),
    ),
    result="{results: PullResult[]}",
)
def _local_pull(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    ids = [i for i in p["record_ids"] or [] if isinstance(i, str)]
    if not ids:
        raise InvalidParams("name what to make available")
    with project.lock:
        engine.refresh()
        results = engine.make_available(ids, with_dependencies=bool(p["with_dependencies"]))
        return {"results": [r.to_dict() for r in results]}


@method(
    "local.files",
    "This project's local copies on this machine: path, size, state (local, sent, "
    "pulled), where the version is, last used.",
    (HANDLE,),
    result="{files: LocalFile[], folder: string, area: string | null}",
)
def _local_files(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.localization.files import local_files

    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh()
        area = engine.local_area()
        return {
            "files": local_files(engine),
            "folder": str(engine.local.folder),
            "area": str(area.root) if area is not None else None,
        }


@method(
    "local.clean",
    "Free Local Space. dry_run (default): the plan, every local copy with what would "
    "happen and why; nothing is removed. Else remove the planned copies (only paths when "
    "given), each checked again first: verified at the studio (both hashed), not changed "
    "since its send, not open here. limit_gb removes the least recently used until the "
    "area fits. include_deleted_unsent also removes deleted, never-sent versions and "
    "records them as lost.",
    (
        HANDLE,
        Param("dry_run", "boolean", required=False, default=True),
        Param("paths", "array", required=False, nullable=True, default=None),
        Param("limit_gb", "number", required=False, nullable=True, default=None),
        Param("include_deleted_unsent", "boolean", required=False, default=False),
    ),
    result="{items: CleanItem[]}",
)
def _local_clean(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        items = engine.free_local_space(
            p["paths"],
            dry_run=bool(p["dry_run"]),
            limit_gb=p["limit_gb"],
            include_deleted_unsent=bool(p["include_deleted_unsent"]),
        )
        return {"items": [i.to_dict() for i in items]}


@method(
    "local.verify",
    "Re-hash this machine's local copies of the project against their sha256.",
    (HANDLE,),
    result="{problems: {record_id, role, path, problem}[]}",
)
def _local_verify(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh()
        return {"problems": engine.verify_local()}


@method(
    "local.relink",
    "After moving the Local Cache Folder (Settings > Localization): find this project's "
    "local copies in it again.",
    (HANDLE,),
    result="{found: integer}",
)
def _local_relink(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return {"found": engine.relink_local()}


@method(
    "local.report",
    "The Unsent Work report: per artist and machine, the versions saved there and never "
    "sent, with how many asked for each.",
    (HANDLE,),
    result="{groups: {owner, host, oldest, versions}[]}",
)
def _local_report(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return {"groups": engine.unsent_report()}


# The transfer queue (TM5-137) -----------------------------------------------------------


class _Transfers:
    """The background worker of one open project: a thread with its own engine (same
    store, principal, host and Local Cache Folder) that works the queue until nothing is
    due, so the project's engine and its lock stay free for the hub."""

    def __init__(self, api: SidecarApi, project: Any):
        self.api = api
        self.project = project
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.stop = threading.Event()
        self.results: list[dict[str, Any]] = []
        self.progress: dict[str, Any] = {}
        self._engine = None
        # The worker's own LocalCache on the project's cache file (None: in memory). Its
        # connections are closed at the end of each run.
        self._cache = None
        # local.jobs' unsent summary while the worker runs, and the job states it was
        # computed for (see _jobs_payload).
        self.summary: dict[str, Any] | None = None
        self.summary_key: tuple | None = None

    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def engine(self):
        if self._engine is None:
            from tik_manager5.engine import Engine
            from tik_manager5.engine.auth import GrantPolicy
            from tik_manager5.engine.grants import AccessPolicy
            from tik_manager5.engine.identity import adopt

            main = self.project.engine
            store = self.api.store_factory(self.project.project_root, self.project.actor)
            self._cache = self._open_cache(store)
            try:
                index = None
                if self._cache is not None:
                    from tik_manager5.engine.cache_index import CacheIndex

                    # Reads only the events past the cache's marks.
                    index = CacheIndex(self._cache)
                policy = main.ctx.policy
                if isinstance(policy, GrantPolicy):
                    policy = GrantPolicy(index if index is not None else store)
                elif isinstance(policy, AccessPolicy):
                    policy = AccessPolicy()  # bound to the worker's engine, not the project's
                self._engine = Engine(
                    store,
                    self.project.project_root,
                    main.principal,
                    policy,
                    index=index,
                    host=main.ctx.host,
                    local_files=main.local.folder,
                )
            except BaseException:
                self._close_cache()
                self._cache = None
                raise
            if main.identity is not None:
                # Same person, same evidence: records carry meta.identity when the
                # project's engine stamps them (decision 0013).
                adopt(self._engine, main.identity)
            self._engine.local.queue_clock = main.local.queue_clock
        return self._engine

    def _open_cache(self, store):
        """A LocalCache on the file the project's own cache uses, so the worker's engine
        does not index every record on the share again; None when the project indexes in
        memory. A second instance on one file is safe (marks only move forward), and it
        writes no snapshot: the project's cache does."""
        path = getattr(self.project.cache, "path", None)
        if path is None:
            return None
        from tik_manager5.cache import LocalCache

        try:
            return LocalCache(path, store)
        except (OSError, sqlite3.Error) as exc:
            LOG.warning("transfers of %s index in memory (%s)", self.project.project_root, exc)
            return None

    def _close_cache(self) -> None:
        if self._cache is None:
            return
        try:
            self._cache.close()  # the next use opens a connection again
        except (OSError, sqlite3.Error) as exc:  # pragma: no cover - best effort
            LOG.warning(
                "closing the transfers cache of %s failed: %s", self.project.project_root, exc
            )

    def start(self) -> bool:
        with self.lock:
            if self.running():
                return False
            self.stop.clear()
            self.thread = threading.Thread(
                target=self._run, name=f"tik-transfers-{self.project.handle}", daemon=True
            )
            self.thread.start()
            return True

    def _run(self) -> None:
        def on_progress(job, done, total):
            self.progress = {
                "job": job.id,
                "record_id": job.record_id,
                "done": done,
                "total": total,
            }

        try:
            results = self.engine().run_transfers(stop=self.stop.is_set, on_progress=on_progress)
        except Exception as exc:  # noqa: BLE001 - reported to the hub, never lost
            results = [{"job": None, "ok": False, "state": "error", "message": str(exc)}]
        finally:
            self._close_cache()
        self.progress = {}
        self.results = (self.results + results)[-50:]


def _transfers(api: SidecarApi, project: Any) -> _Transfers:
    workers = api.__dict__.setdefault("local_transfers", {})
    with api._lock:
        found = workers.get(project.handle)
        if found is None or found.project is not project:
            found = workers[project.handle] = _Transfers(api, project)
        return found


def _jobs_payload(engine: Any, worker: _Transfers) -> dict[str, Any]:
    jobs = engine.transfer_jobs()
    running = worker.running()
    # The summary refreshes and scans every version. The hub polls this every second while
    # transfers run, so then it is computed again only when a job's state changed (a send
    # finished); once the worker stops, every call computes it afresh.
    key = tuple((j.id, j.state) for j in jobs)
    if not running or worker.summary is None or key != worker.summary_key:
        worker.summary = engine.unsent_summary()
        worker.summary_key = key
    return {
        "jobs": [j.to_dict() for j in jobs],
        "summary": worker.summary,
        "running": running,
        "progress": dict(worker.progress),
        "results": list(worker.results),
    }


@method(
    "local.queue",
    "Queue transfers on this machine's transfer queue (kind send or pull); a worker here "
    "(the hub, a DCC, tik local run) runs them. A version already queued is not queued "
    "twice. Starts this sidecar's worker.",
    (
        HANDLE,
        Param("record_ids", "array"),
        Param("kind", "string", required=False, default="send"),
    ),
    result="{jobs: Job[]}",
)
def _local_queue(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    ids = [i for i in p["record_ids"] or [] if isinstance(i, str)]
    if not ids:
        raise InvalidParams("name the versions to queue")
    if p["kind"] not in ("send", "pull"):
        raise InvalidParams("kind is send or pull")
    with project.lock:
        engine.refresh()
        jobs = _checked(engine.queue_transfers, p["kind"], ids)
    _transfers(api, project).start()
    return {"jobs": [j.to_dict() for j in jobs]}


@method(
    "local.run_queue",
    "Work the transfer queue in the background (returns at once; poll local.jobs). First "
    "queues what the policies ask: the newest unsent work version of each work with "
    "auto_send_latest; every unsent version of this person's with idle (the hub has been "
    "idle send_when_idle_minutes). wait: run to the end before returning (tools, tests).",
    (
        HANDLE,
        Param("idle", "boolean", required=False, default=False),
        Param("wait", "boolean", required=False, default=False),
    ),
    result="{queued: integer, started: boolean, running: boolean, results: object[]}",
)
def _local_run_queue(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.localization.queue import ACTIVE

    project, engine = _engine(api, p)
    queued = []
    with project.lock:
        engine.refresh()
        found = engine.localization()
        if found.enabled:
            if p["idle"] and found.send_when_idle_minutes > 0:
                queued = engine.queue_unsent()
            elif found.auto_send_latest:
                queued = engine.queue_unsent(latest_only=True)
        due = bool(engine.transfer_jobs(ACTIVE))
    worker = _transfers(api, project)
    started = worker.start() if due else False
    if p["wait"] and worker.thread is not None:
        worker.thread.join()
    return {
        "queued": len(queued),
        "started": started,
        "running": worker.running(),
        "results": list(worker.results),
    }


@method(
    "local.jobs",
    "This project's transfer jobs on this machine (queued, running with bytes done of "
    "total, done, failed with the sentence), the status bar's unsent summary and the "
    "worker's progress.",
    (HANDLE,),
    result="{jobs: Job[], summary: UnsentSummary, running: boolean, progress: object, "
    "results: object[]}",
)
def _local_jobs(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return _jobs_payload(engine, _transfers(api, project))


@method(
    "local.retry_jobs",
    "Queue failed or cancelled transfer jobs again now (attempts reset) and start the worker.",
    (HANDLE, Param("job_ids", "array")),
    result="{retried: integer}",
)
def _local_retry_jobs(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    ids = [int(i) for i in p["job_ids"] or [] if isinstance(i, int)]
    count = engine.local.queue().retry(ids)
    _transfers(api, project).start()
    return {"retried": count}


@method(
    "local.cancel_jobs",
    "Cancel queued or running transfer jobs; a running copy stops at its next step and "
    "its temp at the studio is removed.",
    (HANDLE, Param("job_ids", "array")),
    result="{cancelled: integer}",
)
def _local_cancel_jobs(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    _project, engine = _engine(api, p)
    ids = [int(i) for i in p["job_ids"] or [] if isinstance(i, int)]
    return {"cancelled": engine.local.queue().cancel(ids)}
