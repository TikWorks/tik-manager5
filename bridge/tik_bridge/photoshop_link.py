"""The link between Tik Manager and its Photoshop panel: no Python inside Photoshop.

Photoshop's UXP plugins can open a WebSocket but cannot listen for one, so the Python
side is the server. ``tik_bridge.photoshop_setup.host`` runs it in Tik Manager's own
Python, outside Photoshop: it listens on 127.0.0.1 on a free port and writes the port and
a fresh token to a link file in the runtime folder (owner-only, like the sidecar's
discovery file). The panel reads that file, connects with the token, and from then on
answers the scene calls the handler sends (``{"id", "method", "params"}`` ->
``{"id", "result"}`` or ``{"id", "error"}``) and sends the artist's clicks and
Photoshop's document events (``{"type": "action" | "event", ...}``).

Better than TM4 (a CEP panel running frozen executables that drove Photoshop through
COM): it works on macOS too, nothing in the registry changes (no PlayerDebugMode), and
nothing but the panel holding this session's token can drive Photoshop.

A small WebSocket server (RFC 6455) in the standard library: text frames, fragments,
ping and close; one panel at a time (a new one replaces the old).

Python 3.9 syntax, standard library only.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import socket
import struct
import threading
from typing import Any, Callable, Dict, Optional
from urllib.parse import parse_qs, urlsplit

LOG = logging.getLogger(__name__)

__all__ = [
    "LINK_NAME",
    "PhotoshopError",
    "PhotoshopLink",
    "PhotoshopUnavailable",
    "current",
    "link_path",
    "read_link",
    "set_current",
]

#: The link file's name, in ``<runtime folder>/photoshop``.
LINK_NAME = "link.json"
#: The path the panel connects to: ``ws://127.0.0.1:<port>/tik?token=<token>``.
WS_PATH = "/tik"
_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
#: Longest a scene call waits for Photoshop (a big PSB can take a while to save).
CALL_TIMEOUT_S = 600.0
#: Largest message the panel may send (a document's XMP, a layer list).
MAX_MESSAGE = 64 * 1024 * 1024

NOT_CONNECTED = (
    "Photoshop is not connected. Open the Tik Manager panel in Photoshop (Plugins > Tik Manager 5)."
)


class PhotoshopUnavailable(RuntimeError):
    """No panel is connected."""


class PhotoshopError(RuntimeError):
    """Photoshop could not do what was asked; the message is Photoshop's."""


def link_path(runtime_dir: Optional[str] = None) -> str:
    """``<runtime folder>/photoshop/link.json`` (the sidecar's runtime folder)."""
    if runtime_dir is None:
        from tik_manager5.sidecar.discovery import default_runtime_dir

        runtime_dir = str(default_runtime_dir())
    return os.path.join(runtime_dir, "photoshop", LINK_NAME)


def read_link(path: str) -> Optional[Dict[str, Any]]:
    """The link file's ``{port, token, pid}``, or None when it is missing or unreadable."""
    try:
        with open(path, encoding="utf-8") as handle:
            info = json.load(handle)
    except (OSError, ValueError):
        return None
    return info if isinstance(info, dict) and "port" in info and "token" in info else None


def _write_private(path: str, info: Dict[str, Any]) -> None:
    folder = os.path.dirname(path)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    tmp = "%s.%s.tmp" % (path, secrets.token_hex(4))
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(tmp, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(info, handle, indent=2, sort_keys=True)
    os.replace(tmp, path)


# -- frames ------------------------------------------------------------------------------


def accept_key(key: str) -> str:
    """``Sec-WebSocket-Accept`` for a client's ``Sec-WebSocket-Key``."""
    digest = hashlib.sha1((key.strip() + _GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def _unmask(payload: bytes, mask: bytes) -> bytes:
    """``payload`` XORed with the repeating 4-byte ``mask`` (RFC 6455 5.3; masking and
    unmasking are the same), the whole buffer at once rather than byte by byte."""
    size = len(payload)
    if not size:
        return b""
    key = (mask * (size // 4 + 1))[:size]
    return (int.from_bytes(payload, "big") ^ int.from_bytes(key, "big")).to_bytes(size, "big")


def encode_frame(opcode: int, payload: bytes, mask: Optional[bytes] = None) -> bytes:
    """One final frame. Servers send unmasked frames; a client passes ``mask``."""
    head = bytearray([0x80 | opcode])
    mask_bit = 0x80 if mask else 0
    size = len(payload)
    if size < 126:
        head.append(mask_bit | size)
    elif size < 65536:
        head.append(mask_bit | 126)
        head += struct.pack("!H", size)
    else:
        head.append(mask_bit | 127)
        head += struct.pack("!Q", size)
    if mask:
        head += mask
        payload = _unmask(payload, mask)
    return bytes(head) + payload


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    chunks = []
    while size:
        chunk = sock.recv(min(size, 1 << 16))
        if not chunk:
            raise ConnectionError("the panel closed the connection")
        chunks.append(chunk)
        size -= len(chunk)
    return b"".join(chunks)


def read_frame(sock: socket.socket, require_mask: bool = True):
    """``(fin, opcode, payload)`` of the next frame. Client frames must be masked."""
    first, second = _recv_exact(sock, 2)
    fin, opcode = bool(first & 0x80), first & 0x0F
    masked, size = bool(second & 0x80), second & 0x7F
    if size == 126:
        size = struct.unpack("!H", _recv_exact(sock, 2))[0]
    elif size == 127:
        size = struct.unpack("!Q", _recv_exact(sock, 8))[0]
    if size > MAX_MESSAGE:
        raise ConnectionError("message too large (%d bytes)" % size)
    if require_mask and not masked:
        raise ConnectionError("unmasked frame from the panel")
    mask = _recv_exact(sock, 4) if masked else b""
    payload = _recv_exact(sock, size)
    if masked:
        payload = _unmask(payload, mask)
    return fin, opcode, payload


def _read_request(sock: socket.socket) -> bytes:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError("closed during the handshake")
        data += chunk
        if len(data) > 16384:
            raise ConnectionError("handshake too long")
    return data.split(b"\r\n\r\n", 1)[0]


# -- the link ----------------------------------------------------------------------------


class PhotoshopLink:
    """The server end of the panel's WebSocket.

    ``on_message(message)`` gets what the panel sends on its own (``{"type": "action" |
    "event" | "hello", ...}``), on a worker thread, so it may call :meth:`call`.
    ``on_connect(connected)`` hears when a panel connects or goes.
    """

    def __init__(
        self,
        on_message: Optional[Callable[[Dict[str, Any]], None]] = None,
        token: Optional[str] = None,
        on_connect: Optional[Callable[[bool], None]] = None,
    ):
        self.on_message = on_message
        self.on_connect = on_connect
        self.token = token or secrets.token_urlsafe(24)
        self.port = 0
        self.path: Optional[str] = None
        self._server: Optional[socket.socket] = None
        self._client: Optional[socket.socket] = None
        self._send_lock = threading.Lock()
        self._state = threading.Condition()
        self._pending: Dict[int, Dict[str, Any]] = {}
        self._seq = 0
        self._closed = False
        #: What the panel said in its ``hello``: Photoshop's version, the plugin's.
        self.hello: Dict[str, Any] = {}

    # -- life ------------------------------------------------------------------------

    def start(self, path: Optional[str] = None) -> "PhotoshopLink":
        """Listen on 127.0.0.1 and write the link file (``path``; None writes none)."""
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(4)
        self._server = server
        self.port = server.getsockname()[1]
        if path:
            _write_private(path, {"port": self.port, "token": self.token, "pid": os.getpid()})
            self.path = path
        thread = threading.Thread(target=self._accept_loop, name="tik-photoshop-link")
        thread.daemon = True
        thread.start()
        return self

    def close(self) -> None:
        """Stop listening, drop the panel and remove the link file (if still ours)."""
        self._closed = True
        for sock in (self._server, self._client):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
        self._fail_pending("Tik Manager stopped talking to Photoshop.")
        if self.path and (read_link(self.path) or {}).get("token") == self.token:
            try:
                os.remove(self.path)
            except OSError:
                pass

    @property
    def connected(self) -> bool:
        return self._client is not None

    def wait_connected(self, timeout: float) -> bool:
        with self._state:
            return self._state.wait_for(lambda: self._client is not None, timeout)

    # -- calls -----------------------------------------------------------------------

    def call(self, method: str, timeout: float = CALL_TIMEOUT_S, **params: Any) -> Any:
        """Ask the panel to run ``method`` in Photoshop; its result, or
        :class:`PhotoshopError` with Photoshop's message."""
        with self._state:
            if self._client is None:
                raise PhotoshopUnavailable(NOT_CONNECTED)
            self._seq += 1
            call_id = self._seq
            self._pending[call_id] = {}
        try:
            self.send({"id": call_id, "method": method, "params": params})
            with self._state:
                if not self._state.wait_for(lambda: self._pending[call_id], timeout):
                    raise PhotoshopError("Photoshop did not answer %s in time." % method)
                reply = self._pending[call_id]
        finally:
            with self._state:
                self._pending.pop(call_id, None)
        if "error" in reply:
            error = reply["error"]
            message = error.get("message") if isinstance(error, dict) else str(error)
            if reply.get("_gone"):
                raise PhotoshopUnavailable(message or NOT_CONNECTED)
            raise PhotoshopError(message or "Photoshop could not %s." % method)
        return reply.get("result")

    def send(self, message: Dict[str, Any]) -> None:
        """Send one JSON message to the panel (dropped when none is connected)."""
        client = self._client
        if client is None:
            return
        frame = encode_frame(0x1, json.dumps(message).encode("utf-8"))
        with self._send_lock:
            try:
                client.sendall(frame)
            except OSError as exc:
                LOG.warning("Could not send to the Photoshop panel: %s", exc)

    def _fail_pending(self, message: str) -> None:
        with self._state:
            for call_id, reply in self._pending.items():
                if not reply:
                    self._pending[call_id] = {"error": {"message": message}, "_gone": True}
            self._state.notify_all()

    # -- the server ------------------------------------------------------------------

    def _accept_loop(self) -> None:
        while not self._closed:
            try:
                sock, _addr = self._server.accept()
            except OSError:
                return
            thread = threading.Thread(target=self._serve, args=(sock,), name="tik-photoshop-panel")
            thread.daemon = True
            thread.start()

    def _handshake(self, sock: socket.socket) -> bool:
        lines = _read_request(sock).decode("latin-1").split("\r\n")
        parts = lines[0].split(" ")
        headers = {}
        for line in lines[1:]:
            name, _, value = line.partition(":")
            headers[name.strip().lower()] = value.strip()
        target = urlsplit(parts[1] if len(parts) > 1 else "")
        token = (parse_qs(target.query).get("token") or [""])[0]
        key = headers.get("sec-websocket-key")
        if (
            parts[0] != "GET"
            or target.path != WS_PATH
            or "websocket" not in headers.get("upgrade", "").lower()
            or not key
        ):
            sock.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
            return False
        if not secrets.compare_digest(token, self.token):
            sock.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            return False
        sock.sendall(
            (
                "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                "Connection: Upgrade\r\nSec-WebSocket-Accept: %s\r\n\r\n" % accept_key(key)
            ).encode("ascii")
        )
        return True

    def _serve(self, sock: socket.socket) -> None:
        try:
            sock.settimeout(10)
            if not self._handshake(sock):
                sock.close()
                return
            sock.settimeout(None)
        except (OSError, ConnectionError, IndexError):
            sock.close()
            return
        with self._state:
            old, self._client = self._client, sock
            if old is not None:  # calls sent to the old panel will never be answered
                self._fail_pending(NOT_CONNECTED)
            self._state.notify_all()
        if old is not None:  # a reloaded panel replaces the old one
            try:
                old.close()
            except OSError:
                pass
        self._notify_connect(True)
        try:
            self._read_loop(sock)
        except (OSError, ConnectionError, ValueError) as exc:
            LOG.info("The Photoshop panel went away: %s", exc)
        finally:
            gone = False  # a replaced panel's calls were failed when it was replaced
            with self._state:
                if self._client is sock:
                    self._client = None
                    gone = True
            try:
                sock.close()
            except OSError:
                pass
            if gone:
                self._fail_pending(NOT_CONNECTED)
                self._notify_connect(False)

    def _read_loop(self, sock: socket.socket) -> None:
        parts = []
        while True:
            fin, opcode, payload = read_frame(sock)
            if opcode == 0x8:  # close: answer it and stop
                with self._send_lock:
                    try:
                        sock.sendall(encode_frame(0x8, payload[:2]))
                    except OSError:
                        pass
                return
            if opcode == 0x9:
                with self._send_lock:
                    sock.sendall(encode_frame(0xA, payload))
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x1, 0x2):
                parts = [payload]
            elif opcode == 0x0:
                parts.append(payload)
            if fin and parts:
                text = b"".join(parts).decode("utf-8")
                parts = []
                self._dispatch(json.loads(text))

    def _dispatch(self, message: Any) -> None:
        if not isinstance(message, dict):
            return
        if "id" in message and "method" not in message:
            with self._state:
                if message["id"] in self._pending:
                    self._pending[message["id"]] = message
                    self._state.notify_all()
            return
        if message.get("type") == "hello":
            self.hello = dict(message)
        if self.on_message is None:
            return
        thread = threading.Thread(target=self._handle, args=(message,), name="tik-photoshop-do")
        thread.daemon = True
        thread.start()

    def _handle(self, message: Dict[str, Any]) -> None:
        try:
            self.on_message(message)
        except Exception:  # never take the link down with one bad message
            LOG.exception("Tik Manager: the Photoshop panel's %r failed", message.get("type"))

    def _notify_connect(self, connected: bool) -> None:
        if self.on_connect is not None:
            try:
                self.on_connect(connected)
            except Exception:
                LOG.exception("Tik Manager: on_connect failed")


_CURRENT: Dict[str, Optional[PhotoshopLink]] = {"link": None}


def current() -> Optional[PhotoshopLink]:
    """The link this process serves (``photoshop_setup.host`` sets it), or None."""
    return _CURRENT["link"]


def set_current(link: Optional[PhotoshopLink]) -> None:
    _CURRENT["link"] = link
