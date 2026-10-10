"""The gateway's wire format, shared by the gateway and the seat's client (decision 0007).

JSON over HTTP(S), every path under ``/v1``. Requests other than ``GET /v1/health``,
``POST /v1/join`` and ``POST /v1/token`` carry ``Authorization: Bearer <access token>``.
Access tokens are short-lived and signed by the gateway (HMAC-SHA256); the client treats
them as opaque. ``join`` trades a one-time invitation for an access token and a refresh
token; ``token`` trades the refresh token for a new access token. A revoked seat's refresh
and access tokens stop working at once.

Errors answer ``{"error": <code>, "message": <sentence>}`` with the HTTP status: 400
``bad_request``, 401 ``unauthorized`` / ``expired`` / ``revoked``, 403 ``forbidden``, 404
``not_found``, 409 ``conflict``, 413 ``too_large``, 500 ``internal``. A record the seat may
not see answers 403 whether or not it exists, so ids cannot be probed.

Files: ``GET /v1/files/<record id>?role=<role>`` streams one publish version element (or a
work version's scene with ``role=scene``) with its SHA-256 in ``X-Tik-Sha256``.
``POST /v1/uploads?target=<id>&purpose=scene|element&name=<file name>`` takes raw bytes
(``X-Tik-Sha256`` checked when sent) and answers ``{upload_id, sha256, size}``; the upload
is then named by a work version or submission call.
"""

from __future__ import annotations

import base64
import binascii
import json
from urllib.parse import urlsplit

__all__ = [
    "API_VERSION",
    "SERVICE",
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "MAX_JSON",
    "SHA_HEADER",
    "INVITATION_PREFIX",
    "encode_invitation",
    "decode_invitation",
    "check_url",
]

API_VERSION = 1
SERVICE = "tik-gateway"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8770
#: JSON request bodies are small; file bytes go through uploads.
MAX_JSON = 1024 * 1024
SHA_HEADER = "X-Tik-Sha256"
INVITATION_PREFIX = "tik-invite:"


def check_url(url: str) -> str:
    """``url`` without a trailing slash, or ``ValueError`` when it is not http(s)://host[:port]."""
    if not isinstance(url, str):
        raise ValueError("a gateway address must be a string")
    url = url.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"{url!r} is not a gateway address; expected https://host[:port]")
    if parts.query or parts.fragment or parts.username or parts.password:
        raise ValueError(f"{url!r}: a gateway address has no query, fragment or user")
    return url


def encode_invitation(url: str, token: str) -> str:
    """One string a studio sends a freelancer: the gateway's address and the one-time token."""
    doc = json.dumps({"url": check_url(url), "token": token}, separators=(",", ":"))
    return INVITATION_PREFIX + base64.urlsafe_b64encode(doc.encode("utf-8")).decode("ascii")


def decode_invitation(text: str) -> tuple[str, str]:
    """``(url, token)`` from an invitation string. Raises ``ValueError``."""
    text = (text or "").strip()
    if not text.startswith(INVITATION_PREFIX):
        raise ValueError("that is not a Tik invitation (it starts with 'tik-invite:')")
    raw = text[len(INVITATION_PREFIX) :]
    try:
        doc = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, binascii.Error):
        raise ValueError("the invitation is damaged; copy it again in full") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("token"), str):
        raise ValueError("the invitation is damaged; copy it again in full")
    return check_url(str(doc.get("url", ""))), doc["token"]
