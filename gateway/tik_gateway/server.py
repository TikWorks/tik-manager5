"""The gateway's HTTP front: ``http.server``, one thread per request, JSON in and out.

Every request is audit-logged when it ends, whatever happened: who (seat and session, when
the token verified), from where, what (method, path, the engine action and the record it
targeted), and how it ended (status and outcome). File reads are logged like everything
else. The audit log is append-only.

HTTPS: give ``--tls-cert`` and ``--tls-key`` (the standard library's ``ssl``), or put a
reverse proxy in front. The protocol is in ``tik_manager5.seats.protocol``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import socket
import ssl
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from tik_gateway.db import GatewayDb
from tik_gateway.service import GatewayError, GatewayService, Session, Settings
from tik_manager5.core.errors import (
    ClaimCollision,
    IncrementVersionRequired,
    PermissionDenied,
    RecordExists,
    TikError,
)
from tik_manager5.engine.errors import NameCollision
from tik_manager5.seats import protocol

__all__ = ["GatewayServer", "make_server"]

LOG = logging.getLogger(__name__)

_RECORD = re.compile(r"^/v1/records/([^/]+)$")
_FILE = re.compile(r"^/v1/files/([^/]+)$")
#: How long a refused request's unread body is waited for, per read, and how far past
#: the largest JSON body it is read before the connection closes anyway.
_DRAIN_SECONDS = 0.5
_DRAIN_MARGIN = 64 * 1024
#: How long one socket read or write may wait: an idle keep-alive connection, a stalled
#: TLS handshake or a stalled upload is dropped after it instead of holding a thread.
_IDLE_SECONDS = 60


class _Handler(BaseHTTPRequestHandler):
    server: GatewayServer
    server_version = "tik-gateway/1"
    protocol_version = "HTTP/1.1"
    timeout = _IDLE_SECONDS

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib name
        LOG.info("%s %s", self.address_string(), format % args)

    # Plumbing ----------------------------------------------------------------------------
    def _send(self, status: int, doc: dict[str, Any]) -> None:
        if self._answered:
            # A streamed answer has begun: another written now would land in its body.
            self.close_connection = True
            return
        refused_post = status >= 400 and self.command == "POST"
        if refused_post:
            self.close_connection = True  # its body may be unread
        # The audit row is written before the answer leaves: no answer goes unlogged.
        self._audit(status, str(doc.get("error") or "ok"), str(doc.get("message") or ""))
        raw = json.dumps(doc, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)
        if refused_post:
            self._drain()

    def _drain(self) -> None:
        """Read and drop what the client still sends, then let the connection close.

        Windows resets a connection closed with unread bytes in it, and the client then
        loses the answer just sent. So the answer is flushed, the sending side shut, and
        the rest read for a moment: never more than the largest JSON body plus a margin,
        nor longer than ``_DRAIN_SECONDS`` per read."""
        try:
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            self.connection.settimeout(_DRAIN_SECONDS)
            budget = protocol.MAX_JSON + _DRAIN_MARGIN
            while budget > 0:
                chunk = self.connection.recv(min(65536, budget))
                if not chunk:
                    break
                budget -= len(chunk)
        except OSError:
            pass  # the client is gone or slow: nothing more to do

    def _json_body(self) -> dict[str, Any]:
        length = self._length()
        if length > protocol.MAX_JSON:
            self.close_connection = True
            raise GatewayError(413, "too_large", "request body too large")
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            raise GatewayError(400, "bad_request", "body is not JSON") from None
        if not isinstance(body, dict):
            raise GatewayError(400, "bad_request", "body must be a JSON object")
        return body

    def _length(self) -> int:
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            raise GatewayError(411, "length_required", "Content-Length is required") from None
        if length < 0:
            raise GatewayError(400, "bad_request", "bad Content-Length")
        return length

    def _session(self) -> Session:
        header = self.headers.get("Authorization", "")
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        session = self.server.service.authenticate(token)
        self._audit_session = session
        return session

    def _run(self, method: str) -> None:
        self._audit_session: Session | None = None
        self._audit_extra: dict[str, Any] = {}
        self._audited = False
        self._answered = False  # set once a streamed answer's headers are out
        status, outcome, detail = 200, "ok", ""
        try:
            status = self._route(method)
        except GatewayError as err:
            status, outcome, detail = err.status, err.code, err.message
            if err.seat_id:
                self._audit_extra.setdefault("seat_id", err.seat_id)
            if err.project_id:
                self._audit_extra.setdefault("project_id", err.project_id)
            if err.status == 413:
                self.close_connection = True
            self._send(status, {"error": err.code, "message": err.message})
        except PermissionDenied as exc:
            status, outcome, detail = 403, "forbidden", str(exc)
            self._send(status, {"error": outcome, "message": detail})
        except (NameCollision, RecordExists, ClaimCollision, IncrementVersionRequired) as exc:
            status, outcome, detail = 409, "conflict", str(exc)
            self._send(status, {"error": outcome, "message": detail})
        except (TikError, ValueError) as exc:
            status, outcome, detail = 400, "bad_request", str(exc)
            self._send(status, {"error": outcome, "message": detail})
        except (BrokenPipeError, ConnectionResetError):
            status, outcome, detail = 499, "disconnected", "the client went away"
        except (socket.timeout, TimeoutError):  # distinct classes before Python 3.10
            self.close_connection = True
            status, outcome, detail = 408, "timeout", "the client stopped sending"
        except Exception:  # pragma: no cover - a bug; never leak a traceback
            LOG.exception("gateway request failed")
            status, outcome, detail = 500, "internal", "gateway error"
            try:
                self._send(status, {"error": "internal", "message": "gateway error"})
            except OSError:
                pass
        finally:
            self._audit(status, outcome, detail)  # when nothing was sent (a disconnect)

    def _audit(self, status: int, outcome: str, detail: str) -> None:
        if self._audited:
            return
        self._audited = True
        method = self.command
        session = self._audit_session
        info = dict(self._audit_extra)
        if session is not None:
            info.update(session.audit)
        try:
            self.server.db.audit(
                method=method,
                path=self.path,
                status=status,
                outcome=outcome,
                project_id=session.project_id if session else info.get("project_id"),
                seat_id=session.seat_id if session else info.get("seat_id"),
                session_id=session.session_id if session else None,
                remote=self.client_address[0] if self.client_address else "",
                action=str(info.get("action") or ""),
                target=info.get("target"),
                detail=str(info.get("detail") or detail or ""),
            )
        except Exception:  # pragma: no cover - the audit must never hide the answer
            LOG.exception("could not write the audit log")

    def do_GET(self) -> None:  # noqa: N802 - stdlib name
        self._run("GET")

    def do_POST(self) -> None:  # noqa: N802 - stdlib name
        self._run("POST")

    # Routes ------------------------------------------------------------------------------
    def _route(self, method: str) -> int:
        service = self.server.service
        parts = urlsplit(self.path)
        path, query = parts.path, parse_qs(parts.query)

        def arg(name: str) -> str:
            values = query.get(name) or [""]
            return values[0]

        if method == "GET" and path == "/v1/health":
            self._audit_extra["action"] = "health"
            self._send(200, {"ok": True, "service": protocol.SERVICE, "api": protocol.API_VERSION})
            return 200
        if method == "POST" and path == "/v1/join":
            self._audit_extra["action"] = "join"
            answer = service.join(str(self._json_body().get("invitation") or ""))
            self._audit_extra.update(
                {"seat_id": answer["seat"]["id"], "project_id": answer["project"]["id"]}
            )
            self._send(200, answer)
            return 200
        if method == "POST" and path == "/v1/token":
            self._audit_extra["action"] = "refresh"
            answer = service.refresh(str(self._json_body().get("refresh_token") or ""))
            self._audit_extra.update(
                {"seat_id": answer["seat"]["id"], "project_id": answer["project"]["id"]}
            )
            self._send(200, answer)
            return 200

        session = self._session()
        if method == "GET" and path == "/v1/seat":
            self._send(200, service.seat_status(session))
        elif method == "GET" and path == "/v1/view":
            self._send(200, service.view(session))
        elif method == "GET" and path == "/v1/submissions":
            self._send(200, service.submissions(session))
        elif method == "GET" and (m := _RECORD.match(path)):
            self._send(200, service.record(session, unquote(m.group(1))))
        elif method == "GET" and (m := _FILE.match(path)):
            self._send_file(service.file(session, unquote(m.group(1)), arg("role")))
        elif method == "POST" and path == "/v1/uploads":
            length = self._length()
            answer = service.upload(
                session,
                arg("target"),
                arg("purpose"),
                arg("name"),
                self.rfile,
                length,
                self.headers.get(protocol.SHA_HEADER),
            )
            self._send(200, answer)
        elif method == "POST" and path == "/v1/works":
            body = self._json_body()
            record = service.create_work(
                session,
                str(body.get("category_id") or ""),
                str(body.get("name") or ""),
                str(body.get("dcc") or ""),
            )
            self._send(200, record)
        elif method == "POST" and path == "/v1/work_versions":
            self._send(200, service.save_work_version(session, self._json_body()))
        elif method == "POST" and path == "/v1/submissions":
            self._send(200, service.submit(session, self._json_body()))
        else:
            raise GatewayError(404, "not_found", "no such path")
        return 200

    def _send_file(self, found) -> None:
        path, sha, size = found
        # Opened before the headers go out: a file purged since it was checked is a clean
        # 404, not a 200 with an answer written into its body.
        try:
            handle = open(path, "rb")
        except FileNotFoundError:
            raise GatewayError(404, "not_found", "the file is missing") from None
        with handle:
            self._audit(200, "ok", "")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(size))
            self.send_header(protocol.SHA_HEADER, sha)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self._answered = True
            remaining = size
            try:
                while remaining > 0:
                    chunk = handle.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, socket.timeout, TimeoutError):
                raise
            except OSError:
                # A read failed midway: the answer has begun, so another cannot follow.
                LOG.warning("could not stream %s", path, exc_info=True)
                self.close_connection = True
                return
            if remaining > 0:
                # The file shrank: the client sees the connection end short of its length.
                LOG.warning("%s ended %d bytes short", path, remaining)
                self.close_connection = True


class GatewayServer(ThreadingHTTPServer):
    """``ThreadingHTTPServer`` bound to a ``GatewayService``. ``url`` is where seats reach it."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        service: GatewayService,
        host: str = protocol.DEFAULT_HOST,
        port: int = 0,
        tls: ssl.SSLContext | None = None,
    ):
        self.service = service
        self.db = service.db
        self.tls = tls is not None
        self._tls_context = tls
        super().__init__((host, port), _Handler)

    def get_request(self):
        # Wrap each accepted connection without shaking hands here: the handshake runs on
        # the first read, in the request's own thread, so a slow client cannot stall accept.
        connection, address = super().get_request()
        if self._tls_context is not None:
            connection = self._tls_context.wrap_socket(
                connection, server_side=True, do_handshake_on_connect=False
            )
        return connection, address

    @property
    def url(self) -> str:
        host, port = self.server_address[:2]
        if ":" in str(host):
            host = f"[{host}]"
        return f"{'https' if self.tls else 'http'}://{host}:{port}"


def tls_context(cert: str | os.PathLike[str], key: str | os.PathLike[str]) -> ssl.SSLContext:
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(cert), str(key))
    return context


def make_server(
    db_path: str | os.PathLike[str],
    host: str = protocol.DEFAULT_HOST,
    port: int = protocol.DEFAULT_PORT,
    *,
    data_dir: str | os.PathLike[str] | None = None,
    settings: Settings | None = None,
    tls: ssl.SSLContext | None = None,
) -> GatewayServer:
    """A gateway on ``db_path`` bound to ``host:port`` (port 0 picks a free one). Staged
    uploads go to ``data_dir`` (default: ``<db name>-data`` beside the database)."""
    db = GatewayDb(db_path)
    if data_dir is None:
        data_dir = os.fspath(db_path) + "-data"
    service = GatewayService(db, data_dir, settings)
    service.sweep_uploads()
    return GatewayServer(service, host, port, tls)
