"""Talking to a relay: claim, abandon, status. Standard library only (``urllib``).

Every request is signed with the project's shared secret (``tik_manager5.relay.protocol``).
Connection failures are retried with the same body, which is safe because
``claim`` is idempotent by ``request_id`` and ``abandon`` is idempotent anyway.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import time
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

from tik_manager5.core.ids import new_id
from tik_manager5.relay import protocol
from tik_manager5.relay.errors import RelayRefused, RelayRejected, RelayUnreachable

__all__ = ["RelayClient", "check_url"]

DEFAULT_TIMEOUT = 5.0
DEFAULT_RETRIES = 2


def check_url(url: str) -> str:
    """``url`` without a trailing slash, or ``ValueError`` when it is not http(s)://host[:port]."""
    if not isinstance(url, str):
        raise ValueError("a relay address must be a string")
    url = url.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"{url!r} is not a relay address; expected http://host:port")
    if parts.query or parts.fragment or parts.username or parts.password:
        raise ValueError(f"{url!r}: a relay address has no query, fragment or user")
    return url


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class RelayClient:
    """One project's view of one relay."""

    def __init__(
        self,
        url: str,
        project_id: str,
        secret: str,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        retries: int = DEFAULT_RETRIES,
    ):
        self.url = check_url(url)
        self.project_id = project_id
        self._secret = secret
        self.timeout = timeout
        self.retries = max(0, retries)
        host = urlsplit(self.url).hostname or ""
        # A relay on this machine never goes through an HTTP proxy from the environment.
        handlers = [urllib.request.ProxyHandler({})] if _is_loopback(host) else []
        self._opener = urllib.request.build_opener(*handlers)

    # Calls ---------------------------------------------------------------------------
    def health(self) -> dict[str, Any]:
        """``{ok, service, api}`` from the unsigned health call. Raises ``RelayUnreachable``."""
        request = urllib.request.Request(self.url + "/v1/health", method="GET")
        doc = self._send(request, retries=0)
        if doc.get("service") != protocol.SERVICE:
            raise RelayUnreachable(f"{self.url} answered, but it is not a Tik relay")
        return doc

    def claim(
        self, stream_id: str, owner_token: str, hint: int = 0, request_id: str | None = None
    ) -> int:
        """The next number of ``stream_id``, above ``hint`` (the highest this machine sees)."""
        doc = self._call(
            "claim",
            stream=stream_id,
            owner_token=owner_token,
            hint=int(hint),
            request_id=request_id or new_id(),
        )
        return int(doc["number"])

    def abandon(self, stream_id: str, number: int, owner_token: str) -> dict[str, Any]:
        return self._call("abandon", stream=stream_id, number=int(number), owner_token=owner_token)

    def status(self, stream_id: str | None = None) -> dict[str, Any]:
        """``{project, streams}`` (and ``stream: {last, claimed, abandoned}`` when asked).

        A signed call: it proves the relay is up and accepts this project's secret.
        """
        params: dict[str, Any] = {}
        if stream_id is not None:
            params["stream"] = stream_id
        return self._call("status", **params)

    # Transport -----------------------------------------------------------------------
    def _call(self, op: str, **params: Any) -> dict[str, Any]:
        body = {"op": op, "project": self.project_id, **params}
        raw = protocol.encode(body)
        request = urllib.request.Request(
            f"{self.url}/v1/{op}",
            data=raw,
            method="POST",
            headers={
                "Content-Type": "application/json",
                protocol.PROJECT_HEADER: self.project_id,
                protocol.SIGNATURE_HEADER: protocol.sign(self._secret, raw),
            },
        )
        return self._send(request, retries=self.retries)

    def _send(self, request: urllib.request.Request, retries: int) -> dict[str, Any]:
        last: Exception | None = None
        for attempt in range(retries + 1):
            if attempt:
                time.sleep(min(0.25 * attempt, 1.0))
            try:
                with self._opener.open(request, timeout=self.timeout) as response:
                    return self._parse(response.read())
            except urllib.error.HTTPError as exc:
                if exc.code >= 500:
                    last = exc
                    continue
                self._raise_refusal(exc)
            except (OSError, http.client.HTTPException) as exc:
                # URLError, timeouts and resets are OSErrors; a reply that is not HTTP at all
                # (a TLS relay asked over http://, the wrong port) is an HTTPException
                last = exc
        reason = getattr(last, "reason", last)
        raise RelayUnreachable(f"the relay at {self.url} is not answering ({reason})")

    def _parse(self, raw: bytes) -> dict[str, Any]:
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            doc = None
        if not isinstance(doc, dict):
            raise RelayUnreachable(f"{self.url} answered, but not like a Tik relay")
        return doc

    def _raise_refusal(self, exc: urllib.error.HTTPError) -> None:
        try:
            doc = json.loads(exc.read().decode("utf-8"))
        except (ValueError, UnicodeDecodeError, OSError, http.client.HTTPException):
            doc = {}
        if not isinstance(doc, dict):
            doc = {}
        code = str(doc.get("error", ""))
        message = str(doc.get("message", "")) or f"HTTP {exc.code}"
        if exc.code == 401:
            raise RelayRejected(
                f"the relay at {self.url} does not accept this project's secret. Ask whoever "
                "runs the relay for the project's secret and run `tik relay use`."
            ) from None
        if exc.code == 404 and not code:
            raise RelayUnreachable(f"{self.url} answered, but it is not a Tik relay") from None
        raise RelayRefused(f"the relay refused: {message}", code) from None
