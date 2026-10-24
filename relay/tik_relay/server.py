"""The relay: a tiny HTTP service that hands out version numbers from one place.

On a sync folder (Dropbox, Google Drive, OneDrive) two machines can both create
``v00006.claim``: each machine's "exclusive create" only sees its own copy, and the
sync tool makes a conflict copy later. The relay closes that gap. It keeps, per
project and per stream (a work, or a publish), the last number it handed out, and
gives the next one to whoever asks first. Engines still write their claim files
with the relay's number, so the project on disk looks exactly as before.

What it stores, in one SQLite file: project ids with their shared secret, and per
stream the numbers handed out with the owner token and request id of each. Never
files, never record bodies, never names, users or paths.

Standard library only: ``http.server`` and ``sqlite3``. Run it with
``tik relay serve``; see ``docs/decisions/0004-relay.md``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import socket
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from tik_manager5.relay import protocol

__all__ = ["RelayDb", "RelayServer", "RelayRequestError", "make_server"]

LOG = logging.getLogger(__name__)

SCHEMA_VERSION = 1
_MAX_TEXT = 200
_PATH = re.compile(r"^/v1/([a-z]+)$")
#: How long a refused request's unread body is waited for, per read, and how far past
#: the largest body allowed it is read before the connection closes anyway.
_DRAIN_SECONDS = 0.5
_DRAIN_MARGIN = 64 * 1024
#: How long one socket read or write may wait: an idle keep-alive connection or a stalled
#: body is dropped after it instead of holding a thread. Bodies are small (MAX_BODY).
_IDLE_SECONDS = 60

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS projects (
    project_id TEXT PRIMARY KEY,
    secret TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS streams (
    project_id TEXT NOT NULL,
    stream_id TEXT NOT NULL,
    last INTEGER NOT NULL,
    PRIMARY KEY (project_id, stream_id)
);
CREATE TABLE IF NOT EXISTS claims (
    project_id TEXT NOT NULL,
    stream_id TEXT NOT NULL,
    number INTEGER NOT NULL,
    owner_token TEXT NOT NULL,
    state TEXT NOT NULL,
    request_id TEXT NOT NULL,
    PRIMARY KEY (project_id, stream_id, number),
    UNIQUE (project_id, request_id)
);
"""


class RelayRequestError(Exception):
    """A request the relay refuses. ``status`` is the HTTP status, ``code`` a stable word."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _text(body: dict[str, Any], key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value or len(value) > _MAX_TEXT:
        raise RelayRequestError(
            HTTPStatus.BAD_REQUEST, "bad_request", f"{key} must be a string of 1..{_MAX_TEXT}"
        )
    return value


def _number(body: dict[str, Any], key: str, minimum: int) -> int:
    value = body.get(key, minimum)
    if isinstance(value, bool) or not isinstance(value, int):
        raise RelayRequestError(HTTPStatus.BAD_REQUEST, "bad_request", f"{key} must be an integer")
    if not minimum <= value <= protocol.MAX_NUMBER:
        raise RelayRequestError(
            HTTPStatus.BAD_REQUEST,
            "bad_request",
            f"{key} must be between {minimum} and {protocol.MAX_NUMBER}",
        )
    return value


class RelayDb:
    """The relay's state: one SQLite file. Safe from many threads and many processes.

    Every change runs in ``BEGIN IMMEDIATE``, so two relay processes on one file
    still never hand out one number twice. ``synchronous=FULL``: a number is on
    disk before its answer leaves, so a crash never hands it out again.
    """

    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = not self.path.exists()
        self._conn = sqlite3.connect(
            str(self.path), isolation_level=None, check_same_thread=False, timeout=30.0
        )
        if new:
            try:
                os.chmod(self.path, 0o600)  # it holds the shared secrets
            except OSError:
                pass
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=FULL")
            self._conn.executescript(_SCHEMA)
            self._conn.execute(
                "INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    # Projects --------------------------------------------------------------------
    def add_project(self, project_id: str, name: str = "") -> str:
        """Register a project and return a new shared secret.

        Adding a project again replaces its secret: that is how a secret is rotated.
        """
        if not project_id or len(project_id) > _MAX_TEXT:
            raise ValueError("project id must be a string of 1..200 characters")
        # Hex, not base64: a secret starting with "-" reads as an option after --secret.
        secret = secrets.token_hex(32)
        with self._write() as conn:
            conn.execute(
                "INSERT INTO projects (project_id, secret, name) VALUES (?, ?, ?) "
                "ON CONFLICT (project_id) DO UPDATE SET secret = excluded.secret, "
                "name = excluded.name",
                (project_id, secret, name),
            )
        return secret

    def remove_project(self, project_id: str) -> bool:
        """Forget a project's secret. Its numbers stay, so re-adding it continues them."""
        with self._write() as conn:
            cur = conn.execute("DELETE FROM projects WHERE project_id = ?", (project_id,))
        return cur.rowcount > 0

    def secret(self, project_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT secret FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone()
        return None if row is None else str(row[0])

    def projects(self) -> list[tuple[str, str]]:
        """(project id, name) of every registered project."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT project_id, name FROM projects ORDER BY project_id"
            ).fetchall()
        return [(str(a), str(b)) for a, b in rows]

    # Numbers ---------------------------------------------------------------------
    def claim(
        self, project_id: str, stream_id: str, owner_token: str, hint: int, request_id: str
    ) -> tuple[int, bool]:
        """The next number of the stream, above ``hint``: (number, replayed).

        A retry with the same ``request_id`` gets the same number back
        (``replayed`` True) and burns nothing.
        """
        with self._write() as conn:
            row = conn.execute(
                "SELECT stream_id, number, owner_token FROM claims "
                "WHERE project_id = ? AND request_id = ?",
                (project_id, request_id),
            ).fetchone()
            if row is not None:
                if row[0] != stream_id or row[2] != owner_token:
                    raise RelayRequestError(
                        HTTPStatus.CONFLICT,
                        "request_reused",
                        "this request id was already used for another claim",
                    )
                return int(row[1]), True
            last_row = conn.execute(
                "SELECT last FROM streams WHERE project_id = ? AND stream_id = ?",
                (project_id, stream_id),
            ).fetchone()
            last = int(last_row[0]) if last_row is not None else 0
            number = max(last, hint) + 1
            if number > protocol.MAX_NUMBER:
                raise RelayRequestError(
                    HTTPStatus.BAD_REQUEST, "exhausted", "this stream has no numbers left"
                )
            conn.execute(
                "INSERT INTO claims (project_id, stream_id, number, owner_token, state, "
                "request_id) VALUES (?, ?, ?, ?, 'claimed', ?)",
                (project_id, stream_id, number, owner_token, request_id),
            )
            conn.execute(
                "INSERT INTO streams (project_id, stream_id, last) VALUES (?, ?, ?) "
                "ON CONFLICT (project_id, stream_id) DO UPDATE SET last = excluded.last",
                (project_id, stream_id, number),
            )
        return number, False

    def abandon(self, project_id: str, stream_id: str, number: int, owner_token: str) -> str:
        """Mark a number abandoned by its owner. It is never handed out again. Idempotent."""
        with self._write() as conn:
            row = conn.execute(
                "SELECT owner_token, state FROM claims "
                "WHERE project_id = ? AND stream_id = ? AND number = ?",
                (project_id, stream_id, number),
            ).fetchone()
            if row is None:
                raise RelayRequestError(
                    HTTPStatus.NOT_FOUND, "not_found", "the relay never handed out this number"
                )
            if row[0] != owner_token:
                raise RelayRequestError(
                    HTTPStatus.FORBIDDEN, "not_owner", "this number belongs to someone else"
                )
            conn.execute(
                "UPDATE claims SET state = 'abandoned' "
                "WHERE project_id = ? AND stream_id = ? AND number = ?",
                (project_id, stream_id, number),
            )
        return "abandoned"

    def status(self, project_id: str, stream_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            streams = self._conn.execute(
                "SELECT COUNT(*) FROM streams WHERE project_id = ?", (project_id,)
            ).fetchone()[0]
            out: dict[str, Any] = {"project": project_id, "streams": int(streams)}
            if stream_id is not None:
                last = self._conn.execute(
                    "SELECT last FROM streams WHERE project_id = ? AND stream_id = ?",
                    (project_id, stream_id),
                ).fetchone()
                counts = dict(
                    self._conn.execute(
                        "SELECT state, COUNT(*) FROM claims WHERE project_id = ? AND "
                        "stream_id = ? GROUP BY state",
                        (project_id, stream_id),
                    ).fetchall()
                )
                out["stream"] = {
                    "stream": stream_id,
                    "last": int(last[0]) if last else 0,
                    "claimed": int(counts.get("claimed", 0)),
                    "abandoned": int(counts.get("abandoned", 0)),
                }
        return out

    # Requests --------------------------------------------------------------------
    def handle(self, op: str, body: dict[str, Any]) -> dict[str, Any]:
        """Run one verified request body. Raises ``RelayRequestError``."""
        project_id = _text(body, "project")
        if op == "claim":
            stream_id = _text(body, "stream")
            number, replayed = self.claim(
                project_id,
                stream_id,
                _text(body, "owner_token"),
                _number(body, "hint", 0),
                _text(body, "request_id"),
            )
            return {"stream": stream_id, "number": number, "replayed": replayed}
        if op == "abandon":
            stream_id = _text(body, "stream")
            number = _number(body, "number", 1)
            state = self.abandon(project_id, stream_id, number, _text(body, "owner_token"))
            return {"stream": stream_id, "number": number, "state": state}
        if op == "status":
            stream_id = body.get("stream")
            if stream_id is not None:
                stream_id = _text(body, "stream")
            return self.status(project_id, stream_id)
        raise RelayRequestError(HTTPStatus.NOT_FOUND, "unknown_op", f"no op {op!r}")


class _Handler(BaseHTTPRequestHandler):
    server: RelayServer
    server_version = "tik-relay/1"
    protocol_version = "HTTP/1.1"
    timeout = _IDLE_SECONDS

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib name
        LOG.info("%s %s", self.address_string(), format % args)

    def _send(self, status: int, doc: dict[str, Any]) -> None:
        raw = json.dumps(doc, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)

    def _error(self, err: RelayRequestError) -> None:
        self._send(err.status, {"error": err.code, "message": err.message})

    def _drain(self) -> None:
        """Read and drop what the client still sends, then let the connection close.

        Windows resets a connection closed with unread bytes in it, and the client then
        loses the answer just sent. So the answer is flushed, the sending side shut, and
        the rest read for a moment: never more than the largest body plus a margin, nor
        longer than ``_DRAIN_SECONDS`` per read."""
        try:
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            self.connection.settimeout(_DRAIN_SECONDS)
            budget = protocol.MAX_BODY + _DRAIN_MARGIN
            while budget > 0:
                chunk = self.connection.recv(min(65536, budget))
                if not chunk:
                    break
                budget -= len(chunk)
        except OSError:
            pass  # the client is gone or slow: nothing more to do

    def do_GET(self) -> None:  # noqa: N802 - stdlib name
        if self.path == "/v1/health":
            self._send(
                HTTPStatus.OK,
                {"ok": True, "service": protocol.SERVICE, "api": protocol.API_VERSION},
            )
            return
        self._error(RelayRequestError(HTTPStatus.NOT_FOUND, "not_found", "no such path"))

    def do_POST(self) -> None:  # noqa: N802 - stdlib name
        self._body_read = False
        try:
            self._send(HTTPStatus.OK, self._post())
        except RelayRequestError as err:
            if not self._body_read:
                # The body is still in the connection: it cannot be reused, or the body
                # would be read as the next request.
                self.close_connection = True
            self._error(err)
            if not self._body_read:
                self._drain()
        except (socket.timeout, TimeoutError):  # distinct classes before Python 3.10
            LOG.info("%s stopped sending; connection dropped", self.address_string())
            self.close_connection = True
        except Exception:  # pragma: no cover - a bug; never leak a traceback
            LOG.exception("relay request failed")
            try:
                self._error(
                    RelayRequestError(HTTPStatus.INTERNAL_SERVER_ERROR, "internal", "relay error")
                )
            except OSError:
                pass

    def _post(self) -> dict[str, Any]:
        match = _PATH.match(self.path)
        if match is None or match.group(1) not in protocol.OPS:
            raise RelayRequestError(HTTPStatus.NOT_FOUND, "not_found", "no such path")
        op = match.group(1)
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise RelayRequestError(
                HTTPStatus.LENGTH_REQUIRED, "length_required", "Content-Length is required"
            ) from None
        if length < 0 or length > protocol.MAX_BODY:
            raise RelayRequestError(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "too_large", "request body too large"
            )
        raw = self.rfile.read(length)
        self._body_read = True
        project_id = self.headers.get(protocol.PROJECT_HEADER, "")
        secret = self.server.db.secret(project_id) if project_id else None
        # Unknown project and bad signature answer alike: no probing for project ids.
        if secret is None or not protocol.verify(
            secret, raw, self.headers.get(protocol.SIGNATURE_HEADER)
        ):
            raise RelayRequestError(
                HTTPStatus.UNAUTHORIZED,
                "unauthorized",
                "the relay does not accept this project's secret",
            )
        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise RelayRequestError(
                HTTPStatus.BAD_REQUEST, "bad_request", "body is not JSON"
            ) from None
        if not isinstance(body, dict) or body.get("op") != op or body.get("project") != project_id:
            raise RelayRequestError(
                HTTPStatus.BAD_REQUEST, "bad_request", "body op and project must match the request"
            )
        return self.server.db.handle(op, body)


class RelayServer(ThreadingHTTPServer):
    """``ThreadingHTTPServer`` bound to a ``RelayDb``. ``url`` is where clients reach it."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, db: RelayDb, host: str = protocol.DEFAULT_HOST, port: int = 0):
        self.db = db
        super().__init__((host, port), _Handler)

    @property
    def url(self) -> str:
        host, port = self.server_address[:2]
        if ":" in str(host):
            host = f"[{host}]"
        return f"http://{host}:{port}"


def make_server(
    db_path: str | os.PathLike[str],
    host: str = protocol.DEFAULT_HOST,
    port: int = protocol.DEFAULT_PORT,
) -> RelayServer:
    """A relay on ``db_path`` bound to ``host:port`` (port 0 picks a free one)."""
    return RelayServer(RelayDb(db_path), host, port)
