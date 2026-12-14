"""HTTP transport: JSON-RPC 2.0 over ``POST /rpc`` on 127.0.0.1.

Every request must pass, in this order:

1. the peer is a loopback address (403);
2. the ``Host`` header is exactly ``127.0.0.1:<port>`` or ``localhost:<port>`` (403,
   defeats DNS rebinding);
3. no ``Origin`` or ``Sec-Fetch-*`` header: browsers add these and the hub never
   does (403);
4. ``POST`` to ``/rpc`` (405 / 404);
5. ``Authorization: Bearer <token>`` with the per-launch token, compared in
   constant time (401);
6. a ``Content-Length`` no larger than the limit, no chunked bodies (411 / 413);
7. ``Content-Type: application/json`` (415).

Transport rejections answer with a small JSON body ``{"error": "..."}`` and are
not JSON-RPC responses. Everything past the gate is handled by
:class:`tik_manager5.sidecar.api.Dispatcher`.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import logging
import secrets
import socket
import socketserver
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tik_manager5.sidecar.api import Dispatcher

__all__ = ["DEFAULT_MAX_BODY", "RPC_PATH", "SidecarServer", "is_loopback", "new_token"]

LOG = logging.getLogger(__name__)

DEFAULT_MAX_BODY = 1024 * 1024
RPC_PATH = "/rpc"
#: How long a refused request's unread body is waited for, per read, and how far past
#: the largest body allowed it is read before the connection closes anyway.
_DRAIN_SECONDS = 0.5
_DRAIN_MARGIN = 64 * 1024


def new_token() -> str:
    return secrets.token_urlsafe(32)


def is_loopback(address: str) -> bool:
    """True for 127.0.0.0/8, ::1 and IPv4-mapped loopback. False for anything unparsable."""
    try:
        peer = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    mapped = getattr(peer, "ipv4_mapped", None)
    return peer.is_loopback or (mapped is not None and mapped.is_loopback)


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    sidecar: SidecarServer

    def server_bind(self) -> None:
        # HTTPServer.server_bind names the server with socket.getfqdn(host), a reverse DNS
        # lookup the sidecar never uses. On macOS it can stall for 30 s or more, so a DCC's
        # Tik Manager start (and a hub attaching to it) waited that long.
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name, self.server_port = str(host), int(port)

    def handle_error(self, request, client_address) -> None:
        # The client gave up on a request (the hub closed, or cancelled a long poll): nothing
        # to report. socketserver would print a traceback to stderr, which in a DCC is its
        # script editor.
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            LOG.debug("client %s dropped the connection", client_address)
            return
        super().handle_error(request, client_address)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "tik-sidecar"
    sys_version = ""
    #: Seconds an idle keep-alive connection may hold a thread.
    timeout = 60
    server: _HTTPServer

    def log_message(self, format: str, *args) -> None:  # noqa: A002 - stdlib signature
        LOG.debug("%s %s", self.address_string(), format % args)

    # Responses -----------------------------------------------------------
    def _send(self, status: int, body: bytes | None, headers: dict[str, str] | None = None):
        self.send_response(status)
        if body is not None:
            self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body or b"")))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _reject(self, status: int, message: str, headers: dict[str, str] | None = None) -> None:
        # The body (if any) was not read, so the connection cannot be reused.
        self.close_connection = True
        self._send(status, json.dumps({"error": message}).encode("utf-8"), headers)
        self._drain()

    def _drain(self) -> None:
        """Read and drop what the client still sends, then let the connection close.

        Windows resets a connection closed with unread bytes in it, and the client then
        loses the response just sent. So the reply is flushed, the sending side shut, and
        the rest read for a moment, never more than the largest body allowed plus a
        margin, nor longer than ``_DRAIN_SECONDS`` per read."""
        try:
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            self.connection.settimeout(_DRAIN_SECONDS)
            budget = self.server.sidecar.max_body + _DRAIN_MARGIN
            while budget > 0:
                chunk = self.connection.recv(min(65536, budget))
                if not chunk:
                    break
                budget -= len(chunk)
        except OSError:
            pass  # the client is gone or slow: nothing more to do

    # Gate ----------------------------------------------------------------
    def _gate(self) -> bool:
        """Checks 1-3. True when the request may go on."""
        sidecar = self.server.sidecar
        if not is_loopback(self.client_address[0]):
            self._reject(403, "loopback clients only")
            return False
        host = (self.headers.get("Host") or "").strip().lower()
        if host not in sidecar.allowed_hosts:
            self._reject(403, "bad Host header")
            return False
        if self.headers.get("Origin") is not None or any(
            key.lower().startswith("sec-fetch-") for key in self.headers.keys()
        ):
            self._reject(403, "browser requests are not accepted")
            return False
        return True

    def _authorized(self) -> bool:
        header = self.headers.get("Authorization") or ""
        scheme, _, supplied = header.partition(" ")
        expected = self.server.sidecar.token.encode("utf-8")
        ok = scheme == "Bearer" and hmac.compare_digest(supplied.encode("utf-8"), expected)
        if not ok:
            self._reject(401, "missing or wrong bearer token", {"WWW-Authenticate": "Bearer"})
        return ok

    def _other_method(self) -> None:
        if self._gate():
            self._reject(405, "use POST", {"Allow": "POST"})

    do_GET = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _other_method

    def do_POST(self) -> None:
        sidecar = self.server.sidecar
        sidecar._begin()
        try:
            self._post()
        finally:
            sidecar._end()

    def _post(self) -> None:
        if not self._gate():
            return
        if self.path != RPC_PATH:
            self._reject(404, f"not found; POST to {RPC_PATH}")
            return
        if not self._authorized():
            return
        if self.headers.get("Transfer-Encoding"):
            self._reject(411, "chunked bodies are not accepted; send Content-Length")
            return
        raw_length = self.headers.get("Content-Length")
        try:
            length = int(raw_length) if raw_length is not None else -1
        except ValueError:
            length = -1
        if length < 0:
            self._reject(411, "Content-Length required")
            return
        if length > self.server.sidecar.max_body:
            self._reject(413, f"body larger than {self.server.sidecar.max_body} bytes")
            return
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            self._reject(415, "Content-Type must be application/json")
            return
        body = self.rfile.read(length)
        if len(body) != length:
            self.close_connection = True
            return
        response = self.server.sidecar.dispatcher.handle_bytes(body)
        if response is None:
            self._send(204, None)
        else:
            self._send(200, response)


class SidecarServer:
    """The threaded HTTP server, its token and the idle watchdog.

    ``start()`` serves on a background thread. ``stop_event`` is set when the
    server should exit (idle timeout, ``engine.shutdown``, a signal); the owner
    waits on it and calls ``close()``.
    """

    def __init__(
        self,
        dispatcher: Dispatcher,
        *,
        port: int = 0,
        max_body: int = DEFAULT_MAX_BODY,
        idle_timeout: float | None = None,
    ):
        self.dispatcher = dispatcher
        self.token = new_token()
        self.max_body = max_body
        self.idle_timeout = idle_timeout if idle_timeout and idle_timeout > 0 else None
        self.stop_event = threading.Event()
        self._httpd = _HTTPServer(("127.0.0.1", port), _Handler)
        self._httpd.sidecar = self
        self.port: int = self._httpd.server_address[1]
        self.allowed_hosts = frozenset({f"127.0.0.1:{self.port}", f"localhost:{self.port}"})
        self._activity_lock = threading.Lock()
        self._active = 0
        self._last_activity = time.monotonic()
        self._threads: list[threading.Thread] = []
        self._closed = False
        self._serving = False

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}{RPC_PATH}"

    def _begin(self) -> None:
        with self._activity_lock:
            self._active += 1
            self._last_activity = time.monotonic()

    def _end(self) -> None:
        with self._activity_lock:
            self._active -= 1
            self._last_activity = time.monotonic()

    @property
    def active(self) -> int:
        """Requests being answered now."""
        with self._activity_lock:
            return self._active

    def idle_for(self) -> float:
        with self._activity_lock:
            if self._active:
                return 0.0
            return time.monotonic() - self._last_activity

    def start(self) -> SidecarServer:
        serve = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.05},
            name="tik-sidecar-http",
            daemon=True,
        )
        serve.start()
        self._threads.append(serve)
        self._serving = True
        if self.idle_timeout is not None:
            watchdog = threading.Thread(
                target=self._watch_idle, name="tik-sidecar-idle", daemon=True
            )
            watchdog.start()
            self._threads.append(watchdog)
        return self

    def _watch_idle(self) -> None:
        assert self.idle_timeout is not None
        interval = min(1.0, self.idle_timeout / 4)
        while not self.stop_event.wait(interval):
            if self.idle_for() >= self.idle_timeout:
                LOG.info("no requests for %.0f s; shutting down", self.idle_timeout)
                self.stop_event.set()

    def request_stop(self, delay: float = 0.0) -> None:
        """Ask the owner to shut down, after ``delay`` seconds (lets a reply go out first)."""
        if delay <= 0:
            self.stop_event.set()
        else:
            timer = threading.Timer(delay, self.stop_event.set)
            timer.daemon = True
            timer.start()

    def close(self) -> None:
        """Stop serving and release the port. Safe to call twice."""
        if self._closed:
            return
        self._closed = True
        self.stop_event.set()
        if self._serving:
            self._httpd.shutdown()
        self._httpd.server_close()
