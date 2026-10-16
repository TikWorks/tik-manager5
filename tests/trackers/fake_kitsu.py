"""A local fake Kitsu (zou) server for tests: the routes ``tik_manager5.trackers.kitsu`` calls.

Standard library only (``http.server``), so it runs anywhere the engine runs: in a pytest
thread (``FakeKitsu``) or as a process for the hub's tests::

    python tests/trackers/fake_kitsu.py [--port 0] [--fixture FILE]

prints ``{"event": "ready", "url": "http://127.0.0.1:PORT"}`` and serves until killed.

Data comes from ``tests/fixtures/kitsu/sintel_shorts.json``: answers shaped like Kitsu's,
with made-up ids. Logins: ``arda@studio.test`` / ``sintel-2026``, or the bot token
``bot-token-7f3a9c``. Tests change the "server" through methods (``rename``, ``delete``,
``cancel``, ``add_shot``, ``fail_with``) or the same over HTTP under ``/_fake/``
(``POST /_fake/rename {"id", "name"}``...). Nothing here ever talks to a real server.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import secrets
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit


def _png() -> bytes:
    """A 2x1 grey PNG, small enough to read here and real enough for Qt to show."""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", 2, 1, 8, 0, 0, 0, 0)
    pixels = zlib.compress(b"\x00\x80\x80")
    chunks = chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")
    return b"\x89PNG\r\n\x1a\n" + chunks


#: What a project's avatar answers with.
PICTURE = _png()
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "kitsu" / "sintel_shorts.json"

LOGIN = "arda@studio.test"
PASSWORD = "sintel-2026"
BOT_TOKEN = "bot-token-7f3a9c"


def _public(person: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in person.items() if not k.startswith("_")}


class FakeKitsu:
    """The fake server's state, and the server itself once ``start()`` is called."""

    def __init__(self, fixture: Path | str = FIXTURE):
        self.data = json.loads(Path(fixture).read_text(encoding="utf-8"))
        self.tokens: dict[str, dict[str, Any]] = {}
        #: Refresh tokens a login gave out (TM5-146); a test clears them to end every session.
        self.refresh_tokens: dict[str, dict[str, Any]] = {}
        for person in self.data["persons"]:
            if person.get("_token"):
                self.tokens[person["_token"]] = person
        self.requests: list[tuple[str, str]] = []
        #: Kitsu's event log, newest last: every change below adds one.
        self.events: list[dict[str, Any]] = [{"id": "e0", "created_at": "2026-09-14T16:00:00"}]
        self.failure: int | None = None
        #: Preview files made by add-preview, with what was uploaded to them.
        self.previews: list[dict[str, Any]] = []
        self._raw = b""
        self.lock = threading.RLock()
        self.server: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None

    # The fixture's shortcuts -----------------------------------------------------------
    @property
    def project(self) -> dict[str, Any]:
        return self.data["projects"][0]

    def find(self, name: str, kind: str | None = None) -> dict[str, Any]:
        """An asset, sequence, shot or episode by name."""
        for key in ("assets", "episodes", "sequences", "shots"):
            if kind is not None and key != kind:
                continue
            for item in self.data[key]:
                if item["name"] == name:
                    return item
        raise KeyError(name)

    def task(self, entity_name: str, task_type: str) -> dict[str, Any]:
        entity = self.find(entity_name)
        type_id = next(t["id"] for t in self.data["task_types"] if t["name"] == task_type)
        return next(
            t
            for t in self.data["tasks"]
            if t["entity_id"] == entity["id"] and t["task_type_id"] == type_id
        )

    def status_name(self, status_id: str) -> str:
        return next(s["name"] for s in self.data["task_status"] if s["id"] == status_id)

    # Changing the "server" ---------------------------------------------------------------
    def changed(self) -> None:
        """Log an event, as Kitsu does on every change (the mutators below call it)."""
        with self.lock:
            n = len(self.events)
            self.events.append({"id": f"e{n}", "created_at": f"2026-09-14T16:{n:02d}:00"})

    def rename(self, entity_id: str, name: str) -> None:
        self.changed()
        with self.lock:
            for key in ("assets", "episodes", "sequences", "shots"):
                for item in self.data[key]:
                    if item["id"] == entity_id:
                        item["name"] = name
                        return
        raise KeyError(entity_id)

    def delete(self, entity_id: str) -> None:
        self.changed()
        with self.lock:
            for key in ("assets", "episodes", "sequences", "shots", "tasks"):
                self.data[key] = [i for i in self.data[key] if i["id"] != entity_id]
            self.data["tasks"] = [t for t in self.data["tasks"] if t["entity_id"] != entity_id]

    def cancel(self, entity_id: str, canceled: bool = True) -> None:
        self.changed()
        with self.lock:
            for key in ("assets", "shots", "sequences"):
                for item in self.data[key]:
                    if item["id"] == entity_id:
                        item["canceled"] = canceled

    def set_data(self, entity_id: str, **values: Any) -> None:
        self.changed()
        with self.lock:
            for key in ("assets", "sequences", "shots"):
                for item in self.data[key]:
                    if item["id"] == entity_id:
                        item.setdefault("data", {}).update(values)

    def add_shot(self, name: str, sequence: str, **data: Any) -> dict[str, Any]:
        self.changed()
        with self.lock:
            seq = self.find(sequence, "sequences")
            shot = copy.deepcopy(self.data["shots"][0])
            shot.update(id=str(uuid.uuid4()), name=name, parent_id=seq["id"], data=dict(data))
            self.data["shots"].append(shot)
            return shot

    def add_task(self, entity_name: str, task_type: str) -> dict[str, Any]:
        self.changed()
        with self.lock:
            entity = self.find(entity_name)
            task = copy.deepcopy(self.data["tasks"][0])
            type_id = next(t["id"] for t in self.data["task_types"] if t["name"] == task_type)
            task.update(id=str(uuid.uuid4()), entity_id=entity["id"], task_type_id=type_id)
            self.data["tasks"].append(task)
            return task

    def fail_with(self, code: int | None) -> None:
        """Answer every API call with this HTTP status (None: behave again)."""
        self.failure = code

    @property
    def comments(self) -> list[dict[str, Any]]:
        return self.data["comments"]

    # Serving ----------------------------------------------------------------------------
    def start(self, port: int = 0) -> str:
        fake = self

        class Handler(_Handler):
            server_state = fake

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        server = self.server
        self.thread = threading.Thread(
            target=lambda: server.serve_forever(poll_interval=0.05), daemon=True
        )
        self.thread.start()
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

    def __enter__(self) -> FakeKitsu:
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    # Routes -----------------------------------------------------------------------------
    def answer(
        self,
        method: str,
        path: str,
        query: dict[str, str],
        body: Any,
        token: str | None,
        raw: bytes = b"",
    ):
        """(status, json) for one request."""
        with self.lock:
            self._raw = raw
            self.requests.append((method, path))
            if path.startswith("/_fake/"):
                return self._control(method, path, body)
            if self.failure is not None:
                return self.failure, {"message": "The server is having a bad day"}
            if method == "POST" and path == "/api/auth/login":
                return self._login(body)
            if method == "GET" and path == "/api/auth/refresh-token":
                return self._refresh_session(token)
            person = self.tokens.get(token or "")
            if person is None:
                return 401, {"msg": "Missing or invalid Authorization Header"}
            return self._route(method, path, query, body, person)

    def _login(self, body: Any):
        body = body if isinstance(body, dict) else {}
        for person in self.data["persons"]:
            if person.get("email") == body.get("email") and person.get("_password") == body.get(
                "password"
            ):
                token = "jwt-" + secrets.token_hex(16)
                self.tokens[token] = person
                refresh = "refresh-" + secrets.token_hex(8)
                self.refresh_tokens[refresh] = person
                return 200, {
                    "user": _public(person),
                    "organisation": {"name": "Studio", "hours_by_day": 8},
                    "login": True,
                    "access_token": token,
                    "refresh_token": refresh,
                    "ldap": False,
                }
        return 400, {"error": True, "login": False, "message": "Wrong password or email"}

    def _refresh_session(self, token: str | None):
        """Kitsu's ``GET auth/refresh-token``: the refresh token as the bearer, a new
        access token back (TM5-146)."""
        person = self.refresh_tokens.get(token or "")
        if person is None:
            return 401, {"msg": "Token has expired"}
        access = "jwt-" + secrets.token_hex(16)
        self.tokens[access] = person
        return 200, {"access_token": access}

    def _route(self, method: str, path: str, query: dict[str, str], body: Any, person):
        data = self.data
        parts = [p for p in path.split("/") if p][1:]  # drop "api"
        if method == "GET" and parts == ["auth", "authenticated"]:
            return 200, {
                "authenticated": True,
                "user": _public(person),
                "organisation": {"name": "Studio"},
            }
        if method == "GET" and parts == ["data", "projects"]:
            return 200, data["projects"]
        if method == "GET" and parts == ["data", "persons"]:
            return 200, [_public(p) for p in data["persons"]]
        if (
            method == "POST"
            and len(parts) == 6
            and parts[:2] == ["actions", "tasks"]
            and parts[3] == "comments"
            and parts[5] == "add-preview"
        ):
            comment = next((c for c in data["comments"] if c["id"] == parts[4]), None)
            if comment is None or comment["object_id"] != parts[2]:
                return 404, {"message": "Comment not found"}
            body = body if isinstance(body, dict) else {}
            preview = {
                "id": str(uuid.uuid4()),
                "task_id": parts[2],
                "comment_id": comment["id"],
                "revision": body.get("revision", 1),
                "status": "processing",
                "extension": "",
                "uploaded": 0,
                "filename": "",
            }
            self.previews.append(preview)
            comment["previews"] = [*comment.get("previews", []), preview["id"]]
            return 201, preview
        if method == "POST" and parts[:2] == ["pictures", "preview-files"] and len(parts) == 3:
            preview = next((p for p in self.previews if p["id"] == parts[2]), None)
            if preview is None:
                return 404, {"message": "Preview not found"}
            found = re.search(rb'filename="([^"]*)"', self._raw)
            if found is None:
                return 400, {"message": "No file"}
            filename = found.group(1).decode()
            preview.update(
                filename=filename,
                extension=filename.rsplit(".", 1)[-1],
                uploaded=len(self._raw),
                status="ready",
            )
            return 201, preview
        if (
            method == "PUT"
            and len(parts) == 4
            and parts[:2] == ["actions", "preview-files"]
            and parts[3] == "set-main-preview"
        ):
            preview = next((p for p in self.previews if p["id"] == parts[2]), None)
            if preview is None:
                return 404, {"message": "Preview not found"}
            task = next(t for t in data["tasks"] if t["id"] == preview["task_id"])
            for kind in ("assets", "shots", "sequences"):
                for entity in data[kind]:
                    if entity["id"] == task["entity_id"]:
                        entity["preview_file_id"] = preview["id"]
            return 200, {"id": task["entity_id"], "preview_file_id": preview["id"]}
        if method == "GET" and parts == ["data", "events", "last"]:
            limit = int(query.get("limit") or 100)
            return 200, list(reversed(self.events))[:limit]
        if method == "GET" and parts[:3] == ["pictures", "thumbnails", "projects"]:
            pid = parts[3].rsplit(".", 1)[0] if len(parts) == 4 else ""
            project = next((p for p in data["projects"] if p["id"] == pid), None)
            if project is None or not project.get("has_avatar"):
                return 404, {"message": "No picture"}
            return 200, PICTURE
        if method == "GET" and parts == ["data", "project-status"]:
            return 200, data["project_status"]
        if method == "GET" and parts == ["data", "task-status"]:
            return 200, data["task_status"]
        if method == "GET" and parts == ["data", "tasks"]:
            found = data["tasks"]
            if "project_id" in query:
                found = [t for t in found if t["project_id"] == query["project_id"]]
            return 200, found
        if method == "GET" and len(parts) == 3 and parts[:2] == ["data", "tasks"]:
            task = next((t for t in data["tasks"] if t["id"] == parts[2]), None)
            return (200, task) if task else (404, {"message": "Task not found"})
        if len(parts) >= 3 and parts[:2] == ["data", "projects"]:
            project = next((p for p in data["projects"] if p["id"] == parts[2]), None)
            if project is None:
                return 404, {"message": "Project not found"}
            if method == "GET" and len(parts) == 3:
                return 200, project
            if method == "GET" and len(parts) == 4:
                pid = project["id"]
                kind = parts[3]
                if kind == "asset-types":
                    used = {a["entity_type_id"] for a in data["assets"] if a["project_id"] == pid}
                    return 200, [t for t in data["entity_types"] if t["id"] in used]
                if kind in ("assets", "episodes", "sequences", "shots"):
                    return 200, [e for e in data[kind] if e["project_id"] == pid]
                if kind == "task-types":
                    return 200, data["task_types"]
        if method == "POST" and len(parts) == 4 and parts[0] == "actions" and parts[3] == "comment":
            task = next((t for t in data["tasks"] if t["id"] == parts[2]), None)
            if task is None:
                return 404, {"message": "Task not found"}
            body = body if isinstance(body, dict) else {}
            status_id = body.get("task_status_id")
            if status_id not in {s["id"] for s in data["task_status"]}:
                return 400, {"message": "Status not found"}
            author = person
            if body.get("person_id"):
                if person.get("role") not in ("admin", "manager") and not person.get("is_bot"):
                    return 403, {"message": "Only managers can comment for someone else"}
                author = next((p for p in data["persons"] if p["id"] == body["person_id"]), None)
                if author is None:
                    return 404, {"message": "Person not found"}
            comment = {
                "id": str(uuid.uuid4()),
                "type": "Comment",
                "object_id": task["id"],
                "object_type": "Task",
                "text": body.get("comment", ""),
                "task_status_id": status_id,
                "person_id": author["id"],
                "checklist": [],
                "pinned": None,
                "data": None,
                "replies": [],
                "mentions": [],
                "attachment_files": [],
            }
            task["task_status_id"] = status_id
            data["comments"].append(comment)
            return 201, comment
        return 404, {"message": f"No route for {method} {path}"}

    def _control(self, method: str, path: str, body: Any):
        body = body if isinstance(body, dict) else {}
        action = path[len("/_fake/") :]
        if method == "GET" and action == "comments":
            return 200, self.comments
        if method == "GET" and action == "requests":
            return 200, [list(r) for r in self.requests]
        if method == "POST" and action == "rename":
            self.rename(body["id"], body["name"])
        elif method == "POST" and action == "rename_named":
            self.rename(self.find(body["old"])["id"], body["name"])
        elif method == "POST" and action == "delete":
            self.delete(body["id"])
        elif method == "POST" and action == "add_shot":
            return 200, self.add_shot(body["name"], body["sequence"], **body.get("data", {}))
        elif method == "POST" and action == "fail_with":
            self.fail_with(body.get("code"))
        else:
            return 404, {"message": f"no fake control {action}"}
        return 200, {"ok": True}


class _Handler(BaseHTTPRequestHandler):
    server_state: FakeKitsu
    protocol_version = "HTTP/1.1"

    def log_message(self, *args: Any) -> None:  # quiet
        pass

    def _serve(self, method: str) -> None:
        split = urlsplit(self.path)
        query = {k: v[-1] for k, v in parse_qs(split.query).items()}
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            body = None
        auth = self.headers.get("Authorization") or ""
        token = auth[len("Bearer ") :] if auth.startswith("Bearer ") else None
        try:
            status, payload = self.server_state.answer(method, split.path, query, body, token, raw)
        except Exception as exc:  # a fake's bug or a bad control call: say so, keep serving
            status, payload = 500, {"message": f"fake Kitsu error: {exc!r}"}
        picture = isinstance(payload, bytes)
        out = payload if picture else json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "image/png" if picture else "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self) -> None:  # noqa: N802 - http.server's naming
        self._serve("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._serve("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._serve("PUT")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="A fake Kitsu server for tests")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--fixture", default=str(FIXTURE))
    args = parser.parse_args(argv)
    fake = FakeKitsu(args.fixture)
    url = fake.start(args.port)
    print(json.dumps({"event": "ready", "url": url}), flush=True)
    try:
        # Serve until stdin closes (the parent went away) or we are killed.
        for _ in sys.stdin:
            pass
    except KeyboardInterrupt:
        pass
    finally:
        fake.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
