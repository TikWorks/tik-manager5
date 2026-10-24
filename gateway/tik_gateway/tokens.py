"""Access tokens: short-lived, signed by the gateway, verified by the gateway alone.

``tik1.<payload>.<signature>``: the payload is compact JSON (base64url), the signature
HMAC-SHA256 of ``tik1.<payload>`` under the project's token key, which never leaves the
gateway's database. No call to anything else is needed to check one. The payload names
the seat (``sub``), the project (``prj``), the session it was refreshed from (``sid``),
the assignments it was issued for (``asg``) and when it runs out (``exp``, the gateway's
own clock: nothing compares it with another machine's).

Revocation is checked on every request against the database: a revoked seat or session
stops at once, whatever its tokens say.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from typing import Any

__all__ = ["PREFIX", "TokenError", "AccessClaims", "mint", "verify", "new_secret", "digest"]

PREFIX = "tik1"


class TokenError(Exception):
    """A token that does not verify. ``code`` is ``unauthorized`` or ``expired``."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class AccessClaims:
    seat_id: str
    project_id: str
    session_id: str
    assignments: tuple[str, ...]
    issued_at: float
    expires_at: float


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def new_secret() -> str:
    """A 256-bit random secret, hex (never starts with "-" on a command line)."""
    return secrets.token_hex(32)


def digest(secret: str) -> str:
    """What the database keeps of a refresh token or an invitation: its SHA-256."""
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _sign(key: str, message: bytes) -> str:
    return _b64(hmac.new(key.encode("utf-8"), message, hashlib.sha256).digest())


def mint(key: str, claims: AccessClaims) -> str:
    payload = {
        "v": 1,
        "sub": claims.seat_id,
        "prj": claims.project_id,
        "sid": claims.session_id,
        "asg": list(claims.assignments),
        "iat": int(claims.issued_at),
        "exp": int(claims.expires_at),
    }
    body = _b64(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    head = f"{PREFIX}.{body}"
    return f"{head}.{_sign(key, head.encode('ascii'))}"


def peek_project(token: str) -> str | None:
    """The project a token claims, to pick the key that verifies it. Not trusted."""
    try:
        prefix, body, _sig = token.split(".")
        if prefix != PREFIX:
            return None
        payload = json.loads(_unb64(body))
    except (ValueError, binascii.Error, UnicodeDecodeError):
        return None
    project = payload.get("prj") if isinstance(payload, dict) else None
    return project if isinstance(project, str) else None


def verify(key: str, token: str, now: float) -> AccessClaims:
    """The claims of a token signed with ``key`` that has not run out. Raises
    ``TokenError``."""
    try:
        prefix, body, signature = token.split(".")
    except ValueError:
        raise TokenError("unauthorized", "not a gateway token") from None
    if not token.isascii():  # compare_digest refuses non-ASCII str; such a token is just wrong
        raise TokenError("unauthorized", "not a gateway token")
    head = f"{prefix}.{body}"
    if prefix != PREFIX or not hmac.compare_digest(_sign(key, head.encode("ascii")), signature):
        raise TokenError("unauthorized", "the gateway does not accept this token")
    try:
        payload: Any = json.loads(_unb64(body))
        claims = AccessClaims(
            seat_id=str(payload["sub"]),
            project_id=str(payload["prj"]),
            session_id=str(payload["sid"]),
            assignments=tuple(str(a) for a in payload.get("asg") or ()),
            issued_at=float(payload["iat"]),
            expires_at=float(payload["exp"]),
        )
    except (ValueError, KeyError, TypeError, binascii.Error):
        raise TokenError("unauthorized", "the token is damaged") from None
    if now >= claims.expires_at:
        raise TokenError("expired", "the access token has run out; refresh it")
    return claims
