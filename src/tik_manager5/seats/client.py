"""Talking to a studio's gateway as an external seat. Standard library only (``urllib``).

``GatewayClient`` holds the seat's access token (short-lived) and refresh token. It
refreshes the access token before it expires and once more when the gateway says it has
(``expired``) or refuses its signature (``unauthorized``: the project's token key was
rotated); a revoked seat raises ``SeatUnauthorized`` with code ``revoked``.
"""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import os
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from tik_manager5.seats import protocol
from tik_manager5.seats.errors import (
    SeatError,
    SeatForbidden,
    SeatRefused,
    SeatUnauthorized,
    SeatUnreachable,
)

__all__ = ["GatewayClient"]

DEFAULT_TIMEOUT = 30.0
#: Refresh this many seconds before the access token runs out.
REFRESH_MARGIN = 30.0
_CHUNK = 1024 * 1024
#: A checked download is dated this far back, past the sandbox's racy window (2 s), so
#: its stamp can be trusted at once: any later edit gets a newer mtime.
_SETTLED_NS = 3_000_000_000


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class GatewayClient:
    """One seat's connection to one gateway.

    ``on_tokens(refresh_token)`` is called when the gateway hands out a new refresh token
    (on ``join``), so the caller can save it.
    """

    def __init__(
        self,
        url: str,
        *,
        refresh_token: str | None = None,
        access_token: str | None = None,
        cafile: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        on_tokens: Callable[[str], None] | None = None,
    ):
        self.url = protocol.check_url(url)
        self.refresh_token = refresh_token
        self.access_token = access_token
        self._access_until = 0.0 if access_token is None else float("inf")
        self.timeout = timeout
        self.on_tokens = on_tokens
        handlers: list[Any] = []
        host = urlsplit(self.url).hostname or ""
        if _is_loopback(host):
            handlers.append(urllib.request.ProxyHandler({}))
        if cafile:
            context = ssl.create_default_context(cafile=cafile)
            handlers.append(urllib.request.HTTPSHandler(context=context))
        self._opener = urllib.request.build_opener(*handlers)

    # Session -------------------------------------------------------------------------
    def health(self) -> dict[str, Any]:
        doc = self._request("GET", "/v1/health", auth=False)
        if doc.get("service") != protocol.SERVICE:
            raise SeatUnreachable(f"{self.url} answered, but it is not a Tik gateway")
        return doc

    def join(self, invitation_token: str) -> dict[str, Any]:
        """Trade an invitation for this seat's tokens. Returns the gateway's answer:
        ``{seat, project, access_token, expires_in, refresh_token, refresh_expires_in}``."""
        doc = self._request("POST", "/v1/join", {"invitation": invitation_token}, auth=False)
        self._take(doc)
        return doc

    def refresh(self) -> None:
        if not self.refresh_token:
            raise SeatUnauthorized("this machine has no session for the seat; join again")
        doc = self._request("POST", "/v1/token", {"refresh_token": self.refresh_token}, auth=False)
        self._take(doc)

    def _take(self, doc: dict[str, Any]) -> None:
        self.access_token = str(doc["access_token"])
        lifetime = float(doc.get("expires_in", 0) or 0)
        # Compared only with this machine's own clock.
        self._access_until = time.monotonic() + max(0.0, lifetime - REFRESH_MARGIN)
        if doc.get("refresh_token"):
            self.refresh_token = str(doc["refresh_token"])
            if self.on_tokens is not None:
                self.on_tokens(self.refresh_token)

    # Reading -------------------------------------------------------------------------
    def seat(self) -> dict[str, Any]:
        """The seat, its project, its assignments (tasks and their paths) and submissions."""
        return self._call("GET", "/v1/seat")

    def view(self) -> dict[str, Any]:
        """Every record the seat may see, and the files it may pull:
        ``{project, records: Record[], files: [{record_id, role, path, sha256, size}]}``."""
        return self._call("GET", "/v1/view")

    def record(self, record_id: str) -> dict[str, Any]:
        return self._call("GET", f"/v1/records/{quote(record_id)}")

    def submissions(self) -> list[dict[str, Any]]:
        return list(self._call("GET", "/v1/submissions").get("submissions", []))

    def download(self, record_id: str, role: str, target: str | os.PathLike[str]) -> Path:
        """Stream one file to ``target`` (through a temporary file beside it), checking its
        SHA-256 against what the gateway says. Checked bytes are dated a few seconds back,
        so the sandbox may remember their hash straight away."""
        target = Path(target)
        path = f"/v1/files/{quote(record_id)}?{urlencode({'role': role})}"
        try:
            response = self._open("GET", path)
        except SeatUnauthorized as exc:
            if not self._refreshable(exc):
                raise
            self.refresh()
            response = self._open("GET", path)
        tmp = target.with_name(f".{target.name}.part")
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        try:
            with response, open(tmp, "wb") as handle:
                expected = response.headers.get(protocol.SHA_HEADER, "")
                while chunk := self._read(response, _CHUNK):
                    digest.update(chunk)
                    handle.write(chunk)
            if expected and digest.hexdigest() != expected:
                raise SeatError(f"{target.name} arrived damaged; pull again", "damaged")
            if expected:
                # Done on the private .part, before the rename: nothing can edit the
                # bytes in between, so no edit can share the back-dated mtime.
                now = time.time_ns()
                os.utime(tmp, ns=(now, now - _SETTLED_NS))
            os.replace(tmp, target)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return target

    # Writing -------------------------------------------------------------------------
    def upload(self, path: str | os.PathLike[str], target: str, purpose: str) -> dict[str, Any]:
        """Send one file's bytes; ``{upload_id, sha256, size}``. ``purpose`` is ``scene``
        (for a work version of the work ``target``) or ``element`` (for a submission of the
        work version ``target``)."""
        path = Path(path)
        sha = _sha256(path)
        query = urlencode({"target": target, "purpose": purpose, "name": path.name})
        size = path.stat().st_size
        with open(path, "rb") as handle:
            return self._call(
                "POST",
                f"/v1/uploads?{query}",
                raw=handle,
                headers={
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(size),
                    protocol.SHA_HEADER: sha,
                },
            )

    def create_work(self, category_id: str, name: str, dcc: str) -> dict[str, Any]:
        return self._call(
            "POST", "/v1/works", {"category_id": category_id, "name": name, "dcc": dcc}
        )

    def save_work_version(
        self,
        work_id: str,
        scene: str | os.PathLike[str],
        *,
        notes: str = "",
        inputs: Iterable[str] = (),
        derived_from: str | None = None,
        dcc_version: str = "",
    ) -> dict[str, Any]:
        """Upload a scene file and save it as the next work version of ``work_id``."""
        upload = self.upload(scene, work_id, "scene")
        return self._call(
            "POST",
            "/v1/work_versions",
            {
                "work_id": work_id,
                "upload_id": upload["upload_id"],
                "notes": notes,
                "inputs": list(inputs),
                "derived_from": derived_from,
                "dcc_version": dcc_version,
            },
        )

    def submit(
        self,
        work_version_id: str,
        elements: Sequence[tuple[str, str | os.PathLike[str]]],
        entry: str,
        *,
        notes: str = "",
        inputs: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Send a publish to the studio's inbox: every ``(role, file)`` is uploaded, then the
        submission is made. Returns ``{submission: Record, state, ...}``."""
        uploaded = []
        for role, path in elements:
            upload = self.upload(path, work_version_id, "element")
            uploaded.append({"role": role, "upload_id": upload["upload_id"]})
        body: dict[str, Any] = {
            "work_version_id": work_version_id,
            "elements": uploaded,
            "entry": entry,
            "notes": notes,
        }
        if inputs is not None:
            body["inputs"] = list(inputs)
        return self._call("POST", "/v1/submissions", body)

    # Transport -----------------------------------------------------------------------
    def _call(self, method: str, path: str, body: Any = None, **kwargs: Any) -> dict[str, Any]:
        """An authenticated call; refreshes the access token when it ran out."""
        if self.access_token is None or time.monotonic() >= self._access_until:
            self.refresh()
        try:
            return self._request(method, path, body, **kwargs)
        except SeatUnauthorized as exc:
            if not self._refreshable(exc):
                raise
            raw = kwargs.get("raw")
            if raw is not None:
                raw.seek(0)
            self.refresh()
            return self._request(method, path, body, **kwargs)

    def _refreshable(self, exc: SeatUnauthorized) -> bool:
        """Whether a refused access token is worth one refresh: it ran out, or its signature
        is refused because the key was rotated. A revoked seat fails at the refresh."""
        return exc.code in ("expired", "unauthorized") and bool(self.refresh_token)

    def _request(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        auth: bool = True,
        raw: Any = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        with self._open(method, path, body, auth=auth, raw=raw, headers=headers) as response:
            data = self._read(response)
        try:
            doc = json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            doc = None
        if not isinstance(doc, dict):
            raise SeatUnreachable(f"{self.url} answered, but not like a Tik gateway")
        return doc

    def _open(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        auth: bool = True,
        raw: Any = None,
        headers: dict[str, str] | None = None,
    ):
        all_headers = dict(headers or {})
        data = raw
        if body is not None:
            data = json.dumps(body, sort_keys=True).encode("utf-8")
            all_headers["Content-Type"] = "application/json"
        if auth:
            if self.access_token is None or time.monotonic() >= self._access_until:
                self.refresh()
            all_headers["Authorization"] = f"Bearer {self.access_token}"
        request = urllib.request.Request(
            self.url + path, data=data, method=method, headers=all_headers
        )
        try:
            return self._opener.open(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            self._raise(exc)
        except (OSError, http.client.HTTPException) as exc:
            # URLError, timeouts and resets are OSErrors; a reply that is not HTTP at all
            # (a TLS gateway asked over http://, the wrong port) is an HTTPException
            reason = getattr(exc, "reason", exc)
            raise SeatUnreachable(
                f"the gateway at {self.url} is not answering ({reason})"
            ) from None
        raise AssertionError("unreachable")  # pragma: no cover

    def _read(self, response: Any, size: int | None = None) -> bytes:
        """``response.read(size)``, a connection dropped mid-answer raising ``SeatUnreachable``.

        Only the network read is converted: a local disk error while saving stays an OSError.
        """
        try:
            return response.read(size)
        except (OSError, http.client.HTTPException) as exc:
            raise SeatUnreachable(
                f"the gateway at {self.url} broke off mid-answer ({str(exc) or type(exc).__name__})"
            ) from None

    def _raise(self, exc: urllib.error.HTTPError) -> None:
        try:
            doc = json.loads(exc.read().decode("utf-8"))
        except (ValueError, UnicodeDecodeError, OSError, http.client.HTTPException):
            doc = {}
        if not isinstance(doc, dict):
            doc = {}
        code = str(doc.get("error", ""))
        message = str(doc.get("message", "")) or f"HTTP {exc.code}"
        if exc.code == 401:
            raise SeatUnauthorized(message, code or "unauthorized") from None
        if exc.code == 403:
            raise SeatForbidden(message, code or "forbidden") from None
        if exc.code >= 500:
            raise SeatUnreachable(f"the gateway failed: {message}", code) from None
        if exc.code == 404 and not code:
            raise SeatUnreachable(f"{self.url} answered, but it is not a Tik gateway") from None
        raise SeatRefused(message, code) from None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()
