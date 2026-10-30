"""A small blocking client for the sidecar (tests, the DCC panel, scripts).

::

    client = SidecarClient.from_discovery()
    hello = client.call("engine.hello")
    project = client.call("project.open", project_root="/jobs/demo")

Proxies from the environment are ignored: the sidecar is always on 127.0.0.1.
"""

from __future__ import annotations

import http.client
import itertools
import json
import os
import threading
import urllib.error
import urllib.request
from typing import Any

from tik_manager5.sidecar.discovery import read_discovery

__all__ = ["SidecarClient", "SidecarError", "SidecarRpcError", "SidecarTransportError"]


class SidecarError(Exception):
    pass


class SidecarTransportError(SidecarError):
    """The HTTP layer refused the request (401, 403, 413...) or the sidecar is unreachable."""

    def __init__(self, status: int | None, message: str):
        super().__init__(f"{status}: {message}" if status else message)
        self.status = status
        self.message = message


class SidecarRpcError(SidecarError):
    """A JSON-RPC error object. ``type`` is the stable ``data.type`` (an exception name)."""

    def __init__(self, code: int, message: str, data: dict[str, Any] | None = None):
        self.code = code
        self.message = message
        self.data = dict(data or {})
        self.type = str(self.data.get("type", ""))
        super().__init__(f"{self.type or code}: {message}")


class SidecarClient:
    def __init__(self, port: int, token: str, *, timeout: float = 60.0, host: str = "127.0.0.1"):
        self.url = f"http://{host}:{int(port)}/rpc"
        self.token = token
        self.timeout = timeout
        self._ids = itertools.count(1)
        self._ids_lock = threading.Lock()
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    @classmethod
    def from_discovery(
        cls, path: str | os.PathLike[str] | None = None, *, timeout: float = 60.0
    ) -> SidecarClient:
        """Connect using a discovery file (default: the per-user one)."""
        info = read_discovery(path)
        return cls(int(info["port"]), str(info["token"]), timeout=timeout)

    def _next_id(self) -> int:
        with self._ids_lock:
            return next(self._ids)

    def post(self, payload: Any, headers: dict[str, str] | None = None) -> Any:
        """POST a raw JSON-RPC payload; returns the decoded response (None for 204)."""
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(self.url, data=body, method="POST")
        request.add_header("Content-Type", "application/json")
        request.add_header("Authorization", f"Bearer {self.token}")
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            try:
                detail = json.loads(detail).get("error", detail)
            except (ValueError, AttributeError):
                pass
            raise SidecarTransportError(exc.code, str(detail)) from None
        except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
            # HTTPException: a DCC that dies mid-reply (IncompleteRead) or a garbled one.
            raise SidecarTransportError(None, f"sidecar unreachable: {exc}") from None
        try:
            return json.loads(raw) if raw else None
        except ValueError as exc:  # UnicodeDecodeError is a ValueError too
            raise SidecarTransportError(
                None, f"sidecar sent a reply that is not JSON: {exc}"
            ) from None

    def call(self, method: str, params: dict[str, Any] | None = None, **kwargs: Any) -> Any:
        """Call one method; returns its result or raises ``SidecarRpcError``."""
        merged = {**(params or {}), **kwargs}
        request_id = self._next_id()
        payload = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": merged}
        response = self.post(payload)
        if not isinstance(response, dict):
            raise SidecarTransportError(None, f"unexpected response {response!r}")
        if "error" in response:
            err = response["error"]
            raise SidecarRpcError(int(err.get("code", 0)), str(err.get("message")), err.get("data"))
        return response.get("result")
