"""Permanent ids for every TM5 record.

Ids are UUIDv7 strings. They are unique across machines and sites, and they
cross every boundary (JSON, C#, SQL) as their canonical lowercase string form.

Never order work versions or publish versions by the timestamp inside an id:
workstation clocks skew. Their order comes from the claimed number.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
import uuid

__all__ = ["new_id", "derived_id", "is_id", "id_timestamp_ms"]

_lock = threading.Lock()
_last_ms = 0
_counter = 0


def _uuid7_polyfill() -> uuid.UUID:
    """RFC 9562 UUIDv7 with a 12-bit monotonic counter in rand_a."""
    global _last_ms, _counter
    with _lock:
        ms = time.time_ns() // 1_000_000
        if ms <= _last_ms:
            _counter += 1
            if _counter > 0xFFF:
                # Counter exhausted inside one millisecond: borrow the next one.
                _last_ms += 1
                _counter = 0
            ms = _last_ms
        else:
            _last_ms = ms
            _counter = int.from_bytes(os.urandom(2), "big") & 0x3FF
        counter = _counter
    rand_b = int.from_bytes(os.urandom(8), "big") & ((1 << 62) - 1)
    value = (ms & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76
    value |= counter << 64
    value |= 0b10 << 62
    value |= rand_b
    return uuid.UUID(int=value)


_native = getattr(uuid, "uuid7", None)


def new_id() -> str:
    """Return a new UUIDv7 as a lowercase string."""
    if _native is not None:
        return str(_native())
    return str(_uuid7_polyfill())


def derived_id(parent_id: str, role: str) -> str:
    """A UUIDv7 that is a pure function of ``parent_id`` and ``role``.

    For a child that must exist at most once per parent (a work's one publish):
    every writer computes the same id, and the store's exclusive create lets
    exactly one of them write it. The timestamp bits are the parent's, so the
    record shards next to its parent; the rest comes from SHA-256.
    """
    if not is_id(parent_id):
        raise ValueError(f"parent_id must be a UUIDv7 string, got {parent_id!r}")
    digest = int.from_bytes(hashlib.sha256(f"{parent_id}/{role}".encode()).digest()[:10], "big")
    rand_a = digest >> 68  # 12 bits
    rand_b = digest & ((1 << 62) - 1)
    value = (id_timestamp_ms(parent_id) & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76
    value |= rand_a << 64
    value |= 0b10 << 62
    value |= rand_b
    return str(uuid.UUID(int=value))


def is_id(value: object) -> bool:
    """True if ``value`` is a canonical UUIDv7 string."""
    if not isinstance(value, str) or len(value) != 36:
        return False
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return False
    return parsed.version == 7 and str(parsed) == value


def id_timestamp_ms(value: str) -> int:
    """Milliseconds since the epoch encoded in a UUIDv7. For sharding only."""
    return uuid.UUID(value).int >> 80
