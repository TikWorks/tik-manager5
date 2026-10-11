"""Canonical JSON and content hashes.

A record's revision is the SHA-256 of its canonical JSON, never a file mtime:
NTFS mtimes advance in ~15 ms ticks, FAT in 2 s, and sync tools preserve the
origin machine's stamps.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

__all__ = ["dumps", "loads", "content_hash"]


def dumps(data: Any) -> bytes:
    """Serialize to canonical UTF-8 JSON: sorted keys, no spaces, trailing newline."""
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return (text + "\n").encode("utf-8")


def loads(raw: bytes | str) -> Any:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    return json.loads(raw)


def content_hash(data: Any) -> str:
    """``sha256:<hex>`` of the canonical JSON of ``data``."""
    return "sha256:" + hashlib.sha256(dumps(data)).hexdigest()
