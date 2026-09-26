"""Permanent ids for every TM5 record.

Ids are UUIDv7 strings. They are unique across machines and sites, and they
cross every boundary (JSON, C#, SQL) as their canonical lowercase string form.

Never order versions by the timestamp inside an id: workstation clocks skew.
Version order comes from the claimed version number.
"""

from __future__ import annotations

import os
import threading
import time
import uuid

__all__ = ["new_id", "is_id", "id_timestamp_ms"]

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
