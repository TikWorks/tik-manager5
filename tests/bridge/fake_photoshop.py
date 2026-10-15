"""A stand-in for Photoshop and its Tik Manager panel: a WebSocket client that connects to
``tik_bridge.photoshop_link`` and answers the scene calls the way ``index.js`` does, on a
pretend document."""

from __future__ import annotations

import base64
import json
import os
import socket
import threading
from pathlib import Path

from tik_bridge.photoshop_link import WS_PATH, accept_key, encode_frame, read_frame


def handshake(port: int, token: str, path: str = WS_PATH):
    """Open a socket and send the upgrade; return ``(socket, status line, headers)``."""
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    sock.sendall(
        (
            f"GET {path}?token={token} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
            f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
    )
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data += chunk
    head = data.split(b"\r\n\r\n", 1)[0].decode("latin-1").split("\r\n")
    headers = dict(line.split(": ", 1) for line in head[1:] if ": " in line)
    if head[0].startswith("HTTP/1.1 101"):
        assert headers["Sec-WebSocket-Accept"] == accept_key(key)
    return sock, head[0], headers


def send_text(sock, text: str, fragments: int = 1) -> None:
    data = text.encode("utf-8")
    if fragments == 1:
        sock.sendall(encode_frame(0x1, data, mask=os.urandom(4)))
        return
    size = -(-len(data) // fragments)
    pieces = [data[i : i + size] for i in range(0, len(data), size)]
    for index, piece in enumerate(pieces):
        opcode = 0x1 if index == 0 else 0x0
        frame = bytearray(encode_frame(opcode, piece, mask=os.urandom(4)))
        if index != len(pieces) - 1:
            frame[0] &= 0x7F  # not the final fragment
        sock.sendall(bytes(frame))


class FakePhotoshop:
    """One Photoshop with the panel open. ``documents`` are dicts like ``info`` returns,
    plus ``layers`` and ``xmp``."""

    def __init__(self, link, version: str = "26.1.0"):
        self.version = version
        self.documents = []
        self.active = None
        self.calls = []
        self.alerts = []
        self.selected = []
        self.received = []
        self.fail = {}
        self._next = 100
        self.sock, self.status, _headers = handshake(link.port, link.token)
        assert self.status.startswith("HTTP/1.1 101"), self.status
        self.sock.settimeout(None)
        self._lock = threading.Lock()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
        self.send({"type": "hello", "photoshop": version, "plugin": "5.0.0"})

    # -- the pretend document -----------------------------------------------------------

    def new_document(self, name="Untitled-1", width=2048, height=1024):
        self._next += 1
        doc = {
            "id": self._next,
            "name": name,
            "path": "",
            "saved": False,
            "width": width,
            "height": height,
            "bits": 8,
            "layers": [
                {"id": 1, "name": "Background", "kind": "pixel", "link": "", "missing": False}
            ],
            "xmp": "",
        }
        self.documents.append(doc)
        self.active = doc
        return doc

    def _doc(self):
        if self.active is None:
            raise RuntimeError("No document is open in Photoshop.")
        return self.active

    # -- the calls index.js answers ------------------------------------------------------

    def info(self):
        doc = self.active
        public = None
        if doc is not None:
            public = {k: doc[k] for k in ("id", "name", "path", "saved", "width", "height", "bits")}
        return {"version": self.version, "plugin": "5.0.0", "document": public}

    def save(self, path, format, extra, copy):
        doc = self._doc()
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps({"as": format, "extra": extra, "xmp": doc["xmp"]}))
        if not copy:
            doc["path"], doc["name"], doc["saved"] = path, Path(path).name, True
        return path

    def open(self, path):
        doc = self.new_document(Path(path).name)
        doc["path"], doc["saved"] = path, True
        return True

    def thumbnail(self, path, width, height):
        self._doc()
        Path(path).write_bytes(b"\xff\xd8 jpeg %dx%d" % (width, height))
        return path

    def place(self, path, linked, name):
        doc = self._doc()
        self._next += 1
        layer = {
            "id": self._next,
            "name": name,
            "kind": "smartObject",
            "link": path if linked else "",
            "missing": False,
        }
        doc["layers"].append(layer)
        doc["saved"] = False
        return dict(layer)

    def layers(self):
        return [dict(layer) for layer in (self.active or {}).get("layers", [])]

    def select(self, ids):
        self.selected = list(ids)
        return True

    def delete(self, ids):
        doc = self._doc()
        doc["layers"] = [layer for layer in doc["layers"] if layer["id"] not in ids]
        return True

    def relink(self, id, path):
        for layer in self._doc()["layers"]:
            if layer["id"] == id:
                layer["link"] = path
        return True

    def xmp_get(self):
        return self._doc()["xmp"]

    def xmp_set(self, xmp):
        self._doc()["xmp"] = xmp
        return True

    def alert(self, text):
        self.alerts.append(text)
        return True

    # -- the wire ----------------------------------------------------------------------

    def send(self, message) -> None:
        with self._lock:
            send_text(self.sock, json.dumps(message))

    def _loop(self) -> None:
        try:
            while True:
                fin, opcode, payload = read_frame(self.sock, require_mask=False)
                if opcode == 0x8:
                    return
                if opcode != 0x1:
                    continue
                message = json.loads(payload.decode("utf-8"))
                if "method" not in message:
                    self.received.append(message)
                    continue
                self.calls.append(message["method"])
                try:
                    if message["method"] in self.fail:
                        raise RuntimeError(self.fail[message["method"]])
                    result = getattr(self, message["method"])(**message["params"])
                    self.send({"id": message["id"], "result": result})
                except Exception as exc:
                    self.send({"id": message["id"], "error": {"message": str(exc)}})
        except (OSError, ConnectionError):
            return

    def close(self) -> None:
        try:
            self.sock.sendall(encode_frame(0x8, b"\x03\xe8", mask=os.urandom(4)))
        except OSError:
            pass
        self.sock.close()
