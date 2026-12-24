"""The transport-free sidecar API: a registry of JSON-RPC methods over ``Engine``.

Nothing here knows about HTTP. A transport hands :meth:`Dispatcher.handle_bytes`
the raw request body and writes back what it returns, so the same methods can
be served over a named pipe later without changes.

Each method is registered with a description of its params and result. The
description drives parameter validation, ``engine.describe`` and the protocol
document (``docs/source/developers_guide/sidecar_protocol.md``).

Scene-writing operations (``new_work_version``, ``save``, ``publish``) need a live DCC
scene handler, so they are not exposed here. The DCC bridge calls them on its own
in-process ``Engine``.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import platform
import secrets
import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

from tik_manager5 import __version__
from tik_manager5.core import sqlite as sqlite3
from tik_manager5.core.annotations import RESERVED_ANNOTATION_FIELDS as RESERVED_FIELDS
from tik_manager5.core.annotations import tracker_field
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.ids import is_id
from tik_manager5.core.iters import zip_equal
from tik_manager5.core.records import Record
from tik_manager5.engine import AllowAllPolicy, Engine, GrantPolicy, Principal
from tik_manager5.engine.deletion import deleted_info, erased
from tik_manager5.engine.errors import WrongKind
from tik_manager5.engine.identity import host_name
from tik_manager5.engine.index import ANNOTATION_FIELDS, is_annotation_field
from tik_manager5.engine.ingests import in_scene, tracked_inputs
from tik_manager5.engine.omit import OMIT_KINDS, omitted_info
from tik_manager5.engine.presence import OpenBy
from tik_manager5.engine.previews import previews_of
from tik_manager5.engine.publishing import RESOLVE_VIA
from tik_manager5.engine.task_kinds import task_kinds
from tik_manager5.engine.tasks import assignees as task_assignees
from tik_manager5.engine.tasks import task_status
from tik_manager5.engine.thumbnails import SOURCES, current_thumbnail
from tik_manager5.sidecar.errors import (
    INTERNAL_ERROR,
    INVALID_REQUEST,
    PARSE_ERROR,
    InvalidParams,
    MethodNotFound,
    ProjectRootNotFound,
    UnknownHandle,
    error_for,
)
from tik_manager5.store.port import Claim, Event, StorePort
from tik_manager5.trackers import TRACKERS

__all__ = [
    "PROTOCOL_VERSION",
    "IN_PROCESS_ONLY",
    "Param",
    "Method",
    "REGISTRY",
    "OpenProject",
    "SidecarApi",
    "Dispatcher",
    "file_store_factory",
    "record_dict",
]

LOG = logging.getLogger(__name__)

#: ``Engine.read_max_age`` of the projects the sidecar opens: one click in the hub asks
#: several reads, and each refresh reads every event log on the share.
READ_MAX_AGE = 2.0

#: Bumped when a method's params or result change incompatibly.
PROTOCOL_VERSION = 2

#: Engine operations deliberately not served to the hub in this phase.
IN_PROCESS_ONLY = (
    "work_versions.new_work_version",
    "work_versions.save",
    "publish_versions.publish",
)

MAX_EVENT_LIMIT = 10_000
MAX_WAIT_MS = 30_000
MAX_SEARCH_LIMIT = 5_000

StoreFactory = Callable[[Path, str], StorePort]


def file_store_factory(project_root: Path, actor: str) -> StorePort:
    """The default store: ``FileStore`` at ``<project_root>/.tik`` (decision 0001.2)."""
    from tik_manager5.store.fs import FileStore

    return FileStore(project_root / ".tik", actor)


# Serialization ----------------------------------------------------------------
def record_dict(record: Record | None) -> dict[str, Any] | None:
    return None if record is None else record.to_dict()


def _records(records) -> dict[str, Any]:
    return {"records": [r.to_dict() for r in records]}


def _event_dict(event: Event) -> dict[str, Any]:
    return {
        "actor": event.actor,
        "seq": event.seq,
        "type": event.type,
        "at": event.at,
        "record_id": event.record_id,
        "payload": dict(event.payload),
    }


def _claim_dict(claim: Claim) -> dict[str, Any]:
    return {
        "stream_id": claim.stream_id,
        "number": claim.number,
        "state": str(claim.state),
        "user": claim.user,
        "host": claim.host,
        "pid": claim.pid,
        "claimed_at": claim.claimed_at,
        "record_id": claim.record_id,
        "conflicted": claim.conflicted,
        "extra": dict(claim.extra),
    }


def _principal_dict(principal: Principal) -> dict[str, str]:
    return {"id": principal.id, "name": principal.name, "type": principal.type}


# Registry ---------------------------------------------------------------------
_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "id": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "object": (dict,),
    "array": (list,),
}


@dataclass(frozen=True)
class Param:
    """One named parameter. ``type`` is one of string, id, integer, number, boolean,
    object, array, principal or any. ``id`` is a UUIDv7 string."""

    name: str
    type: str
    required: bool = True
    nullable: bool = False
    default: Any = None
    description: str = ""
    enum: tuple[Any, ...] | None = None

    def check(self, value: Any) -> Any:
        if value is None:
            if self.nullable:
                return None
            raise InvalidParams(f"{self.name} must not be null")
        if self.type in ("any", "principal"):
            return value
        kinds = _TYPES[self.type]
        ok = isinstance(value, kinds) and not (
            isinstance(value, bool) and self.type in ("integer", "number")
        )
        if not ok:
            raise InvalidParams(f"{self.name} must be of type {self.type}")
        if self.type == "id" and not is_id(value):
            raise InvalidParams(f"{self.name} must be a UUIDv7 id")
        if self.enum is not None and value not in self.enum:
            raise InvalidParams(f"{self.name} must be one of {list(self.enum)}")
        return value

    def describe(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "type": self.type,
            "required": self.required,
            "nullable": self.nullable,
            "description": self.description,
        }
        if not self.required:
            out["default"] = self.default
        if self.enum is not None:
            out["enum"] = list(self.enum)
        return out


@dataclass(frozen=True)
class Method:
    name: str
    func: Callable[[SidecarApi, dict[str, Any]], Any]
    params: tuple[Param, ...]
    result: str
    summary: str

    def bind(self, raw: Any) -> dict[str, Any]:
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise InvalidParams("params must be an object (by-name parameters)")
        known = {p.name for p in self.params}
        unknown = sorted(set(raw) - known)
        if unknown:
            raise InvalidParams(f"unknown params for {self.name}: {', '.join(unknown)}")
        bound: dict[str, Any] = {}
        for param in self.params:
            if param.name in raw:
                bound[param.name] = param.check(raw[param.name])
            elif param.required:
                raise InvalidParams(f"{self.name} needs param {param.name!r}")
            else:
                bound[param.name] = param.default
        return bound

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "summary": self.summary,
            "params": [p.describe() for p in self.params],
            "result": self.result,
        }


REGISTRY: dict[str, Method] = {}

HANDLE = Param("handle", "string", description="A handle returned by project.open.")
#: On the structure edits: a reason to change structure a production tracker owns
#: (TM5-145). Needs configure; the reason is kept in the project's history.
OVERRIDE_LOCK = Param(
    "override_lock",
    "string",
    required=False,
    nullable=True,
    default=None,
    description="A reason to change structure the project's production tracker owns.",
)
#: On the deletes (TM5-148): why, kept as a note "Deleted: <reason>".
DELETE_REASON = Param(
    "reason", "string", required=False, default="", description="Why, kept with the delete."
)
#: On the restores: restore the deleted records above it first (TM4's Resurrect).
WITH_PARENTS = Param(
    "with_parents",
    "boolean",
    required=False,
    default=False,
    description="Restore the deleted records above it first.",
)


def method(name: str, summary: str, params: tuple[Param, ...] = (), result: str = "null"):
    def register(func):
        if name in REGISTRY:
            raise ValueError(f"method {name} registered twice")
        REGISTRY[name] = Method(name, func, tuple(params), result, summary)
        return func

    return register


# State ------------------------------------------------------------------------
@dataclass
class OpenProject:
    handle: str
    project_root: Path
    engine: Engine
    actor: str
    lock: threading.RLock = field(default_factory=threading.RLock)
    #: The ``LocalCache`` the api opened for this handle (None: in memory, or attached),
    #: closed with the handle so its SQLite file handles go at once.
    cache: Any = None

    def release(self) -> threading.Thread | None:
        """Close the cache, never under a request that is still reading it, and never
        blocking the caller (the hub's UI thread, a DCC's main thread on exit): a request
        holding the lock (a send, a verify, a refresh on a slow share) or a snapshot being
        written leaves the close to a background thread, which is returned."""
        cache = self.cache
        if cache is None:
            return None
        if self.lock.acquire(blocking=False):
            try:
                if not cache.snapshot_running():
                    self._close_cache(cache)
                    return None
            finally:
                self.lock.release()

        def close_later() -> None:
            with self.lock:  # after the last request using it
                self._close_cache(cache)

        closer = threading.Thread(target=close_later, name="tik-cache-close", daemon=True)
        closer.start()
        return closer

    def _close_cache(self, cache: Any) -> None:
        try:
            cache.close()
        except (OSError, sqlite3.Error) as exc:  # pragma: no cover - best effort
            LOG.warning("closing the local cache of %s failed: %s", self.project_root, exc)

    def describe(self) -> dict[str, Any]:
        store_root = getattr(self.engine.store, "root", None)
        return {
            "handle": self.handle,
            "project_root": str(self.project_root),
            "metadata_root": None if store_root is None else str(store_root),
            "actor": self.actor,
            "principal": _principal_dict(self.engine.principal),
        }


class SidecarApi:
    """The state the methods act on: open projects and the default principal."""

    def __init__(
        self,
        principal: Principal | None = None,
        *,
        store_factory: StoreFactory = file_store_factory,
        host: str | None = None,
        on_shutdown: Callable[[], None] | None = None,
        cache_dir: str | os.PathLike[str] | None = None,
        service: bool = False,
        requested: str | None = None,
        read_max_age: float = 0.0,
    ):
        #: ``Engine.read_max_age`` of the projects this opens (the hub passes
        #: ``READ_MAX_AGE``; 0 refreshes before every read).
        self.read_max_age = read_max_age
        #: A principal given here is trusted as it is (tests, ``--principal``); without
        #: one, each opened project resolves who acts from the OS login and its studio
        #: (``tik_manager5.engine.identity``), and RPC ``principal`` is only a request.
        self.trusted = principal is not None
        #: Started as a service (``--service``, the farm): a service person may act for
        #: people (``act_for``).
        self.service = service
        #: Who to act as when a call does not say (``--principal``): only a request.
        self.requested = requested or None
        self.principal = principal or default_principal()
        self.store_factory = store_factory
        self.host = host or host_name()
        #: Where opened projects keep a local SQLite index (``cache.location``); None
        #: indexes in memory, which re-reads every record from the share on open.
        self.cache_dir = None if cache_dir is None else Path(cache_dir)
        self.on_shutdown = on_shutdown
        self._projects: dict[str, OpenProject] = {}
        self._lock = threading.Lock()
        #: Caches still closing in the background (``OpenProject.release``).
        self._closers: list[threading.Thread] = []
        #: Background jobs (a TM4 import) by id; each is guarded by ``jobs_lock``.
        self.jobs: dict[str, Any] = {}
        self.jobs_lock = threading.Lock()

    # Projects ----------------------------------------------------------------
    def open(
        self, project_root: str | os.PathLike[str], principal: Principal | None = None, policy=None
    ) -> OpenProject:
        root = Path(project_root)
        if not root.is_dir():
            raise ProjectRootNotFound(f"project root {str(root)!r} is not an existing directory")
        requested = principal
        if policy not in (None, "allow_all") and not (self.trusted or self.service):
            raise PermissionDenied(
                "the access policy comes from the project's access mode, not from the call "
                "(only a sidecar started with --service or --test-mode takes policy)"
            )
        principal = (requested if self.trusted else None) or self.principal
        actor = f"{principal.id}@{self.host}"
        store = self.store_factory(root, actor)
        if policy == "grants":
            engine_policy = GrantPolicy(store)
        elif self.trusted:
            engine_policy = AllowAllPolicy()
        else:
            engine_policy = None  # the project's access mode decides (AccessPolicy)
        cache = self._cache_for(root, actor, store)
        try:
            engine = Engine(store, root, principal, engine_policy, index=cache)
            engine.read_max_age = self.read_max_age
            if not self.trusted:
                self.resolve_identity(
                    engine, requested.id if requested is not None else self.requested
                )
        except BaseException:
            if cache is not None:
                cache.close()
            raise
        project = self.attach(engine, actor=engine.store.actor)
        project.cache = cache
        return project

    def resolve_identity(self, engine: Engine, requested: str | None = None):
        """Make ``engine`` act as whoever this login is in its project's studio."""
        from tik_manager5.engine.identity import apply

        return apply(engine, requested=requested, service=self.service)

    def _cache_for(self, root: Path, actor: str, store):
        """A ``LocalCache`` for this project on local disk, or None to index in memory."""
        if self.cache_dir is None:
            return None
        from tik_manager5.cache import LocalCache
        from tik_manager5.cache.location import cache_file, remove_stale_caches

        path = cache_file(self.cache_dir, root, actor)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            remove_stale_caches(path)
            return LocalCache(path, store, snapshots=True)
        except (OSError, sqlite3.Error) as exc:
            LOG.warning("no local cache for %s (%s); indexing in memory", root, exc)
            return None

    def attach(self, engine: Engine, *, actor: str | None = None) -> OpenProject:
        """Register an existing engine and return its handle."""
        handle = "p-" + secrets.token_hex(8)
        project = OpenProject(handle, engine.project_root, engine, actor or engine.store.actor)
        with self._lock:
            self._projects[handle] = project
        return project

    def project(self, handle: str) -> OpenProject:
        with self._lock:
            project = self._projects.get(handle)
        if project is None:
            raise UnknownHandle(f"no open project with handle {handle!r}")
        return project

    def close(self, handle: str) -> bool:
        with self._lock:
            project = self._projects.pop(handle, None)
            # A running transfer worker finishes its queue; nothing can reach it any more.
            self.__dict__.get("local_transfers", {}).pop(handle, None)
        if project is None:
            return False
        self._closing(project.release())
        return True

    def _closing(self, closer: threading.Thread | None) -> None:
        with self._lock:
            self._closers = [t for t in self._closers if t.is_alive()]
            if closer is not None:
                self._closers.append(closer)

    def projects(self) -> list[OpenProject]:
        with self._lock:
            return list(self._projects.values())

    def close_all(self, wait: float | None = None) -> None:
        """Close every project without blocking. With ``wait`` (seconds), also wait up to
        that long for caches still closing, including those of projects closed earlier,
        and for the snapshots they finish: a process about to exit (``serve.run``) would
        otherwise cut a snapshot off halfway through writing it to the share."""
        with self._lock:
            projects = list(self._projects.values())
            self._projects.clear()
            self.__dict__.get("local_transfers", {}).clear()
        for project in projects:
            self._closing(project.release())
        if wait is None:
            return
        deadline = time.monotonic() + wait
        with self._lock:
            closers = list(self._closers)
        for closer in closers:
            closer.join(max(0.0, deadline - time.monotonic()))
        self._closing(None)


def default_principal() -> Principal:
    """This login, read from the process token (never ``USERNAME`` or ``LOGNAME``): who
    acts outside any project, and the starting point for each project's identity."""
    from tik_manager5.engine.identity import login_principal

    return login_principal()


def parse_principal(value: Any) -> Principal | None:
    if value is None:
        return None
    try:
        if isinstance(value, str):
            return Principal(value, value, "user")
        if isinstance(value, dict):
            unknown = set(value) - {"id", "name", "type"}
            if unknown:
                raise InvalidParams(f"unknown principal fields: {', '.join(sorted(unknown))}")
            pid, name, ptype = value.get("id"), value.get("name", ""), value.get("type", "user")
            if not isinstance(pid, str) or not isinstance(name, str) or not isinstance(ptype, str):
                raise InvalidParams("principal id, name and type must be strings")
            return Principal(pid, name, ptype)
    except ValueError as exc:
        raise InvalidParams(f"invalid principal: {exc}") from None
    raise InvalidParams("principal must be a string id or {id, name, type}")


# Dispatcher -------------------------------------------------------------------
class Dispatcher:
    """Turns JSON-RPC 2.0 requests into method calls on a :class:`SidecarApi`."""

    def __init__(self, api: SidecarApi, registry: Mapping[str, Method] | None = None):
        self.api = api
        self.registry = REGISTRY if registry is None else registry

    def handle_bytes(self, body: bytes) -> bytes | None:
        """Handle a raw request body. Returns the response body, or None (notifications)."""
        try:
            message = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            response: Any = _error_response(None, PARSE_ERROR, "parse error", "ParseError")
        else:
            response = self.handle(message)
        if response is None:
            return None
        return json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    def handle(self, message: Any) -> Any:
        """Handle a decoded request (object or batch array)."""
        if isinstance(message, list):
            if not message:
                return _error_response(None, INVALID_REQUEST, "empty batch", "InvalidRequest")
            out = [r for r in (self._handle_one(m) for m in message) if r is not None]
            return out or None
        return self._handle_one(message)

    def _handle_one(self, request: Any) -> dict[str, Any] | None:
        if not isinstance(request, dict):
            return _error_response(None, INVALID_REQUEST, "invalid request", "InvalidRequest")
        req_id = request.get("id")
        has_id = "id" in request
        if (
            request.get("jsonrpc") != "2.0"
            or not isinstance(request.get("method"), str)
            or (has_id and not _valid_id(req_id))
        ):
            rid = req_id if _valid_id(req_id) else None
            return _error_response(rid, INVALID_REQUEST, "invalid request", "InvalidRequest")
        try:
            result = self.call(request["method"], request.get("params"))
        except Exception as exc:  # noqa: BLE001 - every failure becomes an error object
            if not has_id:
                if error_for(exc) is None:
                    LOG.exception("notification %s failed", request["method"])
                return None
            return {"jsonrpc": "2.0", "id": req_id, "error": self._error(exc, request["method"])}
        if not has_id:
            return None
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def call(self, name: str, params: Any = None) -> Any:
        """Call a method by name with by-name params. Raises on failure."""
        entry = self.registry.get(name)
        if entry is None:
            raise MethodNotFound(f"method not found: {name}")
        bound = entry.bind(params)
        return entry.func(self.api, bound)

    @staticmethod
    def _error(exc: BaseException, method_name: str) -> dict[str, Any]:
        mapped = error_for(exc)
        if mapped is not None:
            return mapped
        incident = secrets.token_hex(4)
        LOG.exception("sidecar method %s failed (incident %s)", method_name, incident)
        return {
            "code": INTERNAL_ERROR,
            "message": f"internal error (incident {incident}; see the sidecar log)",
            "data": {"type": "InternalError", "incident": incident},
        }


def _valid_id(value: Any) -> bool:
    return value is None or (isinstance(value, (str, int)) and not isinstance(value, bool))


def _error_response(req_id: Any, code: int, message: str, type_name: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": code, "message": message, "data": {"type": type_name}},
    }


# Helpers used by methods ------------------------------------------------------
def _engine(api: SidecarApi, p: dict[str, Any]) -> tuple[OpenProject, Engine]:
    project = api.project(p["handle"])
    return project, project.engine


def _require_kind(engine: Engine, record_id: str, kind: str) -> Record:
    record = engine.get(record_id)
    if record.kind != kind:
        raise WrongKind(f"{record_id} is a {record.kind}, expected a {kind}")
    return record


def _state(engine: Engine, record_id: str) -> dict[str, Any]:
    engine.authorize("read", record_id)
    index = engine.index
    return {
        "label": index.label(record_id),
        "status": index.status(record_id),
        "tags": index.tags(record_id),
        "deleted": index.is_deleted(record_id),
    }


# engine.* ---------------------------------------------------------------------
@method(
    "engine.hello",
    "Versions, capabilities and the sidecar's default principal. Call first.",
    result="Hello",
)
def _hello(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": "tik-sidecar",
        "protocol_version": PROTOCOL_VERSION,
        "engine_version": __version__,
        "python_version": platform.python_version(),
        "platform": sys.platform,
        "pid": os.getpid(),
        "host": api.host,
        "principal": _principal_dict(api.principal),
        "capabilities": {
            "methods": sorted(REGISTRY),
            "batch": True,
            "events_wait": True,
            "policies": ["allow_all", "grants"],
            "in_process_only": list(IN_PROCESS_ONLY),
        },
    }


@method("engine.ping", "Liveness check; also resets the idle timer.", result='{"pong": true}')
def _ping(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    return {"pong": True}


@method(
    "engine.describe",
    "Every method with its params and result type (machine-readable form of the protocol doc).",
    result="{methods: MethodDescription[]}",
)
def _describe(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    return {"methods": [REGISTRY[name].describe() for name in sorted(REGISTRY)]}


@method(
    "engine.shutdown",
    "Ask the sidecar to exit after replying. Open projects are closed.",
    result='{"shutting_down": true}',
)
def _shutdown(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    api.close_all()
    if api.on_shutdown is not None:
        api.on_shutdown()
    return {"shutting_down": True}


# project.* --------------------------------------------------------------------
@method(
    "project.open",
    "Open a project folder. Metadata lives at <project_root>/.tik. Returns a handle for "
    "every other call. Opening the same root twice gives two independent handles.",
    (
        Param("project_root", "string", description="Absolute path of the project folder."),
        Param(
            "principal",
            "principal",
            required=False,
            nullable=True,
            description="Who acts: a string id or {id, name, type}. "
            "Defaults to the sidecar's principal (engine.hello).",
        ),
        Param(
            "policy",
            "string",
            required=False,
            default="allow_all",
            enum=("allow_all", "grants"),
            description="allow_all (solo and plain share) or grants (evaluate grant records).",
        ),
    ),
    result="OpenProject & {projects: Record[]}",
)
def _project_open(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    principal = parse_principal(p["principal"])
    project = api.open(p["project_root"], principal, p["policy"])
    engine = project.engine
    with project.lock:
        roots = engine.index.records("project")
    return {**project.describe(), "projects": [r.to_dict() for r in roots]}


@method(
    "project.close",
    "Forget a handle. Idempotent.",
    (HANDLE,),
    result="{closed: boolean}",
)
def _project_close(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    return {"closed": api.close(p["handle"])}


@method("project.list", "Handles open in this sidecar.", result="{projects: OpenProject[]}")
def _project_list(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    return {"projects": [proj.describe() for proj in api.projects()]}


@method(
    "project.refresh",
    "Catch the index up with records other writers created (events.poll also does this).",
    (HANDLE,),
    result='{"refreshed": true}',
)
def _project_refresh(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh()
    return {"refreshed": True}


# records.* --------------------------------------------------------------------
@method(
    "records.get",
    "One record by id.",
    (HANDLE, Param("record_id", "id")),
    result="Record",
)
def _records_get(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(engine.get(p["record_id"]))


@method(
    "records.children",
    "Direct children of a record (never annotations), oldest first. parent_id null lists "
    "project records.",
    (
        HANDLE,
        Param("parent_id", "id", nullable=True, description="Parent id, or null for roots."),
        Param("kind", "string", required=False, nullable=True, description="Only this kind."),
        Param("include_deleted", "boolean", required=False, default=False),
    ),
    result="{records: Record[]}",
)
def _records_children(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        if p["parent_id"] is None:
            engine.authorize("read", None)
            found = engine.index.children(None, p["kind"], include_deleted=p["include_deleted"])
        else:
            found = engine.children(p["parent_id"], p["kind"], include_deleted=p["include_deleted"])
    return _records(found)


@method(
    "records.label",
    "The current display label (a label annotation, else body.name).",
    (HANDLE, Param("record_id", "id")),
    result="{label: string}",
)
def _records_label(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return {"label": engine.label(p["record_id"])}


@method(
    "records.state",
    "Current label, status, tags and deleted flag for many records at once.",
    (HANDLE, Param("record_ids", "array", description="Record ids (at most 5000).")),
    result="{states: {<record_id>: RecordState}}",
)
def _records_state(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    ids = p["record_ids"]
    if len(ids) > MAX_SEARCH_LIMIT or not all(is_id(i) for i in ids):
        raise InvalidParams("record_ids must be at most 5000 UUIDv7 ids")
    project, engine = _engine(api, p)
    with project.lock:
        return {"states": {rid: _state(engine, rid) for rid in ids}}


@method(
    "records.search",
    "Records whose label or name contains the query (case-insensitive). Records the "
    "principal may not read are left out. Annotations are never returned.",
    (
        HANDLE,
        Param("query", "string", required=False, default="", description="Empty matches all."),
        Param("kind", "string", required=False, nullable=True),
        Param(
            "under_id",
            "id",
            required=False,
            nullable=True,
            description="Only records at or below this record.",
        ),
        Param("include_deleted", "boolean", required=False, default=False),
        Param("limit", "integer", required=False, default=200, description="1..5000"),
    ),
    result="{records: Record[], truncated: boolean}",
)
def _records_search(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    limit = p["limit"]
    if not 1 <= limit <= MAX_SEARCH_LIMIT:
        raise InvalidParams(f"limit must be between 1 and {MAX_SEARCH_LIMIT}")
    needle = p["query"].casefold()
    project, engine = _engine(api, p)
    out: list[Record] = []
    truncated = False
    with project.lock:
        engine.refresh_for_read()
        index = engine.index
        for record in sorted(index.records(p["kind"]), key=lambda r: r.id):
            if record.kind == "annotation":
                continue
            if p["under_id"] is not None and p["under_id"] not in index.lineage(record.id):
                continue
            if not p["include_deleted"] and index.is_deleted(record.id):
                continue
            if needle:
                name = str(record.body.get("name", ""))
                if needle not in index.label(record.id).casefold() and needle not in (
                    name.casefold()
                ):
                    continue
            try:
                engine.authorize("read", record.id)
            except PermissionDenied:
                continue
            if len(out) >= limit:
                truncated = True
                break
            out.append(record)
    return {**_records(out), "truncated": truncated}


# work_versions.* --------------------------------------------------------------
def _location(ctx) -> dict[str, Any]:
    return {
        "work_version_id": ctx.work_version_id,
        "work_id": ctx.work_id,
        "number": ctx.number,
        "scene_path": ctx.scene_path,
        "abs_path": str(ctx.abs_path),
    }


@method(
    "work_versions.list",
    "Work versions of a work, ordered by number.",
    (
        HANDLE,
        Param("work_id", "id"),
        Param("include_deleted", "boolean", required=False, default=False),
    ),
    result="{records: Record[]}",
)
def _work_versions_list(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        _require_kind(engine, p["work_id"], "work")
        engine.refresh_for_read()
        return _records(
            engine.index.work_versions(p["work_id"], include_deleted=bool(p["include_deleted"]))
        )


@method(
    "work_versions.latest",
    "The latest work version of a work, or null if it has none.",
    (HANDLE, Param("work_id", "id")),
    result="Record | null",
)
def _work_versions_latest(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(engine.latest_work_version(p["work_id"]))


@method(
    "work_versions.open",
    "Where a work version's scene file is. Claims nothing; the DCC opens the file itself.",
    (HANDLE, Param("work_version_id", "id")),
    result="WorkVersionLocation",
)
def _work_versions_open(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        ctx = engine.open_work_version(p["work_version_id"])
    return _location(ctx)


@method(
    "work_versions.abandoned_claims",
    "Work version numbers claimed but never recorded (a DCC crashed mid-save).",
    (
        HANDLE,
        Param("work_id", "id", required=False, nullable=True, description="Null: every work."),
        Param("stale_after_seconds", "number", required=False, default=3600),
    ),
    result="{claims: Claim[]}",
)
def _work_versions_abandoned(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    if p["stale_after_seconds"] < 0:
        raise InvalidParams("stale_after_seconds must not be negative")
    project, engine = _engine(api, p)
    with project.lock:
        claims = engine.abandoned_claims(
            p["work_id"], stale_after=timedelta(seconds=p["stale_after_seconds"])
        )
    return {"claims": [_claim_dict(c) for c in claims]}


# publishes.* and publish_versions.* -------------------------------------------
@method(
    "publishes.of_work",
    "The work's publish (named after the work, created on its first publish), or null.",
    (HANDLE, Param("work_id", "id")),
    result="Record | null",
)
def _publishes_of_work(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh_for_read()
        return record_dict(engine.publish_of(p["work_id"]))


@method(
    "publish_versions.list",
    "Publish versions of a publish, ordered by number.",
    (
        HANDLE,
        Param("publish_id", "id"),
        Param("include_deleted", "boolean", required=False, default=False),
    ),
    result="{records: Record[]}",
)
def _publish_versions_list(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        _require_kind(engine, p["publish_id"], "publish")
        engine.refresh_for_read()
        return _records(
            engine.index.publish_versions(
                p["publish_id"], include_deleted=bool(p["include_deleted"])
            )
        )


@method(
    "publish_versions.resolve",
    "The publish version consumers get: pinned_number if given, else the live one (via "
    "live) or the promoted one (via promoted). Null when there is none.",
    (
        HANDLE,
        Param("publish_id", "id"),
        Param("pinned_number", "integer", required=False, nullable=True),
        Param("via", "string", required=False, default="live", enum=RESOLVE_VIA),
    ),
    result="Record | null",
)
def _publish_versions_resolve(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(engine.resolve(p["publish_id"], p["pinned_number"], via=p["via"]))


@method(
    "publish_versions.promote",
    "Make a publish version the promoted one of its publish (TM4's Promote): a promoted "
    "annotation on the publish says who, from which machine and why, then the pointer moves. "
    "Needs the promote capability (supervisor, admin, owner).",
    (
        HANDLE,
        Param("publish_version_id", "id"),
        Param(
            "reason",
            "string",
            required=False,
            default="",
            description="Why, kept in the attributed annotation (History).",
        ),
    ),
    result="Record (the promoted publish version)",
)
def _publish_versions_promote(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(
            engine.promote_publish_version(p["publish_version_id"], p.get("reason") or "")
        )


@method(
    "publish_versions.consumers_of",
    "Work versions and publish versions whose inputs include this publish version.",
    (HANDLE, Param("publish_version_id", "id")),
    result="{records: Record[]}",
)
def _publish_versions_consumers(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return _records(engine.consumers_of(p["publish_version_id"]))


@method(
    "publish_versions.inputs_of",
    "The publish versions a work version or publish version consumed.",
    (HANDLE, Param("record_id", "id")),
    result="{records: Record[]}",
)
def _publish_versions_inputs(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return _records(engine.inputs_of(p["record_id"]))


@method(
    "publish_versions.out_of_date",
    "Inputs of a work version or publish version that are no longer their publish's live "
    "publish version.",
    (HANDLE, Param("record_id", "id")),
    result="{items: {input: Record, current: Record | null}[]}",
)
def _publish_versions_out_of_date(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        stale = engine.out_of_date(p["record_id"])
    return {
        "items": [{"input": s.input.to_dict(), "current": record_dict(s.current)} for s in stale]
    }


@method(
    "publish_versions.dependencies",
    "The dependency tree: what a work version or publish version used (up), or which "
    "works use a work's publish and which of them are on an older publish version (down).",
    (
        HANDLE,
        Param("record_id", "id"),
        Param("direction", "string", required=False, default="up", enum=("up", "down")),
        Param("depth", "integer", required=False, default=6),
    ),
    result="{root: DependencyNode, hidden: integer, out_of_date: integer}",
)
def _publish_versions_dependencies(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return engine.dependencies(p["record_id"], p["direction"], p["depth"])


@method(
    "publish_versions.closure",
    "Every dependency of a work version or publish version, each once: every record its "
    "inputs reach, transitively, and their files (project-relative and absolute path, "
    "sha256, size). Cycles are marked, missing, deleted and purged inputs reported, "
    "records you cannot read counted in hidden. Index lookups only; verify hashes the "
    "files on disk too.",
    (
        HANDLE,
        Param("record_id", "id"),
        Param("files", "boolean", required=False, default=True),
        Param("verify", "boolean", required=False, default=False),
    ),
    result="{root, records: ClosureRecord[], files: ClosureFile[], missing, cycles, "
    "hidden: integer, totals}",
)
def _publish_versions_closure(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return engine.dependency_closure(p["record_id"], files=p["files"], verify=p["verify"])


@method(
    "publish_versions.tracked_inputs",
    "The inputs a work version or publish version stands for now: recorded at its save, "
    "plus ingests recorded since, minus removals; each with its sources (carried, ingest, "
    "stamp, path, ...) and in_scene.",
    (HANDLE, Param("record_id", "id")),
    result="{inputs: TrackedInput[]}",
)
def _publish_versions_tracked_inputs(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh_for_read()
        return {"inputs": engine.tracked_inputs(p["record_id"])}


@method(
    "work_versions.record_ingest",
    "Record that a publish version (or a work version, unprotected) was brought into the "
    "scene of a work version through Tik Manager, for a tool or application with no "
    "Tik Manager integration of its own. Its next work version and publish carry it.",
    (
        HANDLE,
        Param("work_version_id", "id"),
        Param("input_id", "id"),
        Param("mode", "string", required=False, default=""),
        Param("role", "string", required=False, default=""),
        Param("route", "string", required=False, default="sidecar"),
    ),
    result="Record | null (the input annotation; null when already recorded)",
)
def _work_versions_record_ingest(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(
            engine.record_ingest(
                p["work_version_id"],
                p["input_id"],
                route=p["route"] or "sidecar",
                mode=p["mode"] or "",
                role=p["role"] or "",
            )
        )


@method(
    "work_versions.record_removal",
    "Record that an input was taken out of a work version's scene: its next work version "
    "no longer carries it.",
    (
        HANDLE,
        Param("work_version_id", "id"),
        Param("input_id", "id"),
        Param("route", "string", required=False, default="sidecar"),
    ),
    result="Record | null (null when the work version does not have it)",
)
def _work_versions_record_removal(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(
            engine.record_removal(
                p["work_version_id"], p["input_id"], route=p["route"] or "sidecar"
            )
        )


@method(
    "publish_versions.verify",
    "Re-hash a publish version package against its record and manifest.",
    (HANDLE, Param("publish_version_id", "id")),
    result="{ok: boolean, problems: string[]}",
)
def _publish_versions_verify(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        problems = engine.verify_publish_version(p["publish_version_id"])
    return {"ok": not problems, "problems": problems}


@method(
    "publish_versions.headless",
    "Publish a work version without its DCC open (TM5-109): its scene opens in the DCC's "
    "batch interpreter (mayapy, hython...) and the category's (or the named) workflow runs "
    "with the same validators, extracts, gates and hooks as the DCC's Publish button.",
    (
        HANDLE,
        Param("work_version_id", "id"),
        Param("workflow", "string", required=False, nullable=True, default=None),
        Param("notes", "string", required=False, default=""),
        Param(
            "ignore",
            "object",
            required=False,
            default={},
            description="{plugin: reason}: failed checks that may be ignored, and why.",
        ),
        Param("skip", "array", required=False, default=[], description="Optional extracts."),
        Param("python", "string", required=False, nullable=True, default=None),
    ),
    result="{ok, message, details: string[], publish_version_id, number, steps, returncode}",
)
def _publish_versions_headless(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.headless import HeadlessError, publish_headless

    project, engine = _engine(api, p)
    with project.lock:
        engine.authorize("publish", p["work_version_id"])
    try:
        done = publish_headless(
            engine,
            p["work_version_id"],
            workflow=p["workflow"],
            notes=p["notes"],
            ignore={str(k): str(v) for k, v in (p["ignore"] or {}).items()},
            skip=[str(s) for s in p["skip"] or ()],
            python=p["python"],
        )
    except HeadlessError as exc:
        raise InvalidParams(str(exc)) from None
    with project.lock:
        engine.refresh()
    return {
        "ok": done.ok,
        "message": done.message,
        "details": [f"Warning: {w}" for w in done.warnings]
        + list(done.result.get("details") or []),
        "publish_version_id": done.result.get("publish_version_id"),
        "number": done.result.get("number"),
        "steps": list(done.result.get("steps") or []),
        "returncode": done.returncode,
    }


# annotations.* ----------------------------------------------------------------
@method(
    "annotations.set",
    "Write one annotation (label, status, note, tag or deleted) on a record.",
    (
        HANDLE,
        Param("target_id", "id"),
        Param("field", "string", enum=tuple(sorted(ANNOTATION_FIELDS - RESERVED_FIELDS))),
        Param(
            "value",
            "any",
            nullable=True,
            description="label: non-empty string; status/note: string or null; "
            "tag: string or string[]; deleted: boolean.",
        ),
    ),
    result="Record (the annotation)",
)
def _annotations_set(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(engine.annotate(p["target_id"], p["field"], p["value"]))


@method(
    "annotations.list",
    "Every annotation of one field on a record (notes are a log; read them here). The "
    "field is one of the annotation fields or metadata.<key> (a metadata key's history).",
    (
        HANDLE,
        Param("target_id", "id"),
        Param("field", "string"),
    ),
    result="{records: Record[]}",
)
def _annotations_list(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    if not is_annotation_field(p["field"]):
        raise InvalidParams(
            f"field must be one of {', '.join(sorted(ANNOTATION_FIELDS))}, metadata.<key> "
            "or tracker.<name>"
        )
    project, engine = _engine(api, p)
    with project.lock:
        engine.authorize("read", p["target_id"])
        found = engine.index.annotations(p["target_id"], p["field"])
    return _records(sorted(found, key=lambda r: r.id))


# conflicts.* -------------------------------------------------------------------
@method(
    "conflicts.list",
    "Fields edited at the same time by people who had not seen each other's change "
    "(docs/decisions/0003): each with every competing value, who wrote it, which one is "
    "shown and a plain-language sentence. For one record, everything under it (subtree), "
    "or the whole project (record_id null).",
    (
        HANDLE,
        Param("record_id", "id", required=False, nullable=True),
        Param(
            "subtree",
            "boolean",
            required=False,
            default=False,
            description="Also the records under record_id.",
        ),
    ),
    result="{conflicts: Conflict[]}",
)
def _conflicts_list(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        found = engine.conflicts(p["record_id"], subtree=bool(p["subtree"]))
    return {"conflicts": [c.to_dict() for c in found]}


@method(
    "conflicts.resolve",
    "Keep one of a conflicted field's competing values: writes it again as an ordinary "
    "annotation (the annotate path, editing rules included), which supersedes them all.",
    (
        HANDLE,
        Param("target_id", "id"),
        Param("field", "string", description="An annotation field or metadata.<key>."),
        Param("annotation_id", "id", description="The chosen value's annotation_id."),
    ),
    result="Record (the new annotation)",
)
def _conflicts_resolve(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    if not is_annotation_field(p["field"]):
        raise InvalidParams(
            f"field must be one of {', '.join(sorted(ANNOTATION_FIELDS))}, metadata.<key> "
            "or tracker.<name>"
        )
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(engine.resolve_conflict(p["target_id"], p["field"], p["annotation_id"]))


def _conflicted_fields(
    engine: Engine, target_ids: Iterable[str] | None = None
) -> dict[str, list[str]]:
    """Target id -> its conflicted fields, sorted (cheap: one index pass), for the whole
    project or only ``target_ids``."""
    out: dict[str, list[str]] = {}
    for target_id, field_name in engine.index.conflicted_fields(target_ids):
        out.setdefault(target_id, []).append(field_name)
    return out


# create.* ---------------------------------------------------------------------
@method(
    "create.project",
    "Create the project record in an opened (usually empty) project folder.",
    (
        HANDLE,
        Param("name", "string"),
        Param("settings", "object", required=False, nullable=True),
        Param("personal", "boolean", required=False, default=False),
    ),
    result="Record",
)
def _create_project(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        record = engine.create_project(p["name"], p["settings"], personal=bool(p["personal"]))
        return record_dict(record)


@method(
    "create.subproject",
    "Create a subproject under a project or subproject.",
    (
        HANDLE,
        Param("parent_id", "id"),
        Param("name", "string"),
        Param(
            "subproject_type",
            "string",
            description="asset, sequence, shot, ..., global or a studio type",
        ),
        OVERRIDE_LOCK,
    ),
    result="Record",
)
def _create_subproject(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock, _unlocked(engine, p):
        return record_dict(
            engine.create_subproject(p["parent_id"], p["name"], p["subproject_type"])
        )


@method(
    "create.tasks",
    "Create the same task (name and categories) under several subprojects or the project "
    "at once (TM4's New Task for a multiple selection). Every parent is checked before "
    "anything is written: one refusal writes nothing and lists each parent's problem.",
    (
        HANDLE,
        Param("parent_ids", "array", description="subproject or project ids"),
        Param("name", "string"),
        Param(
            "categories",
            "array",
            required=False,
            default=[],
            description="Category names to create in each task (Model, Rig, ...).",
        ),
        OVERRIDE_LOCK,
    ),
    result="{tasks: Record[]}",
)
def _create_tasks(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    categories = p["categories"]
    if not all(isinstance(c, str) for c in categories):
        raise InvalidParams("categories must be strings")
    if not all(isinstance(i, str) and i for i in p["parent_ids"]):
        raise InvalidParams("parent_ids must be record ids")
    project, engine = _engine(api, p)
    with project.lock, _unlocked(engine, p):
        made = engine.create_tasks(p["parent_ids"], p["name"], categories)
        return {"tasks": [record_dict(r) for r in made]}


@method(
    "create.task",
    "Create a task under a subproject or project, with its first categories.",
    (
        HANDLE,
        Param("parent_id", "id"),
        Param("name", "string"),
        Param(
            "categories",
            "array",
            required=False,
            default=[],
            description="Category names to create in the task (Model, Rig, ...).",
        ),
        OVERRIDE_LOCK,
    ),
    result="Record (the task)",
)
def _create_task(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    categories = p["categories"]
    if not all(isinstance(c, str) for c in categories):
        raise InvalidParams("categories must be strings")
    project, engine = _engine(api, p)
    with project.lock, _unlocked(engine, p):
        return record_dict(engine.create_task(p["parent_id"], p["name"], categories))


@method(
    "create.category",
    "Create a category (Model, Rig, ...) in a task.",
    (HANDLE, Param("task_id", "id"), Param("name", "string"), OVERRIDE_LOCK),
    result="Record",
)
def _create_category(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock, _unlocked(engine, p):
        return record_dict(engine.create_category(p["task_id"], p["name"]))


@method(
    "create.work",
    "Create a work (one artist stream of scene files in one DCC) in a category. It is "
    "named <task>_<category>_<name>, as TM4 names works.",
    (
        HANDLE,
        Param("category_id", "id"),
        Param("name", "string", description="What the artist typed; may be empty."),
        Param("dcc", "string"),
    ),
    result="Record",
)
def _create_work(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(engine.create_work(p["category_id"], p["name"], p["dcc"]))


# structure.* and subproject.* ---------------------------------------------------
def _unlocked(engine, p: dict[str, Any]):
    """``engine.override_lock`` when the call gives ``override_lock`` (a reason)."""
    reason = p.get("override_lock")
    return engine.override_lock(reason) if reason else contextlib.nullcontext()


@method(
    "structure.rename",
    "Rename a subproject, task or category: a label annotation. Folders on disk keep the "
    "name the record was created with. The label must be a usable name and unique among "
    "the live siblings of the same kind (case-insensitive).",
    (HANDLE, Param("record_id", "id"), Param("label", "string"), OVERRIDE_LOCK),
    result="Record (the label annotation)",
)
def _structure_rename(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock, _unlocked(engine, p):
        return record_dict(engine.rename(p["record_id"], p["label"]))


@method(
    "structure.delete",
    "Delete a subproject, task or category: a deleted annotation. It and everything under "
    "it leave the tree; no file on disk is touched. structure.restore undoes it.",
    (
        HANDLE,
        Param("record_id", "id"),
        OVERRIDE_LOCK,
        DELETE_REASON,
    ),
    result="Record (the deleted annotation)",
)
def _structure_delete(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock, _unlocked(engine, p):
        return record_dict(engine.delete(p["record_id"], p["reason"]))


@method(
    "structure.restore",
    "Restore a deleted subproject, task or category. Refused (ParentDeleted) while a record "
    "above it is deleted, and (NameCollision) when a live sibling of the same kind has "
    "taken its label.",
    (
        HANDLE,
        Param("record_id", "id"),
        OVERRIDE_LOCK,
        WITH_PARENTS,
    ),
    result="Record (the deleted=false annotation)",
)
def _structure_restore(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock, _unlocked(engine, p):
        return record_dict(engine.restore(p["record_id"], p["with_parents"]))


@method(
    "subproject.set_type",
    "Change a subproject's type (asset, shot, ...): a subproject_type annotation.",
    (HANDLE, Param("subproject_id", "id"), Param("subproject_type", "string")),
    result="Record (the subproject_type annotation)",
)
def _subproject_set_type(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(engine.set_subproject_type(p["subproject_id"], p["subproject_type"]))


@method(
    "records.omit",
    "Omit a task, work or publish (TM4's soft hide): a status annotation, with the reason "
    "as a note. The author of a work omits it with write_work_versions; anyone else needs "
    "review. With publish.omitted_closes the engine then refuses new works, work versions "
    "and publishes there (PermissionDenied, type Omitted).",
    (
        HANDLE,
        Param("record_id", "id"),
        DELETE_REASON,
    ),
    result="Record (the status annotation)",
)
def _records_omit(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(engine.omit(p["record_id"], p["reason"]))


@method(
    "records.replace_thumbnail",
    "Make an image a work or publish version's thumbnail (TM5-151): copied in beside the "
    "original, never over it, and named by a thumbnail annotation. The version's author, "
    "or anyone with review. source says where it came from: viewport, screen or file.",
    (
        HANDLE,
        Param("record_id", "id"),
        Param("source_path", "string"),
        Param("source", "string", required=False, default="file", enum=SOURCES),
    ),
    result="{path, abs_path, annotation: Record}",
)
def _records_replace_thumbnail(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        annotation = engine.replace_thumbnail(p["record_id"], p["source_path"], p["source"])
        path = annotation.body["value"]["path"]
        return {
            "path": path,
            "abs_path": str(engine.ctx.abs_path(path)),
            "annotation": record_dict(annotation),
        }


@method(
    "records.thumbnails",
    "Every thumbnail a work or publish version had, the current one first, with who "
    "captured it, when and how (saved, published, viewport, screen or file).",
    (HANDLE, Param("record_id", "id")),
    result="{thumbnails: {path, abs_path, exists, by, at, source, current}[]}",
)
def _records_thumbnails(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh_for_read()
        out = []
        for entry in engine.thumbnail_history(p["record_id"]):
            found = _project_file(engine, entry["path"], True)
            out.append(
                {
                    **{k: v for k, v in entry.items() if k != "annotation_id"},
                    "abs_path": found["abs_path"] if found else None,
                    "exists": bool(found and found["exists"]),
                }
            )
        return {"thumbnails": out}


@method(
    "records.previews",
    "A work or publish version's previews (TM5-152), the newest first: each run's label, "
    "who made it and when, whether the scene had unsaved changes, its settings, the movies "
    "to play and its image sequences.",
    (HANDLE, Param("record_id", "id")),
    result="{previews: {label, by, at, modified, settings, folder, movies, sequences}[]}",
)
def _records_previews(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh_for_read()
        return {"previews": [_preview_dict(engine, e) for e in engine.previews_of(p["record_id"])]}


def _preview_dict(engine: Engine, entry: dict[str, Any]) -> dict[str, Any]:
    def where(rel: Any) -> str | None:
        found = _project_file(engine, rel, False)
        return found["abs_path"] if found else None

    return {
        "label": entry["label"],
        "by": entry["by"],
        "at": entry["at"],
        "modified": entry["modified"],
        "settings": entry["settings"],
        "folder": where(entry["folder"]),
        "movies": [
            {"path": m, "abs_path": where(m), "exists": bool(_existing(engine, m))}
            for m in entry["movies"]
        ],
        "sequences": [
            {
                **s,
                "abs_folder": where(s["folder"]),
                "abs_first_file": where(s["first_file"]),
                "exists": bool(_existing(engine, s["first_file"])),
            }
            for s in entry["sequences"]
        ],
    }


@method(
    "records.delete_impact",
    "What deleting a record hides, before anyone confirms it: the live subprojects, "
    "tasks, categories, works, work versions and publish versions under it.",
    (HANDLE, Param("record_id", "id")),
    result="{counts: {subproject, task, category, work, work_version, publish_version}}",
)
def _records_delete_impact(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh_for_read()
        return {"counts": engine.delete_impact(p["record_id"])}


@method(
    "purge.plan",
    "What purging would remove from disk: each record deleted on its own, deleted more "
    "than older_than_days ago, with its files, sizes, who still uses it and which is LIVE "
    "(a dry run). An owner sees everything; anyone else only their own unpublished work.",
    (
        HANDLE,
        Param("under_id", "id", required=False, nullable=True, default=None),
        Param("older_than_days", "number", required=False, nullable=True, default=None),
    ),
    result="{items: PurgeItem[], size: number}",
)
def _purge_plan(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine.purge import plan

    project, engine = _engine(api, p)
    with project.lock:
        items = plan(engine, p["under_id"], p["older_than_days"])
    return {"items": [i.to_dict() for i in items], "size": sum(i.size for i in items)}


@method(
    "purge.run",
    "Remove the files of these deleted records from disk and record what went (a purged "
    "annotation with each file's sha256 and size). They can no longer be restored. Items "
    "other versions still use are left alone (blocked) unless allow_used.",
    (
        HANDLE,
        Param("record_ids", "array"),
        Param("older_than_days", "number", required=False, nullable=True, default=None),
        Param(
            "allow_used",
            "boolean",
            required=False,
            default=False,
            description="Purge items other versions still use (they are blocked otherwise).",
        ),
    ),
    result="PurgeResult",
)
def _purge_run(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine.purge import purge

    project, engine = _engine(api, p)
    ids = _ids(p["record_ids"])
    with project.lock:
        return purge(
            engine, ids, older_than_days=p["older_than_days"], allow_used=p["allow_used"]
        ).to_dict()


def _ids(value: Any) -> list[str]:
    if not isinstance(value, list) or not value or not all(isinstance(i, str) for i in value):
        raise InvalidParams("record_ids must be a non-empty list of ids")
    return value


@method(
    "purge.preview",
    "What Delete Permanently would remove for these works, work versions or publish "
    "versions, deleted or not: files and sizes, who still uses them (used_by) and which "
    "publish version is LIVE (live). Writes nothing. Refused when the person may not purge "
    "one of them (their own unpublished work, else an owner's).",
    (HANDLE, Param("record_ids", "array")),
    result="{items: PurgeItem[], size: number}",
)
def _purge_preview(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine.purge import preview

    project, engine = _engine(api, p)
    ids = _ids(p["record_ids"])
    with project.lock:
        items = preview(engine, ids)
    return {"items": [i.to_dict() for i in items], "size": sum(i.size for i in items)}


@method(
    "purge.delete_permanently",
    "Delete (keeping the reason) and purge these records at once: their files leave the "
    "disk, they can no longer be restored, and their names are free for new records "
    "(project.tree leaves them out). Refused while other versions use them unless "
    "allow_used.",
    (
        HANDLE,
        Param("record_ids", "array"),
        Param("reason", "string", required=False, default=""),
        Param("allow_used", "boolean", required=False, default=False),
    ),
    result="PurgeResult",
)
def _purge_delete_permanently(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine.purge import delete_permanently

    project, engine = _engine(api, p)
    ids = _ids(p["record_ids"])
    with project.lock:
        return delete_permanently(engine, ids, p["reason"], allow_used=p["allow_used"]).to_dict()


@method(
    "records.revive",
    "Revive an omitted task, work or publish: a status annotation with value null.",
    (HANDLE, Param("record_id", "id")),
    result="Record (the status annotation)",
)
def _records_revive(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(engine.revive(p["record_id"]))


# works.*, versions and notes --------------------------------------------------
@method(
    "works.create_from_file",
    "TM4's New Work from File and Save Folder as Work: copy a file or a folder in, verified "
    "by sha256, as v001 of a new work in a category (or as the next work version of the "
    "live work with that name and DCC). The DCC comes from the extension unless given; a "
    "folder or a file no DCC opens makes a standalone work.",
    (
        HANDLE,
        Param("category_id", "id"),
        Param("name", "string", description="What the artist typed; may be empty."),
        Param(
            "file_path",
            "string",
            description="Absolute path of the file or folder to copy in.",
        ),
        Param(
            "dcc",
            "string",
            required=False,
            nullable=True,
            description="maya, houdini, nuke, blender, standalone, ...; null: from the extension.",
        ),
        Param("notes", "string", required=False, default=""),
        Param("vendor", "string", required=False, default=""),
    ),
    result="{work: Record, work_version: Record, created: boolean}",
)
def _works_create_from_file(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        work, work_version, created = engine.create_work_from_file(
            p["category_id"],
            p["name"],
            p["file_path"],
            dcc=p["dcc"],
            notes=p["notes"],
            vendor=p["vendor"],
        )
    return {"work": work.to_dict(), "work_version": work_version.to_dict(), "created": created}


@method(
    "templates.scenes",
    "Scene templates for Work from Template (TM5-149): the project's, the studio's and the "
    "user's, winners first, each with where it came from; one that an earlier folder "
    "offers with the same label and DCC says which one shadows it.",
    (
        HANDLE,
        Param("dcc", "string", required=False, nullable=True, default=None),
        Param("category_id", "id", required=False, nullable=True, default=None),
    ),
    result="{templates: SceneTemplate[], folders: {scope, path, exists}[]}",
)
def _templates_scenes(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine.scene_templates import template_roots

    project, engine = _engine(api, p)
    with project.lock:
        found = engine.scene_templates(p["dcc"], p["category_id"])
        studio = engine.studio()
        roots = template_roots(engine.project_root, studio.folder if studio else None)
    return {
        "templates": [t.to_dict() for t in found],
        "folders": [{"scope": s, "path": str(r), "exists": r.is_dir()} for s, r in roots],
    }


@method(
    "works.create_from_template",
    "Start a work from a scene template: its file copied in, verified by sha256, as v001 "
    "of a new work in a category (or the next work version of the live work with that name "
    "and DCC). The work version's delivery names the template.",
    (
        HANDLE,
        Param("category_id", "id"),
        Param("template_id", "string"),
        Param("name", "string", required=False, default=""),
        Param("notes", "string", required=False, default=""),
    ),
    result="{work: Record, work_version: Record, created: boolean}",
)
def _works_create_from_template(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        work, work_version, created = engine.create_work_from_template(
            p["category_id"], p["template_id"], p["name"], p["notes"]
        )
    return {"work": work.to_dict(), "work_version": work_version.to_dict(), "created": created}


@method(
    "works.direct_publish",
    "TM4's Direct Publish: a file or folder becomes a work version (copied in, verified by "
    "sha256) and its snapshot publish in one step, through the category's validators that "
    "need no DCC (the selected publish workflow's checks when a workflow file is selected) "
    "and the publish gates. Notes are required.",
    (
        HANDLE,
        Param("category_id", "id"),
        Param("name", "string", description="What the artist typed; may be empty."),
        Param("file_path", "string", description="Absolute path of the file or folder."),
        Param("notes", "string"),
        Param("dcc", "string", required=False, nullable=True),
        Param("vendor", "string", required=False, default=""),
    ),
    result="{work: Record, work_version: Record, publish_version: Record, validations}",
)
def _works_direct_publish(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine.gates import check_validations
    from tik_manager5.engine.works import STANDALONE, dcc_for_file
    from tik_manager5.standalone import validate_file

    project, engine = _engine(api, p)
    if not str(p["notes"]).strip():
        raise ValueError("say what this delivery is: a direct publish needs notes")
    # Check the delivery before anything is copied, so a refused one leaves nothing behind.
    source = Path(p["file_path"])
    dcc = p["dcc"] or (STANDALONE if source.is_dir() else dcc_for_file(source))
    validations = validate_file(engine, p["category_id"], source, dcc=dcc, name=p["name"])
    if validations is not None:
        check_validations(validations, *engine.required_of(p["category_id"]))
    with project.lock:
        work, work_version, record = engine.direct_publish(
            p["category_id"],
            p["name"],
            p["file_path"],
            p["notes"],
            dcc=p["dcc"],
            vendor=p["vendor"],
            validations=validations,
        )
    return {
        "work": work.to_dict(),
        "work_version": work_version.to_dict(),
        "publish_version": record.to_dict(),
        "validations": validations,
    }


@method(
    "publish_versions.snapshot",
    "TM4's Publish Snapshot: publish a work version's file or folder as it is, with no "
    "DCC, through the category's validators that need no DCC (the selected publish "
    "workflow's checks when a workflow file is selected) and the publish gates. "
    "Notes are required.",
    (HANDLE, Param("work_version_id", "id"), Param("notes", "string")),
    result="{publish_version: Record, validations: object[] | null}",
)
def _publish_versions_snapshot(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    return _snapshot(project, engine, p["work_version_id"], p["notes"])


def _snapshot(project, engine: Engine, work_version_id: str, notes: str) -> dict[str, Any]:
    from tik_manager5.standalone import standalone_validations

    validations = standalone_validations(engine, work_version_id)
    with project.lock:
        record = engine.publish_snapshot(work_version_id, notes, validations)
    return {"publish_version": record.to_dict(), "validations": validations}


@method(
    "works.rename",
    "Rename a work: a label annotation. Its folder and files keep the name it was created "
    "with. Unique among the live works of the same DCC in the category.",
    (HANDLE, Param("work_id", "id"), Param("label", "string")),
    result="Record (the label annotation)",
)
def _works_rename(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(engine.rename_work(p["work_id"], p["label"]))


@method(
    "works.delete",
    "Delete a work: a deleted annotation. It, its work versions and its publish leave "
    "listings; no file is touched.",
    (HANDLE, Param("work_id", "id"), DELETE_REASON),
    result="Record (the deleted annotation)",
)
def _works_delete(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(engine.delete_work(p["work_id"], p["reason"]))


@method(
    "works.restore",
    "Restore a deleted work. Refused (ParentDeleted) under a deleted category, task or "
    "subproject, and (NameCollision) when a live work of the same DCC took its label.",
    (
        HANDLE,
        Param("work_id", "id"),
        WITH_PARENTS,
    ),
    result="Record (the deleted=false annotation)",
)
def _works_restore(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(engine.restore_work(p["work_id"], p["with_parents"]))


def _version_method(kind_label: str, verb: str):
    def run(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
        project, engine = _engine(api, p)
        record_id = p[f"{kind_label}_id"]
        with project.lock:
            if engine.get(record_id).kind != kind_label:
                raise WrongKind(f"{record_id} is not a {kind_label}")
            if verb == "delete":
                return record_dict(engine.delete_version(record_id, p["reason"]))
            return record_dict(engine.restore_version(record_id, p["with_parents"]))

    return run


for _kind in ("work_version", "publish_version"):
    _words = _kind.replace("_", " ")
    method(
        f"{_kind}s.delete",
        f"Delete a {_words}: a deleted annotation. It leaves listings (unless "
        "include_deleted); its files stay on disk.",
        (HANDLE, Param(f"{_kind}_id", "id"), DELETE_REASON),
        result="Record (the deleted annotation)",
    )(_version_method(_kind, "delete"))
    method(
        f"{_kind}s.restore",
        f"Restore a deleted {_words}. Refused (ParentDeleted) while its work or anything "
        "above it is deleted.",
        (
            HANDLE,
            Param(f"{_kind}_id", "id"),
            WITH_PARENTS,
        ),
        result="Record (the deleted=false annotation)",
    )(_version_method(_kind, "restore"))
del _kind, _words


@method(
    "publish_versions.set_live",
    "Make a publish version the live one of its publish, forward or back (TM4's Set Live). "
    "The next publish makes the new publish version live. A live_set annotation records "
    "who did it first.",
    (
        HANDLE,
        Param("publish_version_id", "id"),
        Param(
            "reason",
            "string",
            required=False,
            default="",
            description="Why, kept in the attributed annotation (History).",
        ),
    ),
    result="Record (the live publish version)",
)
def _publish_versions_set_live(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(
            engine.set_live_publish_version(p["publish_version_id"], p.get("reason") or "")
        )


@method(
    "notes.add",
    "Edit the notes of a work version or publish version: a note annotation. Notes are a "
    "log; the earlier text stays in notes.list.",
    (HANDLE, Param("record_id", "id"), Param("text", "string")),
    result="Record (the note annotation)",
)
def _notes_add(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(engine.add_note(p["record_id"], p["text"]))


@method(
    "notes.list",
    "The notes log of a work version or publish version: the notes it was saved with, then "
    "every edit. current marks the text to show.",
    (HANDLE, Param("record_id", "id")),
    result="{notes: NoteEntry[]}",
)
def _notes_list(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh_for_read()
        return {"notes": engine.notes_of(p["record_id"])}


# metadata.* ---------------------------------------------------------------------
@method(
    "metadata.get",
    "The metadata a record sees (TM4's fps, resolution, start_frame, end_frame, mode and "
    "custom keys): each key's value from the nearest record up the tree that sets it, with "
    "that record, whether it is set on this record (overridden) and what it would inherit "
    "without it. Categories, works and versions see their task's. Also the project's known "
    "keys (definitions) for an editor.",
    (HANDLE, Param("record_id", "id")),
    result="ResolvedMetadata",
)
def _metadata_get(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return engine.metadata(p["record_id"]).to_dict()


@method(
    "metadata.set",
    "Set (override) one key on a project, subproject or task: a metadata.<key> annotation. "
    "Give value (JSON) or text (what a person typed: 25, 1920x1080, true...), not both.",
    (
        HANDLE,
        Param("record_id", "id"),
        Param("key", "string"),
        Param("value", "any", required=False, nullable=True),
        Param("text", "string", required=False, nullable=True),
    ),
    result="Record (the metadata annotation)",
)
def _metadata_set(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    if (p["value"] is None) == (p["text"] is None):
        raise InvalidParams("metadata.set needs exactly one of value and text")
    project, engine = _engine(api, p)
    with project.lock:
        if p["text"] is not None:
            return record_dict(engine.set_metadata_text(p["record_id"], p["key"], p["text"]))
        return record_dict(engine.set_metadata(p["record_id"], p["key"], p["value"]))


@method(
    "metadata.unset",
    "Remove a record's own value of a key (a null metadata.<key> annotation): it inherits "
    "again, TM4's reset to the parent's value.",
    (HANDLE, Param("record_id", "id"), Param("key", "string")),
    result="Record (the metadata annotation)",
)
def _metadata_unset(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(engine.unset_metadata(p["record_id"], p["key"]))


# Hub views --------------------------------------------------------------------
#: Record kinds ``project.tree`` returns: everything above work versions and publish versions.
TREE_KINDS = ("project", "subproject", "task", "category", "work", "publish")


def _type_of(record: Record, index=None) -> str:
    body = record.body
    if record.kind == "subproject" and index is not None:
        value = index.value(record.id, "subproject_type", body.get("subproject_type"))
        if isinstance(value, str):
            return value
    for key in ("subproject_type", "dcc"):
        value = body.get(key)
        if isinstance(value, str):
            return value
    return ""


def _project_file(
    engine: Engine,
    rel_path: Any,
    check: bool = True,
    folder: bool = False,
    record: Record | None = None,
) -> dict[str, Any] | None:
    """``{abs_path, exists}`` for a project-relative POSIX path, or None when the path
    is empty or would leave the project root (``folder``: the path is a bundle's folder).
    Unchecked, ``exists`` is None: no file system call, which matters for hundreds of
    versions on a share. With the version's ``record``, checked, the path is where this
    machine reads it: its local copy when it holds one (decision 0014)."""
    if not isinstance(rel_path, str) or not rel_path.strip():
        return None
    # Plain strings, not Path objects: a list of hundreds of versions calls this twice a
    # row, and pathlib's parents and comparisons cost more than the rest of the row.
    target = os.path.abspath(engine.ctx.abs_path(rel_path))
    if not _inside(os.path.abspath(engine.project_root), target):
        return None
    if record is not None and check:
        target = os.path.abspath(engine.ctx.file_path(record, rel_path))
    elif record is not None:  # unchecked: where the records say, no file system call
        target = os.path.abspath(engine.local.expected_path(record, rel_path))
    exists = (os.path.isdir(target) if folder else os.path.isfile(target)) if check else None
    return {"abs_path": target, "exists": exists}


def _inside(root: str, target: str) -> bool:
    """``target`` is ``root`` or under it (both absolute and normalised), compared as the
    OS compares paths (case-insensitively on Windows)."""
    root, target = os.path.normcase(root), os.path.normcase(target)
    if target == root:
        return True
    prefix = root if root.endswith(os.sep) else root + os.sep
    return target.startswith(prefix)


def _existing(engine: Engine, rel_path: Any, check: bool = True) -> str | None:
    """The absolute path of ``rel_path`` when the file exists (or, unchecked, when set)."""
    found = _project_file(engine, rel_path, check)
    return found["abs_path"] if found and found["exists"] is not False else None


def _readable(engine: Engine, record_id: str) -> bool:
    try:
        engine.authorize("read", record_id)
    except PermissionDenied:
        return False
    return True


@method(
    "files.exist",
    "Which of these absolute paths are existing files, or folders (a bundle element): for "
    "checking only what is on screen (the selected version's scene, the thumbnails in "
    "view) after a details call with check_files false. Paths outside the project, and "
    "the project root itself, are reported false without a look.",
    (HANDLE, Param("paths", "array", description="absolute file paths")),
    result="{exists: {[path: string]: boolean}}",
)
def _files_exist(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    _project, engine = _engine(api, p)
    root = Path(os.path.abspath(engine.project_root))
    local = engine.local._area_if_any()  # files in this machine's Local Cache Folder
    area = Path(os.path.abspath(local.root)) if local is not None else None
    out: dict[str, bool] = {}
    for raw in p["paths"]:
        if not isinstance(raw, str) or not raw:
            continue
        target = Path(os.path.abspath(raw))
        inside = root in target.parents or (area is not None and area in target.parents)
        # One stat (a file or a folder: a bundle), a round trip on the share.
        out[raw] = bool(inside and target.exists())
    return {"exists": out}


@method(
    "project.tree",
    "Every project, subproject, task, category, work and publish in one call, with current "
    "labels: enough to draw the whole browser tree without one round trip per node.",
    (HANDLE, Param("include_deleted", "boolean", required=False, default=False)),
    result="{nodes: TreeNode[]}",
)
def _project_tree(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    nodes: list[dict[str, Any]] = []
    with project.lock:
        engine.refresh_for_read()
        index = engine.index
        records = [r for kind in TREE_KINDS for r in index.records(kind)]
        conflicted = _conflicted_fields(engine)
        hidden: dict[str, bool] = {}

        def under_deleted(record_id: str) -> bool:
            """The record or one above it is deleted (memoized walk up the tree)."""
            if record_id in hidden:
                return hidden[record_id]
            hidden[record_id] = False  # guards against a parent cycle in bad data
            found = index.find(record_id)
            if found is None:
                answer = False
            elif index.is_deleted(record_id):
                answer = True
            else:
                parent_id = index.parent_of(record_id)  # where a move put it (TM5-171)
                answer = parent_id is not None and under_deleted(parent_id)
            hidden[record_id] = answer
            return answer

        gone: dict[str, bool] = {}

        def under_erased(record_id: str) -> bool:
            """The record or one above it was deleted permanently: it is left out even
            with include_deleted, as if it never existed (its name is free again)."""
            if record_id in gone:
                return gone[record_id]
            gone[record_id] = False
            if not under_deleted(record_id):
                answer = False
            elif erased(index, record_id):
                answer = True
            else:
                parent_id = index.parent_of(record_id)
                answer = parent_id is not None and under_erased(parent_id)
            gone[record_id] = answer
            return answer

        kinds = task_kinds(index)
        assignees = task_assignees(engine)
        ranks: dict[str, dict[str, int]] = {}

        def category_rank(task_id: str, category_id: str) -> int:
            """The category's place in its task's order (``category_order``, TM5-171)."""
            if task_id not in ranks:
                ordered = index.children(task_id, "category", include_deleted=True)
                ranks[task_id] = {c.id: i for i, c in enumerate(ordered)}
            return ranks[task_id].get(category_id, 0)

        projects = index.records("project")
        owner = engine.projects.structure_owner(projects[0].id) if projects else None
        owner_label = TRACKERS[owner].label if owner in TRACKERS else (owner or "")
        for record in sorted(records, key=lambda r: r.id):
            deleted = index.is_deleted(record.id)
            if under_deleted(record.id) and (not p["include_deleted"] or under_erased(record.id)):
                continue
            if not _readable(engine, record.id):
                continue
            node = {
                "id": record.id,
                "kind": record.kind,
                "parent_id": index.parent_of(record.id),
                "name": str(record.body.get("name", "")),
                "label": index.label(record.id),
                "type": _type_of(record, index),
                "status": index.status(record.id),
                "deleted": deleted,
                "conflicts": conflicted.get(record.id, []),
                "trackers": _tracker_links(index, record),
                "locked_by": _locked_by(index, record, owner, owner_label),
                "omitted": omitted_info(index, record.id) if record.kind in OMIT_KINDS else None,
                "deleted_info": deleted_info(index, record.id) if deleted else None,
                "created_by": record.created_by,
            }
            if record.kind in ("subproject", "task") and node["parent_id"] != record.parent_id:
                node["created_under"] = record.parent_id  # moved (TM5-171)
            if record.kind == "category":
                node["order"] = category_rank(record.parent_id or "", record.id)
            if record.kind == "task":
                node["task_kind"] = kinds.get(record.id, "global")
                node["assignees"] = assignees.get(record.id, [])
                node["task_status"] = task_status(index, record.id)  # TM5-176
            elif record.kind == "work":
                # From the index, never a file: hundreds of versions stay one lookup.
                versions = index.work_versions(record.id)
                node["version_count"] = len(versions)
                node["latest_number"] = int(versions[-1].body.get("number", 0)) if versions else 0
                # Who saved its versions: "Mine" lists a work you saved to, not only made.
                node["version_authors"] = sorted({v.created_by for v in versions})
            elif record.kind == "publish":
                node["version_count"] = len(index.publish_versions(record.id))
            nodes.append(node)
    return {"nodes": nodes}


def _locked_by(index, record: Record, owner: str | None, label: str) -> str:
    """The tracker that owns this subproject, task or category (TM5-145): the project's
    structure is driven by it and the record is linked to it. Empty otherwise."""
    if owner is None or record.kind not in ("subproject", "task", "category"):
        return ""
    value = index.value(record.id, tracker_field(owner))
    return label if isinstance(value, dict) and value.get("id") else ""


def _tracker_links(index, record: Record) -> list[dict[str, Any]]:
    """The production trackers a tree node is linked to (``tracker.<name>`` annotations)."""
    if record.kind not in ("project", "subproject", "task", "category"):
        return []
    out = []
    for name, info in TRACKERS.items():
        value = index.value(record.id, tracker_field(name))
        if not isinstance(value, dict):
            continue
        if record.kind == "project":
            entity, tracker_id, shown = (
                "project",
                value.get("project_id"),
                value.get("project_name"),
            )
        else:
            entity, tracker_id, shown = value.get("entity"), value.get("id"), value.get("name")
        if tracker_id:
            entry = {
                "tracker": name,
                "label": info.label,
                "entity": str(entity or ""),
                "id": str(tracker_id),
                "name": str(shown or ""),
            }
            if record.kind == "project":
                entry["drives_structure"] = bool(value.get("drives_structure"))
            out.append(entry)
    return out


@method(
    "work_versions.details",
    "Work versions of a work (ordered by number) with the absolute scene path, whether the "
    "scene file exists, and the absolute thumbnail path when the image exists.",
    (
        HANDLE,
        Param("work_id", "id"),
        Param("include_deleted", "boolean", required=False, default=False),
        Param(
            "check_files",
            "boolean",
            required=False,
            default=True,
            description="false: no file system calls; scene_exists and element exists are "
            "null and thumbnail_path is set whenever a thumbnail was recorded (files.exist "
            "checks the ones on screen).",
        ),
    ),
    result="{work_versions: WorkVersionDetail[]}",
)
def _work_versions_details(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    check = bool(p["check_files"])
    out = []
    with project.lock:
        _require_kind(engine, p["work_id"], "work")
        engine.refresh_for_read()
        index = engine.index
        found = index.work_versions(p["work_id"], include_deleted=bool(p["include_deleted"]))
        conflicted = _conflicted_fields(engine, [r.id for r in found])
        # Where each file is, from records alone (decision 0014): one call for all the
        # rows, so the hubs' presence is read once, not once per unsent version.
        storage = engine.local.storage_state([r.id for r in found])
        live_inputs: dict[str, Any] = {}
        for work_version in found:
            scene = _project_file(
                engine,
                work_version.body.get("scene_path"),
                check,
                folder=bool(work_version.body.get("folder")),  # a folder work (TM5-107)
                record=work_version,
            )
            out.append(
                {
                    "record": work_version.to_dict(),
                    "abs_path": scene["abs_path"] if scene else None,
                    "scene_exists": (scene["exists"] if scene else False)
                    if not check
                    else bool(scene and scene["exists"]),
                    "thumbnail_path": _existing(
                        engine, current_thumbnail(index, work_version), check
                    ),
                    "status": index.status(work_version.id),
                    "deleted": index.is_deleted(work_version.id),
                    "deleted_info": deleted_info(index, work_version.id),
                    "published": bool(index.publish_versions_of_work_version(work_version.id)),
                    "inputs": _inputs_of(index, work_version),
                    "out_of_date": _out_of_date_count(engine, work_version, live_inputs),
                    "notes": engine.current_notes(work_version),
                    "notes_edited": bool(index.notes(work_version.id)),
                    "conflicts": conflicted.get(work_version.id, []),
                    "storage": storage.get(work_version.id),
                    "review": _review_summary(engine, work_version.id),
                    **_latest_preview(engine, previews_of(index, work_version)),
                    **_quick_checks(index, work_version),
                }
            )
    return {"work_versions": out}


def _quick_checks(index, work_version: Record) -> dict[str, Any]:
    """``checks``: what the fast validators found after the last save (TM5-108), with
    ``stale`` true when the scene was saved again since they ran; None when none ran."""
    found = index.value(work_version.id, "checks")
    if not isinstance(found, dict):
        return {"checks": None}
    current = index.value(work_version.id, "scene_sha256") or work_version.body.get("scene_sha256")
    checked = found.get("scene_sha256")
    return {"checks": {**found, "stale": bool(current and checked and current != checked)}}


def _review_summary(engine: Engine, version_id: str) -> dict[str, Any] | None:
    """How a version's review stands (TM5-200), or None when it was never sent: then this is
    one index lookup, and the review code is not imported."""
    if engine.index.value(version_id, "review") is None:
        return None
    from tik_manager5.engine.reviews import summary

    return summary(engine, version_id)


def _latest_preview(engine: Engine, previews: list[dict[str, Any]]) -> dict[str, Any]:
    """``previews`` (how many runs) and ``preview_media``: what Play Preview opens, the
    newest run's first movie, else its first image (absolute, unchecked)."""
    media = None
    if previews:
        latest = previews[0]
        rel = latest["movies"][0] if latest["movies"] else None
        if rel is None and latest["sequences"]:
            rel = latest["sequences"][0]["first_file"]
        found = _project_file(engine, rel, False) if rel else None
        media = found["abs_path"] if found else None
    return {"previews": len(previews), "preview_media": media}


def _out_of_date_count(engine: Engine, record: Record, live: dict[str, Any]) -> int:
    """How many of ``record``'s inputs are behind (``Engine.out_of_date``; TM5-173): the
    lists badge it. Read from the index and each input publish's live pointer, once per
    list (``live`` is shared by its rows)."""
    if not tracked_inputs(engine.index, record):
        return 0
    try:
        return len(engine.out_of_date(record.id, live=live))
    except Exception:  # a broken input never hides the version
        return 0


def _inputs_of(index, record: Record) -> list[dict[str, Any]]:
    """What a version stands for now (TM5-175: recorded inputs, plus ingests since its
    save, minus removals), each with its ``sources`` and ``in_scene`` (False: the DCC
    stamps and did not find it at the save)."""
    return [
        {**_input_dict(index, i), "sources": sources, "in_scene": in_scene(record, i)}
        for i, sources in tracked_inputs(index, record).items()
    ]


def _input_dict(index, input_id: Any) -> dict[str, Any]:
    source = index.find(input_id) if isinstance(input_id, str) else None
    publish = index.find(source.parent_id) if source and source.parent_id else None
    return {
        "id": input_id,
        "number": None if source is None else source.body.get("number"),
        "publish_id": None if publish is None else publish.id,
        "publish_label": None if publish is None else index.label(publish.id),
    }


def _element_dict(
    engine: Engine,
    element: Mapping[str, Any],
    entry: Any,
    check: bool = True,
    record: Record | None = None,
) -> dict[str, Any]:
    bundled = bool(element.get("bundled"))
    found = _project_file(engine, element.get("path"), check, folder=bundled, record=record)
    pieces = element.get("pieces") if isinstance(element.get("pieces"), Mapping) else {}
    return {
        "bundled": bundled,
        "pieces": {str(k): dict(v) for k, v in pieces.items() if isinstance(v, Mapping)},
        "role": str(element.get("role", "")),
        "path": str(element.get("path", "")),
        "abs_path": found["abs_path"] if found else None,
        "exists": (found["exists"] if found else False)
        if not check
        else bool(found and found["exists"]),
        "size": element.get("size"),
        "sha256": element.get("sha256"),
        "entry": element.get("role") == entry,
        # Frame sequences recorded at publish (TM5-166).
        "sequence": dict(element["sequence"])
        if isinstance(element.get("sequence"), Mapping)
        else None,
        "sequences": [dict(s) for s in element.get("sequences") or () if isinstance(s, Mapping)],
        "colorspace": str(element.get("colorspace") or ""),
        # What the element is (TM5-167); empty for publish versions made before it.
        "extension": str(element.get("extension") or ""),
        "extractor": str(element.get("extractor") or ""),
        "preview": bool(element.get("preview")),
        "files": element.get("files"),
        "pieces_from": str(element.get("pieces_from") or ""),
    }


@method(
    "publish_versions.details",
    "Publish versions of a work's publish (ordered by number) with element files resolved "
    "to absolute paths, their inputs named, and which one is live and which promoted. "
    "Empty (publish_id null) before the work's first publish.",
    (
        HANDLE,
        Param("work_id", "id"),
        Param("include_deleted", "boolean", required=False, default=False),
        Param(
            "check_files",
            "boolean",
            required=False,
            default=True,
            description="false: no file system calls; scene_exists and element exists are "
            "null and thumbnail_path is set whenever a thumbnail was recorded (files.exist "
            "checks the ones on screen).",
        ),
    ),
    result="{publish_id: Id | null, live_id: Id | null, promoted_id: Id | null, "
    "stable: {[branch]: {publish_version_id, number, path}}, "
    "publish_versions: PublishVersionDetail[]}",
)
def _publish_versions_details(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    check = bool(p["check_files"])
    out = []
    with project.lock:
        _require_kind(engine, p["work_id"], "work")
        engine.refresh_for_read()
        index = engine.index
        publish = engine.publish_of(p["work_id"])
        if publish is None:
            return {
                "publish_id": None,
                "live_id": None,
                "promoted_id": None,
                "stable": {},
                "publish_versions": [],
            }
        live = engine.resolve(publish.id)
        promoted = engine.resolve(publish.id, via="promoted")
        found = index.publish_versions(publish.id, include_deleted=bool(p["include_deleted"]))
        conflicted = _conflicted_fields(engine, [pv.id for pv in found])
        storage = engine.local.storage_state([pv.id for pv in found])  # one presence read
        stable = _stable_folders(engine, publish.id, check, {"live": live, "promoted": promoted})
        live_inputs: dict[str, Any] = {}
        for pv in found:
            body = pv.body
            elements = [
                _element_dict(engine, e, body.get("entry"), check, pv)
                for e in body.get("elements") or []
                if isinstance(e, Mapping)
            ]
            out.append(
                {
                    "record": pv.to_dict(),
                    "is_live": live is not None and live.id == pv.id,
                    "live_number": int(live.body.get("number") or 0) if live is not None else None,
                    "is_promoted": promoted is not None and promoted.id == pv.id,
                    "deleted": index.is_deleted(pv.id),
                    "deleted_info": deleted_info(index, pv.id),
                    "elements": elements,
                    "inputs": _inputs_of(index, pv),
                    "out_of_date": _out_of_date_count(engine, pv, live_inputs),
                    "thumbnail_path": _existing(engine, current_thumbnail(index, pv), check),
                    "notes": engine.current_notes(pv),
                    "notes_edited": bool(index.notes(pv.id)),
                    "conflicts": conflicted.get(pv.id, []),
                    "storage": storage.get(pv.id),
                    "review": _review_summary(engine, pv.id),
                }
            )
    return {
        "publish_id": publish.id,
        "live_id": None if live is None else live.id,
        "promoted_id": None if promoted is None else promoted.id,
        "stable": stable,
        "publish_versions": out,
    }


def _stable_folders(engine, publish_id: str, check: bool, pointed) -> dict[str, Any]:
    """The LIVE and PROMOTED folders (TM5-114): what each holds and where. With ``check``
    read from their ``stable.json``; without, what the setting and pointers say they
    hold, with no file system call."""
    from tik_manager5.engine import stable_paths

    folder = engine.publishing.stable_dir(publish_id)
    wanted = stable_paths.branches_for(
        engine.publishing.ctx.shared_setting("publish", "stable_paths")
    )
    out = {}
    for branch, name in stable_paths.BRANCH_FOLDERS.items():
        if check:
            info = stable_paths.read_stable(folder, branch)
        elif branch in wanted and pointed.get(branch) is not None:
            record = pointed[branch]
            info = {"publish_version_id": record.id, "number": record.body.get("number")}
        else:
            info = None
        if info is not None:
            out[branch] = {
                "publish_version_id": info.get("publish_version_id"),
                "number": info.get("number"),
                "path": str(folder / name),
            }
    return out


def _open_by_dict(seen: OpenBy, index) -> dict[str, Any]:
    note = seen.presence
    work_version_id = note.info.get("work_version_id")
    work_version = (
        index.find(work_version_id)
        if isinstance(work_version_id, str) and is_id(work_version_id)
        else None
    )
    number = (
        work_version.body.get("number")
        if work_version is not None and work_version.kind == "work_version"
        else None
    )
    return {
        "actor": note.actor,
        "user": note.user,
        "name": seen.name,
        "host": note.host,
        "pid": note.pid,
        "since": note.since,
        "heartbeat_at": note.heartbeat_at,
        "beat": note.beat,
        "state": seen.state,
        "work_version_id": work_version_id,
        "work_version_number": number,
        "dcc": note.info.get("dcc"),
    }


#: Works' presence folders ``presence.who_has_open`` reads at once (as the store's readers).
_PRESENCE_READERS = 16


@method(
    "presence.who_has_open",
    "Who has these works open, judged by this sidecar's presence tracker (live, assumed "
    "or stale; see schema.md, Presence). Each call is one observation, so poll at "
    "least once per liveness window (180 s) to tell live notes from stale ones.",
    (
        HANDLE,
        Param("work_ids", "array", description="Work ids (at most 5000)."),
        Param(
            "include_self",
            "boolean",
            required=False,
            default=True,
            description="Include this sidecar's own actor: the artist's own DCC on this "
            "machine writes as the same actor.",
        ),
        Param("include_stale", "boolean", required=False, default=False),
    ),
    result="{works: {<work_id>: OpenBy[]}}",
)
def _presence_who(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    ids = p["work_ids"]
    if len(ids) > MAX_SEARCH_LIMIT or not all(is_id(i) for i in ids):
        raise InvalidParams("work_ids must be at most 5000 UUIDv7 ids")
    project, engine = _engine(api, p)
    works: dict[str, list[dict[str, Any]]] = {}
    with project.lock:
        for work_id in ids:
            engine.authorize("read", work_id)
        store = engine.store
    # Each work's notes are a folder listing on the share: read them in parallel and
    # outside the project lock (store reads are thread-safe), then judge them under it.
    if len(ids) > 1:
        with ThreadPoolExecutor(
            max_workers=_PRESENCE_READERS, thread_name_prefix="tik-presence"
        ) as pool:
            notes = list(pool.map(store.read_presence, ids))
    else:
        notes = [store.read_presence(work_id) for work_id in ids]
    with project.lock:
        for work_id, found in zip_equal(ids, notes):
            seen = engine.judge_open(
                work_id, found, include_self=p["include_self"], include_stale=p["include_stale"]
            )
            works[work_id] = [_open_by_dict(s, engine.index) for s in seen]
    return {"works": works}


@method(
    "search.works",
    "Works whose own label, category, task or any subproject label above them contains the "
    "query (case-insensitive), with their place in the tree and latest work version.",
    (
        HANDLE,
        Param("query", "string", description="Substring to find; must not be blank."),
        Param("limit", "integer", required=False, default=100, description="1..5000"),
    ),
    result="{hits: WorkHit[], truncated: boolean}",
)
def _search_works(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    limit = p["limit"]
    if not 1 <= limit <= MAX_SEARCH_LIMIT:
        raise InvalidParams(f"limit must be between 1 and {MAX_SEARCH_LIMIT}")
    needle = p["query"].strip().casefold()
    if not needle:
        raise InvalidParams("query must not be blank")
    project, engine = _engine(api, p)
    hits: list[dict[str, Any]] = []
    truncated = False
    with project.lock:
        engine.refresh_for_read()
        index = engine.index
        for work in sorted(index.records("work"), key=lambda r: r.id):
            chain = [index.find(i) for i in index.lineage(work.id)]
            if any(r is None or index.is_deleted(r.id) for r in chain):
                continue
            matched = None
            for record in chain:  # the work first, then up the tree
                names = (index.label(record.id), str(record.body.get("name", "")))
                if any(needle in n.casefold() for n in names):
                    matched = record.kind
                    break
            if matched is None or not _readable(engine, work.id):
                continue
            if len(hits) >= limit:
                truncated = True
                break
            path = [
                {"id": r.id, "kind": r.kind, "label": index.label(r.id)}
                for r in reversed(chain[1:])
            ]
            category = chain[1] if len(chain) > 1 else None
            hits.append(
                {
                    "work": work.to_dict(),
                    "label": index.label(work.id),
                    "category_id": work.parent_id,
                    "task_id": None if category is None else category.parent_id,
                    "path": path,
                    "matched": matched,
                    "latest": record_dict(index.latest_work_version(work.id)),
                }
            )
    return {"hits": hits, "truncated": truncated}


@method(
    "pick.candidates",
    "A version picker's choices for one work (TM5-168): its LIVE and PROMOTED pointers, its "
    "publish versions' elements and its work versions whose file fits the extensions (a "
    "bundle folder offers the first fitting file inside), newest first, each with its "
    "resolved absolute path, the work and publish it belongs to, and who saved it, when "
    "and its notes. Nothing is loaded.",
    (
        HANDLE,
        Param("work_id", "string"),
        Param("extensions", "array", required=False, default=[], description='[".tr"]; [] any'),
        Param(
            "published_only",
            "boolean",
            required=False,
            default=False,
            description="Leave the work versions out (a field that only reads).",
        ),
        Param(
            "roles",
            "array",
            required=False,
            default=[],
            description=(
                'Elements of these roles only (["rig_extras"]), and no work version. A '
                "bundle that names its pieces offers each fitting piece (`piece`)."
            ),
        ),
    ),
    result="{candidates: PickCandidate[]}",
)
def _pick_candidates(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.engine.pick import pick_candidates

    project, engine = _engine(api, p)
    extensions = [e for e in p["extensions"] if isinstance(e, str)]
    with project.lock:
        engine.refresh_for_read()
        return {
            "candidates": pick_candidates(
                engine,
                p["work_id"],
                extensions,
                published_only=bool(p["published_only"]),
                roles=[r for r in p["roles"] if isinstance(r, str)],
            )
        }


@method(
    "work_versions.context_for_path",
    "The work version whose scene file is this absolute path, or null (outside the "
    "project, unknown or deleted).",
    (HANDLE, Param("path", "string", description="Absolute path of a scene file.")),
    result="WorkVersionLocation | null",
)
def _work_versions_context_for_path(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        ctx = engine.context_for_path(p["path"])
    return None if ctx is None else _location(ctx)


# events.* ---------------------------------------------------------------------
def _check_cursor(after: Any) -> dict[str, int]:
    if after is None:
        return {}
    if not isinstance(after, dict) or not all(
        isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool) and v >= 0
        for k, v in after.items()
    ):
        raise InvalidParams("after must be an object mapping actor id to a non-negative seq")
    return dict(after)


def _tip(engine: Engine) -> dict[str, int]:
    # A full refresh (never read_max_age's) reads every log to its end, past the index's
    # cursor only; the cursor then holds each actor's last seq, with no history re-read.
    engine.refresh()
    return engine.index.cursor()


@method(
    "events.cursor",
    "The current end of every actor's event log. Start polling from here to skip history.",
    (HANDLE,),
    result="{cursor: {<actor>: seq}}",
)
def _events_cursor(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return {"cursor": _tip(engine)}


@method(
    "events.poll",
    "Events after a cursor, sorted by actor then seq (no global order exists). Pass the "
    "returned cursor to the next call. Also refreshes the index so new records are "
    "readable. With wait_ms the call waits up to that long for the first event.",
    (
        HANDLE,
        Param(
            "after",
            "object",
            required=False,
            nullable=True,
            description="{<actor>: last seen seq}. Null or {} means from the beginning.",
        ),
        Param("limit", "integer", required=False, default=1000, description="1..10000"),
        Param("wait_ms", "integer", required=False, default=0, description="0..30000"),
    ),
    result="{events: Event[], cursor: {<actor>: seq}, more: boolean}",
)
def _events_poll(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    after = _check_cursor(p["after"])
    limit, wait_ms = p["limit"], p["wait_ms"]
    if not 1 <= limit <= MAX_EVENT_LIMIT:
        raise InvalidParams(f"limit must be between 1 and {MAX_EVENT_LIMIT}")
    if not 0 <= wait_ms <= MAX_WAIT_MS:
        raise InvalidParams(f"wait_ms must be between 0 and {MAX_WAIT_MS}")
    project, engine = _engine(api, p)
    deadline = time.monotonic() + wait_ms / 1000
    while True:
        with project.lock:
            engine.authorize("read", None)
            store = engine.store
        # The logs are read outside the project lock (store reads are thread-safe), so an
        # idle long poll holds it only to absorb what it found.
        events = store.read_events(after)
        if events:
            with project.lock:
                engine.refresh()
        if events or time.monotonic() >= deadline:
            break
        time.sleep(min(0.25, max(0.0, deadline - time.monotonic())))
        api.project(p["handle"])  # stop waiting if the handle was closed meanwhile
    more = len(events) > limit
    events = events[:limit]
    cursor = dict(after)
    for event in events:
        if event.seq > cursor.get(event.actor, 0):
            cursor[event.actor] = event.seq
    return {"events": [_event_dict(e) for e in events], "cursor": cursor, "more": more}


# relay ------------------------------------------------------------------------
@method(
    "relay.status",
    "Whether the project claims version numbers through a relay, and whether this machine "
    "reaches it with a secret it accepts (asks the relay; ~2 s at most).",
    (HANDLE,),
    result="RelayStatus",
)
def _relay_status(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        engine.refresh_for_read()
        projects = engine.index.records("project")
        project_id = projects[0].id if projects else None
        url = engine.relay_url(project_id) if project_id is not None else None
    # The network call runs outside the project lock: a slow relay never stalls the hub.
    return engine.ctx.numbering.probe(url, project_id).to_dict()


# Families registered by their own modules: inbox.* and seat.* (external seats'
# submissions, this machine's seats), project.check_new / project.create and tm4.*
# (making a project before one is open), settings.* (user, project and studio settings),
# studio.* (the studio's identity), access.* and principals.* (who acts, the studio's people),
# tracker.* (production trackers) and workflows.* (publish workflows); locations: naming.check,
# the save and publish dry runs, paths.of and notes.rule (TM5-158, TM5-159); record_info:
# records.info and work_versions.continue_from (TM5-160); structure_moves: structure.move,
# structure.duplicate and structure.order_categories (TM5-171); support: diagnostics and
# the opt-in update check (TM5-162).
from tik_manager5.sidecar import inbox as _inbox  # noqa: E402, F401
from tik_manager5.sidecar import local as _local  # noqa: E402, F401 (local work, decision 0014)
from tik_manager5.sidecar import locations as _locations  # noqa: E402, F401
from tik_manager5.sidecar import people as _people  # noqa: E402, F401
from tik_manager5.sidecar import plugins as _plugins  # noqa: E402, F401
from tik_manager5.sidecar import projects as _projects  # noqa: E402, F401
from tik_manager5.sidecar import record_info as _record_info  # noqa: E402, F401
from tik_manager5.sidecar import reviews as _reviews  # noqa: E402, F401 (TM5-200)
from tik_manager5.sidecar import settings as _settings  # noqa: E402, F401
from tik_manager5.sidecar import structure_moves as _structure_moves  # noqa: E402, F401
from tik_manager5.sidecar import studios as _studios  # noqa: E402, F401
from tik_manager5.sidecar import support as _support  # noqa: E402, F401
from tik_manager5.sidecar import tasks as _tasks  # noqa: E402, F401 (TM5-176)
from tik_manager5.sidecar import trackers as _trackers  # noqa: E402, F401
from tik_manager5.sidecar import workflows as _workflows  # noqa: E402, F401
