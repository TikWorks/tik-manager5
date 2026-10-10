"""The relay's wire format, shared by the server and the client.

Every call is ``POST /v1/<op>`` with a small JSON body. The body names the
project and the op, and the request is signed with the project's shared secret::

    X-Tik-Project:   <project id>
    X-Tik-Signature: sha256=<hex HMAC-SHA256(secret, raw body bytes)>

The signature covers the exact bytes sent, the op inside the body must match the
path, and the project inside the body must match the header, so a signed body
cannot be replayed against another op or project. Replaying the same body is
harmless: ``claim`` and ``abandon`` are idempotent by ``request_id``.

``GET /v1/health`` is the one unsigned call. It says "a relay answers here" and
nothing else, so a client can tell "unreachable" from "secret rejected".
"""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

__all__ = [
    "API_VERSION",
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "MAX_BODY",
    "MAX_NUMBER",
    "OPS",
    "PROJECT_HEADER",
    "SIGNATURE_HEADER",
    "SERVICE",
    "encode",
    "sign",
    "verify",
]

API_VERSION = 1
SERVICE = "tik-relay"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
#: Bodies are a few hundred bytes; anything bigger is refused before it is read.
MAX_BODY = 16 * 1024
#: Version numbers and hints above this are refused (a typo, or a hostile client).
MAX_NUMBER = 1_000_000_000
OPS = ("claim", "abandon", "status")
PROJECT_HEADER = "X-Tik-Project"
SIGNATURE_HEADER = "X-Tik-Signature"


def encode(body: dict[str, Any]) -> bytes:
    """The bytes a client sends (and signs): compact UTF-8 JSON."""
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign(secret: str, raw: bytes) -> str:
    """``sha256=<hex>``: HMAC-SHA256 of the raw body under the project's secret."""
    digest = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify(secret: str, raw: bytes, signature: str | None) -> bool:
    """Constant-time check of a request's signature."""
    if not signature:
        return False
    return hmac.compare_digest(sign(secret, raw).encode("ascii"), signature.encode("utf-8"))
