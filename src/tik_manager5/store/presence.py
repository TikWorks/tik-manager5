"""Presence notes as stored documents, shared by every store implementation.

A note is a small JSON document::

    {"user": "anil", "host": "ws12", "pid": 4242,
     "since": "2026-09-26T10:02:11.000Z", "heartbeat_at": "2026-09-26T10:07:11.000Z",
     "beat": 6, "info": {"name": "Anil", "work_version_id": "...", "interval": 60}}

``since`` and ``heartbeat_at`` are the writer's wall clock and are for display
only. ``beat`` is what readers watch: it grows by one with every write.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

from tik_manager5.core.machine import host_name
from tik_manager5.core.records import utc_now
from tik_manager5.store.port import PRESENCE_RESERVED_KEYS, Presence

__all__ = ["next_note", "presence_from_doc"]


def next_note(previous: Mapping[str, Any] | None, info: Mapping[str, Any]) -> dict[str, Any]:
    """The document to write: a fresh note, or ``previous`` refreshed (same ``since``, beat + 1)."""
    now = utc_now()
    since = now
    beat = 1
    if isinstance(previous, Mapping):
        if isinstance(previous.get("since"), str) and previous["since"]:
            since = previous["since"]
        prev_beat = previous.get("beat")
        if isinstance(prev_beat, int) and not isinstance(prev_beat, bool):
            beat = prev_beat + 1
    try:
        pid = int(info.get("pid", os.getpid()))
    except (TypeError, ValueError):
        pid = 0
    return {
        "user": str(info.get("user", "")),
        "host": str(info.get("host", host_name())),
        "pid": pid,
        "since": since,
        "heartbeat_at": now,
        "beat": beat,
        "info": {k: v for k, v in info.items() if k not in PRESENCE_RESERVED_KEYS},
    }


def presence_from_doc(scope_id: str, actor: str, doc: Mapping[str, Any]) -> Presence:
    beat = doc.get("beat", 1)
    if not isinstance(beat, int) or isinstance(beat, bool):
        beat = 1
    try:
        pid = int(doc.get("pid", 0) or 0)
    except (TypeError, ValueError):
        pid = 0
    extra = doc.get("info")
    return Presence(
        scope_id=scope_id,
        actor=actor,
        user=str(doc.get("user", "")),
        host=str(doc.get("host", "")),
        pid=pid,
        since=str(doc.get("since", "")),
        heartbeat_at=str(doc.get("heartbeat_at", "")),
        beat=beat,
        info=dict(extra) if isinstance(extra, Mapping) else {},
    )
