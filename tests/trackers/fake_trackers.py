"""Local fake ftrack and Flow Production Tracking servers for tests.

Standard library only (``http.server``), like ``fake_kitsu.py``: in a pytest thread
(``FakeFtrack()``, ``FakeFlow()``) or as a process for the hub's tests::

    python tests/trackers/fake_trackers.py --tracker ftrack|flow [--port 0]

prints ``{"event": "ready", "url": "http://127.0.0.1:PORT"}`` and serves until stdin closes.

Each fake speaks only the subset of its tracker's API that ``tik_manager5.trackers.ftrack`` and
``tik_manager5.trackers.flow`` call, shaped as the vendors document it, and both serve the same
made-up project as the fake Kitsu (``SINTEL``: Sintel Shorts with its assets, sequences,
shots and tasks), so a sync lays out the same tree from any of them. Nothing here talks to
a real server, and the routes are checked only against these fakes.

Tests drive both fakes through the same methods (``entity_id``, ``task_id``, ``rename``,
``delete``, ``cancel``, ``add_shot``, ``add_task``, ``add_episode``, ``fail_with``,
``posts``, ``task_status``) or over HTTP under ``/_fake/`` (``POST /_fake/rename_named
{"old", "name"}``, ``POST /_fake/fail_with {"code"}``).
"""

from __future__ import annotations

import argparse
import copy
import itertools
import json
import re
import secrets
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

#: Sintel Shorts, tracker-neutral: the same project ``fake_kitsu.py`` serves.
#: Task status: 0 to do, 1 in progress, 2 waiting for review, 3 approved, 4 omitted.
SINTEL: dict[str, Any] = {
    "projects": [("Sintel Shorts", True), ("Archive 2024", False)],
    "assets": [
        ("Hero", "Character", False),
        ("Scales", "Character", False),
        ("Sword", "Prop", False),
        ("Old Tree", "Prop", True),
        ("Cave", "Environment", False),
    ],
    "sequences": [("SQ010", {"fps": 24}), ("SQ020", {})],
    "shots": [
        ("SH0010", "SQ010", {"start_frame": 1001, "end_frame": 1048, "fps": 24}),
        ("SH0020", "SQ010", {"start_frame": 1001, "end_frame": 1072}),
        ("SH0030", "SQ020", {"start_frame": 1001, "end_frame": 1096, "fps": 24}),
    ],
    "task_types": [
        ("Concept", 1),
        ("Modeling", 2),
        ("Shading", 3),
        ("Rigging", 4),
        ("Storyboard", 1),
        ("Layout", 1),
        ("Animation", 2),
        ("Lighting", 3),
    ],
    "tasks": [
        ("Hero", "Modeling", 1),
        ("Hero", "Rigging", 0),
        ("Hero", "Shading", 0),
        ("Scales", "Modeling", 0),
        ("Sword", "Modeling", 0),
        ("Cave", "Concept", 0),
        ("Old Tree", "Modeling", 0),
        ("SQ010", "Storyboard", 0),
        ("SH0010", "Layout", 0),
        ("SH0010", "Animation", 0),
        ("SH0020", "Animation", 0),
        ("SH0030", "Animation", 0),
        ("SH0030", "Lighting", 0),
    ],
}


class _Answer(Exception):
    """Stop handling a request and answer this (status, payload)."""

    def __init__(self, status: int, payload: Any):
        super().__init__(status)
        self.status = status
        self.payload = payload


class FakeServer:
    """What both fakes share: the HTTP server, failures on demand, the request log."""

    label = "fake"

    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []
        self.failure: int | None = None
        self.lock = threading.RLock()
        self.server: ThreadingHTTPServer | None = None

    # Serving ----------------------------------------------------------------------------
    def start(self, port: int = 0) -> str:
        fake = self

        class Handler(_Handler):
            server_state = fake

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        server = self.server
        threading.Thread(
            target=lambda: server.serve_forever(poll_interval=0.05), daemon=True
        ).start()
        return self.url

    @property
    def url(self) -> str:
        assert self.server is not None
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    def fail_with(self, code: int | None) -> None:
        """Answer every API call with this HTTP status (None: behave again)."""
        self.failure = code

    def serve(self, method: str, path: str, query: dict[str, str], headers, raw: bytes):
        with self.lock:
            self.requests.append((method, path))
            if path.startswith("/_fake/"):
                return self._control(method, path[len("/_fake/") :], _json(raw))
            if self.failure is not None:
                return self.failure, {"message": "The server is having a bad day"}
            try:
                return self.answer(method, path, query, headers, raw)
            except _Answer as answer:
                return answer.status, answer.payload

    def answer(self, method, path, query, headers, raw):  # pragma: no cover - abstract
        raise NotImplementedError

    def _control(self, method: str, action: str, body: Any):
        body = body if isinstance(body, dict) else {}
        if method == "GET" and action == "posts":
            return 200, self.posts
        if method == "POST" and action == "rename_named":
            self.rename(body["old"], body["name"])
        elif method == "POST" and action == "fail_with":
            self.fail_with(body.get("code"))
        elif method == "POST" and action == "delete_named":
            self.delete(body["name"])
        else:
            return 404, {"message": f"no fake control {action}"}
        return 200, {"ok": True}

    # The tests' handle on the "server" (each fake implements these) ---------------------
    posts: list[dict[str, Any]]

    def rename(self, name: str, new: str) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    def delete(self, name: str) -> None:  # pragma: no cover - abstract
        raise NotImplementedError


def _json(raw: bytes) -> Any:
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def entities_of(snapshot, kind: str) -> list:
    """The entities of one kind in a ``TrackerSnapshot``."""
    return [e for e in snapshot.entities if e.entity == kind]


# ftrack ---------------------------------------------------------------------------------

FTRACK_USER = "arda"
FTRACK_KEY = "ftrack-key-3c1d9e"

#: Status names, in ftrack's default order; SINTEL's status numbers index this.
FTRACK_STATUSES = ["Not started", "In progress", "Pending Review", "Approved", "Omitted"]

_CONTEXTS = ("Episode", "Sequence", "Shot", "AssetBuild", "Task")
_QUERY = re.compile(
    r"^select\s+(?P<projection>.+?)\s+from\s+(?P<type>\w+)"
    r"(?:\s+where\s+(?P<where>.+?))?"
    r"(?:\s+order by\s+(?P<order>[\w.]+)(?:\s+(?:ascending|descending))?)?"
    r"(?:\s+offset\s+(?P<offset>\d+))?(?:\s+limit\s+(?P<limit>\d+))?\s*$",
    re.IGNORECASE,
)
_CONDITION = re.compile(r'^([\w.]+)\s+is\s+"((?:[^"\\]|\\.)*)"$')

#: Attributes a projection may name, per entity type (the fake's schema).
_FTRACK_SCHEMA = {
    "User": {"id", "username", "first_name", "last_name", "email"},
    "Project": {
        "id",
        "name",
        "full_name",
        "status",
        "start_date",
        "end_date",
        "thumbnail_id",
    },
    "Status": {"id", "name", "sort"},
    "Type": {"id", "name", "sort"},
    "AssetType": {"id", "name", "short"},
    "Asset": {"id", "name", "context_id", "type_id"},
    "AssetVersion": {
        "id",
        "asset_id",
        "task_id",
        "version",
        "comment",
        "user_id",
        "status_id",
        "thumbnail_id",
    },
    "FileComponent": {"id", "name", "file_type", "size", "version_id"},
    "ComponentLocation": {"id", "component_id", "location_id", "resource_identifier"},
    "Note": {"id", "content", "parent_id", "parent_type", "user_id"},
    **{
        t: {
            "id",
            "name",
            "project_id",
            "parent_id",
            "type_id",
            "status_id",
            "type",
            "status",
            "custom_attributes",
        }
        for t in _CONTEXTS
    },
}


class FakeFtrack(FakeServer):
    """ftrack's ``POST /api``: a JSON list of operations (``query``, ``create``,
    ``update``), answered with a list of results, authenticated by the ``ftrack-user`` and
    ``ftrack-api-key`` headers."""

    label = "ftrack"

    def __init__(self) -> None:
        super().__init__()
        self.db: dict[str, list[dict[str, Any]]] = {}
        #: FileComponent id -> the bytes PUT for it.
        self.uploads: dict[str, bytes] = {}
        self._build()

    def _new(self, kind: str, **values: Any) -> dict[str, Any]:
        record = {"id": str(uuid.uuid4()), **values}
        self.db.setdefault(kind, []).append(record)
        return record

    def _build(self) -> None:
        self._new(
            "User",
            username=FTRACK_USER,
            first_name="Arda",
            last_name="Kutlu",
            email="arda@studio.test",
            _key=FTRACK_KEY,
        )
        self._new("User", username="pipeline", first_name="Tik", last_name="Pipeline", email="")
        for i, name in enumerate(FTRACK_STATUSES):
            self._new("Status", name=name, sort=i)
        for short, name in (("geo", "Geometry"), ("upload", "Upload")):
            self._new("AssetType", short=short, name=name)
        projects = [
            self._new(
                "Project",
                name=name.lower().replace(" ", "_"),
                full_name=name,
                status="active" if active else "hidden",
            )
            for name, active in SINTEL["projects"]
        ]
        self.project = projects[0]
        for name, sort in SINTEL["task_types"]:
            self._new("Type", name=name, sort=sort)
        for name in sorted({t for _, t, _ in SINTEL["assets"]}):
            self._new("Type", name=name, sort=0)
        for name, type_name, omitted in SINTEL["assets"]:
            self._context("AssetBuild", name, None, type_name, 4 if omitted else 0)
        for name, data in SINTEL["sequences"]:
            self._context("Sequence", name, None, None, 0, data)
        for name, sequence, data in SINTEL["shots"]:
            self._context("Shot", name, self._named(sequence)["id"], None, 0, data)
        for entity, type_name, status in SINTEL["tasks"]:
            self._context("Task", type_name, self._named(entity)["id"], type_name, status)

    def _context(self, kind, name, parent_id, type_name, status, data=None):
        attributes = {}
        for key, value in (data or {}).items():
            attributes[{"start_frame": "fstart", "end_frame": "fend"}.get(key, key)] = value
        return self._new(
            kind,
            name=name,
            project_id=self.project["id"],
            parent_id=parent_id or self.project["id"],
            type_id=self._type(type_name)["id"] if type_name else None,
            status_id=self._status(FTRACK_STATUSES[status])["id"],
            custom_attributes=attributes,
        )

    def _type(self, name: str) -> dict[str, Any]:
        return next(t for t in self.db["Type"] if t["name"] == name)

    def _status(self, name: str) -> dict[str, Any]:
        return next(s for s in self.db["Status"] if s["name"] == name)

    def _named(self, name: str) -> dict[str, Any]:
        for kind in ("AssetBuild", "Episode", "Sequence", "Shot"):
            for record in self.db.get(kind, []):
                if record["name"] == name:
                    return record
        raise KeyError(name)

    # The tests' handle ---------------------------------------------------------------------
    @property
    def project_id(self) -> str:
        return self.project["id"]

    def entity_id(self, name: str) -> str:
        return self._named(name)["id"]

    def _task(self, entity: str, type_name: str) -> dict[str, Any]:
        parent = self._named(entity)["id"]
        type_id = self._type(type_name)["id"]
        return next(
            t for t in self.db["Task"] if t["parent_id"] == parent and t["type_id"] == type_id
        )

    def task_id(self, entity: str, type_name: str) -> str:
        return self._task(entity, type_name)["id"]

    def task_status(self, entity: str, type_name: str) -> str:
        status_id = self._task(entity, type_name)["status_id"]
        return next(s["name"] for s in self.db["Status"] if s["id"] == status_id)

    def rename(self, name: str, new: str) -> None:
        with self.lock:
            self._named(name)["name"] = new

    def delete(self, name: str) -> None:
        with self.lock:
            gone = {self._named(name)["id"]}
            for kind in _CONTEXTS:  # parents come first, so children follow
                for record in self.db.get(kind, []):
                    if record["parent_id"] in gone:
                        gone.add(record["id"])
            for kind in _CONTEXTS:
                self.db[kind] = [r for r in self.db.get(kind, []) if r["id"] not in gone]

    def delete_task(self, entity: str, type_name: str) -> None:
        with self.lock:
            task = self._task(entity, type_name)
            self.db["Task"] = [t for t in self.db["Task"] if t["id"] != task["id"]]

    def cancel(self, name: str) -> None:
        with self.lock:
            self._named(name)["status_id"] = self._status("Omitted")["id"]

    def set_frames(self, name: str, **values: Any) -> None:
        with self.lock:
            attributes = self._named(name)["custom_attributes"]
            for key, value in values.items():
                attributes[{"start_frame": "fstart", "end_frame": "fend"}.get(key, key)] = value

    def add_episode(self, name: str) -> str:
        with self.lock:
            return self._context("Episode", name, None, None, 0)["id"]

    def add_sequence(self, name: str, episode: str | None = None) -> str:
        with self.lock:
            parent = self._named(episode)["id"] if episode else None
            return self._context("Sequence", name, parent, None, 0)["id"]

    def add_shot(self, name: str, sequence: str, **frames: Any) -> str:
        with self.lock:
            return self._context("Shot", name, self._named(sequence)["id"], None, 0, frames)["id"]

    def add_task(self, entity: str, type_name: str) -> str:
        with self.lock:
            return self._context("Task", type_name, self._named(entity)["id"], type_name, 0)["id"]

    @property
    def posts(self) -> list[dict[str, Any]]:
        """Each publish posted: its note (on the task), version and status."""
        out = []
        for note in self.db.get("Note", []):
            version = next(
                (
                    v
                    for v in self.db.get("AssetVersion", [])
                    if v["task_id"] == note["parent_id"] and v["comment"] == note["content"]
                ),
                None,
            )
            asset = next(
                (a for a in self.db.get("Asset", []) if version and a["id"] == version["asset_id"]),
                None,
            )
            out.append(
                {
                    "task_id": note["parent_id"],
                    "text": note["content"],
                    "note_id": note["id"],
                    "version_id": version["id"] if version else "",
                    "version_name": f"{asset['name']} v{version['version']}" if asset else "",
                    "author": note["user_id"],
                }
            )
        return out

    # The API ------------------------------------------------------------------------------
    def answer(self, method, path, query, headers, raw):
        if method == "PUT" and path.startswith("/_upload/"):
            component = self._find("FileComponent", path[len("/_upload/") :])
            if component is None or headers.get("X-Upload-Token") != "fake":
                return 403, {"message": "bad upload"}
            self.uploads[component["id"]] = raw
            return 200, None
        if method != "POST" or path.rstrip("/") != "/api":
            return 404, {"exception": "NotFound", "content": f"No route {method} {path}"}
        user = next(
            (
                u
                for u in self.db["User"]
                if u["username"] == headers.get("ftrack-user")
                and u.get("_key")
                and u["_key"] == headers.get("ftrack-api-key")
            ),
            None,
        )
        if user is None:
            return 401, {
                "exception": "InvalidCredentialsError",
                "content": "The supplied API key is not valid.",
                "error_code": None,
            }
        operations = _json(raw)
        if not isinstance(operations, list):
            return 200, {"exception": "ValueError", "content": "Expected a list of operations."}
        saved = copy.deepcopy(self.db)
        results = []
        try:
            for operation in operations:
                results.append(self._operate(operation))
        except _Answer:
            self.db = saved  # a batch is all or nothing
            raise
        return 200, results

    def _fail(self, content: str, exception: str = "ServerError"):
        raise _Answer(200, {"exception": exception, "content": content, "error_code": None})

    def _operate(self, operation: dict[str, Any]) -> dict[str, Any]:
        action = operation.get("action")
        if action == "query":
            return self._query(str(operation.get("expression") or ""))
        if action == "create":
            return self._create(operation.get("entity_type"), operation.get("entity_data") or {})
        if action == "get_upload_metadata":
            component = self._find("FileComponent", operation.get("component_id"))
            if component is None:
                self._fail("No such component")
            return {
                "url": f"{self.url}/_upload/{component['id']}",
                "headers": {"Content-Type": "application/octet-stream", "X-Upload-Token": "fake"},
            }
        if action == "update":
            return self._update(
                operation.get("entity_type"),
                operation.get("entity_key") or [],
                operation.get("entity_data") or {},
            )
        self._fail(f"Unknown action {action!r}")
        raise AssertionError  # unreachable

    def _query(self, expression: str) -> dict[str, Any]:
        match = _QUERY.match(expression.strip())
        if not match:
            self._fail(f"Could not parse expression {expression!r}", "ParseError")
        kind = match["type"]
        if kind not in _FTRACK_SCHEMA:
            self._fail(f"Unknown entity type {kind!r}")
        projection = [p.strip() for p in match["projection"].split(",") if p.strip()]
        for attribute in projection:
            if attribute.split(".")[0] not in _FTRACK_SCHEMA[kind]:
                self._fail(f"{kind} has no attribute {attribute!r}")
        found = list(self.db.get(kind, []))
        if match["where"]:
            for condition in re.split(r"\s+and\s+", match["where"].strip()):
                cond = _CONDITION.match(condition.strip())
                if not cond:
                    self._fail(f"Could not parse condition {condition!r}", "ParseError")
                attribute, value = cond[1], cond[2].replace('\\"', '"').replace("\\\\", "\\")
                found = [r for r in found if str(self._get(kind, r, attribute)) == value]
        if match["order"]:
            found.sort(key=lambda r: self._get(kind, r, match["order"]) or 0)
        offset = int(match["offset"] or 0)
        limit = int(match["limit"]) if match["limit"] else None
        page = found[offset : offset + limit] if limit is not None else found[offset:]
        more = limit is not None and offset + limit < len(found)
        return {
            "action": "query",
            "data": [self._project(kind, r, projection) for r in page],
            "metadata": {"next": {"offset": offset + limit if more else None}},
        }

    def _relation(self, kind: str, record: dict[str, Any], name: str):
        target = {"type": "Type", "status": "Status"}.get(name)
        if target is None or kind not in _CONTEXTS:
            self._fail(f"{kind} has no relation {name!r}")
        key = record.get(f"{name}_id")
        found = next((r for r in self.db[target] if r["id"] == key), None)
        return target, found

    def _get(self, kind: str, record: dict[str, Any], attribute: str) -> Any:
        head, _, rest = attribute.partition(".")
        if not rest:
            return record.get(head)
        _target, related = self._relation(kind, record, head)
        return related.get(rest) if related else None

    def _project(self, kind: str, record: dict[str, Any], projection: list[str]):
        out: dict[str, Any] = {"__entity_type__": kind, "id": record["id"]}
        for attribute in projection:
            head, _, rest = attribute.partition(".")
            if head == "custom_attributes":
                out[head] = [
                    {"key": key, "value": value, "configuration_id": f"conf-{key}"}
                    for key, value in record.get("custom_attributes", {}).items()
                ]
            elif rest or (head in ("type", "status") and kind in _CONTEXTS):
                target, related = self._relation(kind, record, head)
                if related is None:
                    out[head] = None
                    continue
                nested = out.setdefault(head, {"__entity_type__": target, "id": related["id"]})
                if rest:
                    nested[rest] = related.get(rest)
            else:
                out[head] = record.get(head)
        return out

    _REQUIRED = {
        "Asset": ("name", "context_id", "type_id"),
        "AssetVersion": ("asset_id", "task_id"),
        "Note": ("content", "parent_id", "parent_type", "user_id"),
        "FileComponent": ("name",),
        "ComponentLocation": ("component_id", "location_id", "resource_identifier"),
    }

    def _create(self, kind: Any, data: dict[str, Any]) -> dict[str, Any]:
        if kind not in self._REQUIRED:
            self._fail(f"Cannot create {kind!r} here")
        missing = [k for k in self._REQUIRED[kind] if not data.get(k)]
        unknown = [k for k in data if k not in _FTRACK_SCHEMA[kind]]
        if missing or unknown:
            self._fail(f"Bad {kind}: missing {missing}, unknown {unknown}")
        record = {"id": str(data.get("id") or uuid.uuid4()), **data}
        if kind == "AssetVersion":
            if not self._find("Asset", record["asset_id"]):
                self._fail("No such asset")
            if not self._find("Task", record["task_id"]):
                self._fail("No such task")
            mine = [
                v for v in self.db.get("AssetVersion", []) if v["asset_id"] == record["asset_id"]
            ]
            record["version"] = len(mine) + 1
        if kind == "ComponentLocation":
            if record["component_id"] not in self.uploads:
                self._fail("The component's file was not uploaded")
        if kind == "Note" and not self._find(record["parent_type"], record["parent_id"]):
            self._fail(f"No {record['parent_type']} {record['parent_id']}")
        if kind == "Asset" and not any(self._find(k, record["context_id"]) for k in _CONTEXTS):
            self._fail("No such context")
        self.db.setdefault(kind, []).append(record)
        return {"action": "create", "data": {"__entity_type__": kind, **record}}

    def _find(self, kind: str, entity_id: Any) -> dict[str, Any] | None:
        return next((r for r in self.db.get(kind, []) if r["id"] == entity_id), None)

    def _update(self, kind: Any, key: list[Any], data: dict[str, Any]) -> dict[str, Any]:
        record = self._find(str(kind), key[0] if key else None)
        if record is None:
            self._fail(f"No {kind} {key}")
        if kind == "AssetVersion" and set(data) == {"thumbnail_id"}:
            if not self._find("FileComponent", data["thumbnail_id"]):
                self._fail("No such component")
            record.update(data)
            return {"action": "update", "data": {"__entity_type__": kind, **record}}
        if set(data) - {"status_id"}:
            self._fail(f"Cannot update {sorted(data)} here")
        if not self._find("Status", data["status_id"]):
            self._fail("No such status")
        record.update(data)
        return {"action": "update", "data": {"__entity_type__": kind, **record}}


# Flow Production Tracking -----------------------------------------------------------------

FLOW_SCRIPT = "tik_pipeline"
FLOW_SCRIPT_KEY = "flow-key-9d2e41"
FLOW_LOGIN = "arda"
FLOW_PASSWORD = "sintel-2026"

#: (code, display name) for Task.sg_status_list; SINTEL's status numbers index this.
FLOW_STATUSES = [
    ("wtg", "Waiting to Start"),
    ("ip", "In Progress"),
    ("rev", "Pending Review"),
    ("fin", "Final"),
    ("omt", "Omit"),
]

_ARRAY = "application/vnd+shotgun.api3_array+json"

#: Entity type -> (REST collection, the field a link's ``name`` shows).
_FLOW_TYPES = {
    "Project": ("projects", "name"),
    "HumanUser": ("human_users", "name"),
    "Episode": ("episodes", "code"),
    "Sequence": ("sequences", "code"),
    "Shot": ("shots", "code"),
    "Asset": ("assets", "code"),
    "Step": ("steps", "code"),
    "Task": ("tasks", "content"),
    "Version": ("versions", "code"),
    "Note": ("notes", "subject"),
}
_FLOW_BY_COLLECTION = {collection: kind for kind, (collection, _) in _FLOW_TYPES.items()}

#: Fields each entity has (the fake's schema); anything else is refused.
_FLOW_FIELDS = {
    "Project": {"name", "sg_status", "archived", "is_template", "image"},
    "HumanUser": {"name", "login", "email"},
    "Episode": {"code", "project", "sg_status_list"},
    "Sequence": {"code", "project", "episode", "sg_status_list"},
    "Shot": {"code", "project", "sg_sequence", "sg_status_list", "sg_cut_in", "sg_cut_out"},
    "Asset": {"code", "project", "sg_asset_type", "sg_status_list"},
    "Step": {"code", "entity_type", "list_order"},
    "Task": {"content", "project", "entity", "step", "sg_status_list"},
    "Version": {
        "code",
        "project",
        "entity",
        "sg_task",
        "description",
        "sg_status_list",
        "user",
        "image",
        "sg_uploaded_movie",
    },
    "Note": {"subject", "content", "project", "note_links", "tasks", "user"},
}


class FakeFlow(FakeServer):
    """Flow Production Tracking's REST API (``/api/v1``): an OAuth token from a script's
    name and key (``client_credentials``) or a login and password (``password``), then
    ``_search``, read, create and update on ``/entity/<collection>``, and the status list
    of a field from ``/schema``."""

    label = "Flow"

    def __init__(self, episodes: bool = True) -> None:
        super().__init__()
        self.episodes_enabled = episodes
        self.db: dict[str, list[dict[str, Any]]] = {kind: [] for kind in _FLOW_TYPES}
        self.ids = itertools.count(1)
        self.tokens: dict[str, dict[str, Any]] = {}
        #: Refresh tokens given out (TM5-146): token -> the grant it renews.
        self.refresh_tokens: dict[str, dict[str, Any]] = {}
        #: Browser sign-ins (``internal_api/app_session_request``): id -> answer so far;
        #: ``approve`` / ``deny`` play the person in the browser.
        self.app_sessions: dict[str, dict[str, Any]] = {}
        #: (Version id, field) -> (file name, bytes) PUT by an upload.
        self.uploads: dict[tuple[int, str], tuple[str, bytes]] = {}
        self._build()

    def _new(self, kind: str, **values: Any) -> dict[str, Any]:
        record = {"type": kind, "id": next(self.ids), **values}
        self.db[kind].append(record)
        return record

    @staticmethod
    def _link(record: dict[str, Any]) -> dict[str, Any]:
        return {"type": record["type"], "id": record["id"]}

    def _build(self) -> None:
        self.user = self._new(
            "HumanUser", name="Arda Kutlu", login=FLOW_LOGIN, email="arda@studio.test"
        )
        projects = [
            self._new(
                "Project",
                name=name,
                sg_status="Active" if active else "Archive",
                archived=not active,
                is_template=False,
            )
            for name, active in SINTEL["projects"]
        ]
        self._new(
            "Project", name="Template Project", sg_status="", archived=False, is_template=True
        )
        self.project = projects[0]
        for name, order in SINTEL["task_types"]:
            entity_type = (
                "Asset"
                if name in ("Concept", "Modeling", "Shading", "Rigging")
                else "Sequence"
                if name == "Storyboard"
                else "Shot"
            )
            self._new("Step", code=name, entity_type=entity_type, list_order=order)
        for name, asset_type, omitted in SINTEL["assets"]:
            self._entity("Asset", name, sg_asset_type=asset_type, omitted=omitted)
        for name, _data in SINTEL["sequences"]:
            self._entity("Sequence", name, episode=None)
        for name, sequence, data in SINTEL["shots"]:
            self._entity(
                "Shot",
                name,
                sg_sequence=self._link(self._named(sequence)),
                sg_cut_in=data.get("start_frame"),
                sg_cut_out=data.get("end_frame"),
            )
        for entity, step, status in SINTEL["tasks"]:
            self._task(entity, step, status)

    def _entity(self, kind: str, code: str, omitted: bool = False, **values: Any):
        return self._new(
            kind,
            code=code,
            project=self._link(self.project),
            sg_status_list="omt" if omitted else "ip",
            **values,
        )

    def _task(self, entity: str, step: str, status: int = 0) -> dict[str, Any]:
        step_record = next(s for s in self.db["Step"] if s["code"] == step)
        return self._new(
            "Task",
            content=f"{entity} {step}",
            project=self._link(self.project),
            entity=self._link(self._named(entity)),
            step=self._link(step_record),
            sg_status_list=FLOW_STATUSES[status][0],
        )

    def _named(self, name: str) -> dict[str, Any]:
        for kind in ("Asset", "Episode", "Sequence", "Shot"):
            for record in self.db[kind]:
                if record["code"] == name:
                    return record
        raise KeyError(name)

    def _get(self, kind: str, entity_id: Any) -> dict[str, Any] | None:
        return next((r for r in self.db[kind] if str(r["id"]) == str(entity_id)), None)

    # The tests' handle ---------------------------------------------------------------------
    @property
    def project_id(self) -> str:
        return str(self.project["id"])

    def entity_id(self, name: str) -> str:
        record = self._named(name)
        return f"{record['type']}:{record['id']}"

    def _find_task(self, entity: str, step: str) -> dict[str, Any]:
        owner = self._named(entity)
        return next(
            t
            for t in self.db["Task"]
            if t["entity"]["id"] == owner["id"]
            and t["entity"]["type"] == owner["type"]
            and self._get("Step", t["step"]["id"])["code"] == step
        )

    def task_id(self, entity: str, step: str) -> str:
        return f"Task:{self._find_task(entity, step)['id']}"

    def task_status(self, entity: str, step: str) -> str:
        code = self._find_task(entity, step)["sg_status_list"]
        return dict(FLOW_STATUSES)[code]

    def rename(self, name: str, new: str) -> None:
        with self.lock:
            self._named(name)["code"] = new

    def delete(self, name: str) -> None:
        """Retire the entity, its tasks and (for a sequence) its shots."""
        with self.lock:
            record = self._named(name)
            gone = [record]
            if record["type"] == "Sequence":
                gone += [
                    s for s in self.db["Shot"] if (s["sg_sequence"] or {}).get("id") == record["id"]
                ]
            keys = {(g["type"], g["id"]) for g in gone}
            for g in gone:
                self.db[g["type"]] = [r for r in self.db[g["type"]] if r["id"] != g["id"]]
            self.db["Task"] = [
                t for t in self.db["Task"] if (t["entity"]["type"], t["entity"]["id"]) not in keys
            ]

    def delete_task(self, entity: str, step: str) -> None:
        with self.lock:
            task = self._find_task(entity, step)
            self.db["Task"] = [t for t in self.db["Task"] if t["id"] != task["id"]]

    def cancel(self, name: str) -> None:
        with self.lock:
            self._named(name)["sg_status_list"] = "omt"

    def set_frames(self, name: str, start_frame: Any = None, end_frame: Any = None) -> None:
        with self.lock:
            record = self._named(name)
            if start_frame is not None:
                record["sg_cut_in"] = start_frame
            if end_frame is not None:
                record["sg_cut_out"] = end_frame

    def add_episode(self, name: str) -> str:
        with self.lock:
            return f"Episode:{self._entity('Episode', name)['id']}"

    def add_sequence(self, name: str, episode: str | None = None) -> str:
        with self.lock:
            link = self._link(self._named(episode)) if episode else None
            return f"Sequence:{self._entity('Sequence', name, episode=link)['id']}"

    def add_shot(self, name: str, sequence: str, start_frame=None, end_frame=None) -> str:
        with self.lock:
            shot = self._entity(
                "Shot",
                name,
                sg_sequence=self._link(self._named(sequence)),
                sg_cut_in=start_frame,
                sg_cut_out=end_frame,
            )
            return f"Shot:{shot['id']}"

    def add_task(self, entity: str, step: str) -> str:
        with self.lock:
            return f"Task:{self._task(entity, step)['id']}"

    @property
    def posts(self) -> list[dict[str, Any]]:
        """Each publish posted: its note, version and the version's status."""
        out = []
        for note in self.db["Note"]:
            task = note["tasks"][0] if note.get("tasks") else {}
            version = next(
                (
                    v
                    for v in self.db["Version"]
                    if any(link == self._link(v) for link in note["note_links"])
                ),
                None,
            )
            out.append(
                {
                    "task_id": f"Task:{task.get('id')}",
                    "text": note["content"],
                    "note_id": f"Note:{note['id']}",
                    "version_id": f"Version:{version['id']}" if version else "",
                    "version_name": version["code"] if version else "",
                    "version_status": version.get("sg_status_list") if version else None,
                    "author": (version or {}).get("user"),
                }
            )
        return out

    # The API ------------------------------------------------------------------------------
    @staticmethod
    def _error(status: int, title: str, detail: str = "") -> _Answer:
        return _Answer(
            status,
            {
                "errors": [
                    {
                        "id": secrets.token_hex(8),
                        "status": status,
                        "code": 102,
                        "title": title,
                        "detail": detail,
                        "source": {},
                        "meta": None,
                    }
                ]
            },
        )

    def approve(self, request_id: str) -> None:
        """The person approves the browser sign-in at the site."""
        self.app_sessions[request_id] = {"approved": True}

    def deny(self, request_id: str) -> None:
        self.app_sessions.pop(request_id, None)

    def _app_session(self, method: str, parts: list[str], raw: bytes):
        """``POST internal_api/app_session_request`` starts one; ``PUT .../<id>`` polls."""
        if method == "POST" and len(parts) == 2:
            body = _json(raw) or {}
            if not body.get("appName"):
                raise self._error(400, "Bad request", "appName is required")
            request_id = secrets.token_hex(6)
            self.app_sessions[request_id] = {"approved": False}
            return 200, {
                "sessionRequestId": request_id,
                "url": f"{self.url}/app_session_request/{request_id}",
            }
        if method == "PUT" and len(parts) == 3:
            state = self.app_sessions.get(parts[2])
            if state is None:
                raise self._error(404, "Not found", "No such request")
            if not state["approved"]:
                return 200, {"approved": False}
            del self.app_sessions[parts[2]]
            session = "session-" + secrets.token_hex(8)
            self.tokens[session] = {"grant": "session_token", "user": self.user, "web": True}
            return 200, {"approved": True, "sessionToken": session, "userLogin": FLOW_LOGIN}
        raise self._error(404, "Not found", "No route")

    def answer(self, method, path, query, headers, raw):
        parts = [p for p in path.split("/") if p]
        if parts[:2] == ["internal_api", "app_session_request"]:
            return self._app_session(method, parts, raw)
        if method == "GET" and len(parts) == 2 and parts[0] == "app_session_request":
            # The page a person opens in the browser: visiting it approves (practice only).
            if parts[1] not in self.app_sessions:
                raise self._error(404, "Not found", "No such sign-in request")
            self.approve(parts[1])
            return 200, {"message": "Approved: go back to Tik Manager."}
        if parts[:2] != ["api", "v1"]:
            raise self._error(404, "Not found", f"No route {path}")
        parts = parts[2:]
        if method == "POST" and parts == ["auth", "access_token"]:
            return self._token(headers, raw)
        auth = headers.get("Authorization") or ""
        session = self.tokens.get(auth[len("Bearer ") :]) if auth.startswith("Bearer ") else None
        if session is None:
            raise self._error(401, "Unauthorized", "Invalid or expired access token")
        if len(parts) >= 2 and parts[0] == "entity":
            kind = _FLOW_BY_COLLECTION.get(parts[1])
            if kind is None or (kind == "Episode" and not self.episodes_enabled):
                raise self._error(400, "Invalid entity", f"Entity type {parts[1]!r} does not exist")
            if len(parts) == 5 and parts[4] == "_upload" and kind == "Version":
                return self._upload(method, parts[2], parts[3], query, raw)
            if method == "POST" and len(parts) == 3 and parts[2] == "_search":
                if (headers.get("Content-Type") or "").split(";")[0] != _ARRAY:
                    raise self._error(400, "Bad content type", "array filters need " + _ARRAY)
                return self._search(kind, _json(raw) or {})
            if method == "GET" and len(parts) == 3:
                record = self._get(kind, parts[2])
                if record is None:
                    raise self._error(404, "Record not found", f"{kind} {parts[2]}")
                fields = [f for f in (query.get("fields") or "").split(",") if f]
                return 200, {"data": self._shape(record, fields or None)}
            if method == "POST" and len(parts) == 2:
                return self._create(kind, _json(raw) or {}, session)
            if method == "PUT" and len(parts) == 3:
                return self._update(kind, parts[2], _json(raw) or {})
        if method == "GET" and len(parts) == 4 and parts[0] == "schema" and parts[2] == "fields":
            if parts[1] in ("tasks", "versions") and parts[3] == "sg_status_list":
                return 200, {
                    "data": {
                        "name": {"value": "Status", "editable": True},
                        "data_type": {"value": "status_list", "editable": False},
                        "properties": {
                            "default_value": {"value": "wtg", "editable": True},
                            "valid_values": {
                                "value": [c for c, _ in FLOW_STATUSES],
                                "editable": True,
                            },
                            "display_values": {"value": dict(FLOW_STATUSES), "editable": False},
                        },
                    }
                }
        raise self._error(404, "Not found", f"No route {method} {path}")

    def _token(self, headers, raw: bytes):
        if (headers.get("Content-Type") or "").split(";")[0] != "application/x-www-form-urlencoded":
            raise self._error(400, "Bad content type", "send a form")
        form = {k: v[-1] for k, v in parse_qs(raw.decode("utf-8")).items()}
        grant = form.get("grant_type")
        ok = (
            grant == "client_credentials"
            and form.get("client_id") == FLOW_SCRIPT
            and form.get("client_secret") == FLOW_SCRIPT_KEY
        ) or (
            grant == "password"
            and form.get("username") == FLOW_LOGIN
            and form.get("password") == FLOW_PASSWORD
        )
        if grant == "refresh_token":
            ok = form.get("refresh_token") in self.refresh_tokens
        elif grant == "session_token":
            web = self.tokens.get(form.get("session_token") or "")
            ok = bool(web and web.get("web"))
        if not ok:
            who = form.get("client_id") or form.get("username") or grant or ""
            raise self._error(400, "Authentication failed", f"Can't authenticate {who!r}")
        token = "flow-" + secrets.token_hex(16)
        script = grant == "client_credentials"
        self.tokens[token] = {"grant": grant, "user": None if script else self.user}
        refresh = "refresh-" + secrets.token_hex(8)
        if not script:
            self.refresh_tokens[refresh] = {"grant": grant}
        return 200, {
            "token_type": "Bearer",
            "access_token": token,
            "expires_in": 600,
            "refresh_token": refresh,
        }

    def _check_fields(self, kind: str, fields) -> None:
        unknown = [f for f in fields if f not in _FLOW_FIELDS[kind] and f != "id"]
        if unknown:
            raise self._error(400, "Invalid field", f"{kind} has no field(s) {unknown}")

    def _matches(self, record: dict[str, Any], condition: Any) -> bool:
        if not (isinstance(condition, list) and len(condition) == 3 and condition[1] == "is"):
            raise self._error(400, "Invalid filter", f"unsupported filter {condition!r}")
        field, _, value = condition
        have = record.get(field)
        if isinstance(value, dict):
            return isinstance(have, dict) and (have.get("type"), have.get("id")) == (
                value.get("type"),
                value.get("id"),
            )
        return have == value

    def _search(self, kind: str, body: dict[str, Any]):
        fields = body.get("fields") or []
        if isinstance(fields, str):
            fields = [f for f in fields.split(",") if f]
        self._check_fields(kind, fields)
        filters = body.get("filters") or []
        for condition in filters:
            if isinstance(condition, list) and condition:
                self._check_fields(kind, [condition[0]])
        found = [r for r in self.db[kind] if all(self._matches(r, c) for c in filters)]
        page = body.get("page") or {}
        size = int(page.get("size") or 500)
        number = int(page.get("number") or 1)
        chunk = found[(number - 1) * size : number * size]
        collection = _FLOW_TYPES[kind][0]
        return 200, {
            "data": [self._shape(r, fields) for r in chunk],
            "links": {"self": f"/api/v1/entity/{collection}/_search"},
        }

    def _display(self, link: dict[str, Any]) -> dict[str, Any]:
        record = self._get(link["type"], link["id"]) if link.get("type") in _FLOW_TYPES else None
        field = _FLOW_TYPES.get(link.get("type"), ("", "name"))[1]
        return {
            "type": link["type"],
            "id": link["id"],
            "name": record.get(field) if record else None,
        }

    def _shape(self, record: dict[str, Any], fields: list[str] | None) -> dict[str, Any]:
        """A record as the REST API answers: attributes, relationships (entity fields), links."""
        kind = record["type"]
        wanted = fields if fields is not None else sorted(_FLOW_FIELDS[kind])
        attributes: dict[str, Any] = {}
        relationships: dict[str, Any] = {}
        for name in wanted:
            if name == "id":
                continue
            value = record.get(name)
            if isinstance(value, dict) and "type" in value:
                relationships[name] = {"data": self._display(value)}
            elif isinstance(value, list) and value and isinstance(value[0], dict):
                relationships[name] = {"data": [self._display(v) for v in value]}
            elif name in ("episode", "sg_sequence", "entity", "step", "project", "user", "sg_task"):
                relationships[name] = {"data": None}
            else:
                attributes[name] = value
        collection = _FLOW_TYPES[kind][0]
        return {
            "type": kind,
            "attributes": attributes,
            "relationships": relationships,
            "id": record["id"],
            "links": {"self": f"/api/v1/entity/{collection}/{record['id']}"},
        }

    def _valid_link(self, value: Any) -> bool:
        if isinstance(value, list):
            return all(self._valid_link(v) for v in value)
        return (
            isinstance(value, dict)
            and value.get("type") in _FLOW_TYPES
            and self._get(value["type"], value.get("id")) is not None
        )

    def _create(self, kind: str, data: dict[str, Any], session: dict[str, Any]):
        if kind not in ("Version", "Note"):
            raise self._error(403, "Forbidden", f"cannot create {kind} here")
        self._check_fields(kind, data)
        if not self._valid_link(data.get("project")):
            raise self._error(400, "Invalid project", "project is required")
        for name, value in data.items():
            if isinstance(value, (dict, list)) and value and not self._valid_link(value):
                raise self._error(400, "Invalid link", f"{name}: {value!r}")
        if kind == "Version" and "sg_status_list" in data:
            if data["sg_status_list"] not in dict(FLOW_STATUSES):
                raise self._error(400, "Invalid status", data["sg_status_list"])
        record = self._new(kind, **data)
        if kind == "Version" and session.get("user") and "user" not in data:
            record["user"] = self._link(session["user"])
        return 201, {"data": self._shape(record, None)}

    def _upload(self, method: str, version_id: str, field: str, query, raw: bytes):
        """Flow's upload: GET says where, PUT sends the bytes, POST completes it."""
        record = self._get("Version", version_id)
        if record is None:
            raise self._error(404, "Record not found", f"Version {version_id}")
        if field not in ("image", "sg_uploaded_movie"):
            raise self._error(400, "Invalid field", f"cannot upload to {field}")
        base = f"/api/v1/entity/versions/{version_id}/{field}/_upload"
        if method == "GET":
            filename = query.get("filename") or ""
            return 200, {
                "data": {
                    "timestamp": "2026-10-15T00:00:00Z",
                    "upload_type": "Thumbnail" if field == "image" else "Attachment",
                    "upload_id": None,
                    "storage_service": "sg",
                    "original_filename": filename,
                    "multipart_upload": False,
                },
                "links": {
                    "upload": f"{base}?signature=fake&filename={filename}",
                    "complete_upload": base,
                },
            }
        if method == "PUT":
            if query.get("signature") != "fake":
                raise self._error(403, "Forbidden", "bad upload signature")
            self.uploads[(record["id"], field)] = (query.get("filename") or "", raw)
            return 200, None
        if method == "POST":
            info = (_json(raw) or {}).get("upload_info") or {}
            name = info.get("original_filename") or ""
            sent = self.uploads.get((record["id"], field))
            if sent is None or sent[0] != name:
                raise self._error(400, "Upload not found", f"nothing uploaded for {name!r}")
            record[field] = {"name": name, "size": len(sent[1])}
            return 200, {"data": self._shape(record, [field])}
        raise self._error(405, "Method not allowed", method)

    def _update(self, kind: str, entity_id: str, data: dict[str, Any]):
        record = self._get(kind, entity_id)
        if record is None:
            raise self._error(404, "Record not found", f"{kind} {entity_id}")
        if kind != "Task" or set(data) != {"sg_status_list"}:
            raise self._error(403, "Forbidden", f"cannot update {sorted(data)} on {kind} here")
        if data["sg_status_list"] not in dict(FLOW_STATUSES):
            raise self._error(400, "Invalid status", str(data["sg_status_list"]))
        record.update(data)
        return 200, {"data": self._shape(record, ["sg_status_list"])}


# Serving --------------------------------------------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    server_state: FakeServer
    protocol_version = "HTTP/1.1"

    def log_message(self, *args: Any) -> None:  # quiet
        pass

    def _serve(self, method: str) -> None:
        split = urlsplit(self.path)
        query = {k: v[-1] for k, v in parse_qs(split.query).items()}
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            status, payload = self.server_state.serve(method, split.path, query, self.headers, raw)
        except Exception as exc:  # a fake's bug or a bad control call: say so, keep serving
            status, payload = 500, {"message": f"fake {self.server_state.label} error: {exc!r}"}
        out = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self) -> None:  # noqa: N802 - http.server's naming
        self._serve("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._serve("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._serve("PUT")


FAKES = {"ftrack": FakeFtrack, "flow": FakeFlow}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="A fake ftrack or Flow server for tests")
    parser.add_argument("--tracker", choices=sorted(FAKES), required=True)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args(argv)
    fake = FAKES[args.tracker]()
    url = fake.start(args.port)
    print(json.dumps({"event": "ready", "url": url}), flush=True)
    try:
        for _ in sys.stdin:  # serve until stdin closes (the parent went away)
            pass
    except KeyboardInterrupt:
        pass
    finally:
        fake.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
