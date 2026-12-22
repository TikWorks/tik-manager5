"""Presence: who has a work open. Advisory only; it never blocks a save or an open.

Opening a work writes this actor's note (``store.write_presence``); while a hub follows
the DCC, the bridge heartbeats it (``tik_bridge.scene_presence``); closing clears it. The
hub shows the others:
"Adam has had this open since 10:02".

Liveness rule
-------------
Wall clocks are not compared across machines. A reader decides whether a note
is live by watching it on its **own monotonic clock**:

1. Every write of a note bumps its ``beat`` counter. The reader remembers, per
   note, the beat it last saw and the monotonic time that beat first appeared.
2. **live**: the reader saw the beat change, and the latest change is younger
   than ``live_for`` (default: three heartbeat intervals, 180 s) on the
   reader's monotonic clock.
3. **assumed**: the reader has not watched the note long enough to see a change
   (it first saw this beat less than ``live_for`` ago). As a display fallback
   the note is believed while the writer's ``heartbeat_at`` is within
   ``expire_after`` (default 10 minutes) of the reader's wall clock. That one
   comparison does cross machines, which is why the window is generous: it only
   hides notes left behind by a crash, and skew of a few minutes cannot flip it.
4. **stale**: anything else, i.e. the beat stopped changing for ``live_for``
   while this reader watched, or a note seen for the first time whose
   ``heartbeat_at`` is older than ``expire_after``.

A note never seen to change stays "assumed" for at most ``live_for`` after the
reader first sees it, then turns stale. A writer that keeps beating is live on
every reader that polls at least once per ``live_for``.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from tik_manager5.store.port import Presence

__all__ = [
    "DEFAULT_HEARTBEAT_INTERVAL",
    "DEFAULT_EXPIRE_AFTER",
    "LIVE",
    "ASSUMED",
    "STALE",
    "OpenBy",
    "PresenceTracker",
    "parse_time",
]

#: Seconds between the heartbeats of an open work.
DEFAULT_HEARTBEAT_INTERVAL = 60.0
#: Wall-clock display fallback for notes a reader has not watched change yet.
DEFAULT_EXPIRE_AFTER = timedelta(minutes=10)

LIVE = "live"
ASSUMED = "assumed"
STALE = "stale"


def parse_time(value: str) -> datetime | None:
    """An aware datetime from a note's ISO timestamp, or None."""
    try:
        when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return when if when.tzinfo is not None else when.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class OpenBy:
    """A presence note and what this reader concluded about it."""

    presence: Presence
    #: ``live``, ``assumed`` or ``stale``; see the module docstring.
    state: str

    @property
    def live(self) -> bool:
        """True for ``live`` and ``assumed``: worth showing as "has this open"."""
        return self.state != STALE

    @property
    def user(self) -> str:
        return self.presence.user

    @property
    def name(self) -> str:
        """The display name the writer gave, else its user id."""
        name = self.presence.info.get("name")
        return name if isinstance(name, str) and name else self.presence.user

    @property
    def since(self) -> datetime | None:
        """When the writer opened it, by the writer's clock (display only)."""
        return parse_time(self.presence.since)


class PresenceTracker:
    """Remembers what this reader saw of each note, to judge liveness without clock skew.

    One tracker per reading process (the engine keeps one). ``clock`` is a
    monotonic clock in seconds, ``wall`` returns an aware ``datetime`` (both
    injectable for tests).
    """

    def __init__(
        self,
        *,
        live_for: float = 3 * DEFAULT_HEARTBEAT_INTERVAL,
        expire_after: timedelta = DEFAULT_EXPIRE_AFTER,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ):
        self.live_for = float(live_for)
        self.expire_after = expire_after
        self._clock = clock
        self._wall = wall
        self._lock = threading.Lock()
        # (scope_id, actor) -> (beat, heartbeat_at, since, first seen at, changed while watched)
        self._seen: dict[tuple[str, str], tuple[int, str, str, float, bool]] = {}

    def _live_for(self, note: Presence) -> float:
        """``live_for``, stretched when the writer says it beats less often."""
        interval = note.info.get("interval")
        if isinstance(interval, (int, float)) and not isinstance(interval, bool) and interval > 0:
            return max(self.live_for, 3 * float(interval))
        return self.live_for

    def observe(self, scope_id: str, notes: Iterable[Presence]) -> list[OpenBy]:
        """Record one read of ``scope_id``'s notes and judge each one."""
        now = self._clock()
        out = []
        with self._lock:
            present = set()
            for note in notes:
                key = (scope_id, note.actor)
                present.add(key)
                token = (note.beat, note.heartbeat_at, note.since)
                previous = self._seen.get(key)
                if previous is None:
                    entry = (*token, now, False)
                elif previous[:3] != token:
                    entry = (*token, now, True)  # it moved while we watched
                else:
                    entry = previous
                self._seen[key] = entry
                out.append(OpenBy(note, self._judge(note, entry, now)))
            for key in [k for k in self._seen if k[0] == scope_id and k not in present]:
                del self._seen[key]
        return out

    def _judge(self, note: Presence, entry: tuple, now: float) -> str:
        _beat, _hb, _since, seen_at, changed = entry
        fresh = now - seen_at < self._live_for(note)
        if changed:
            return LIVE if fresh else STALE
        if not fresh:
            return STALE  # watched a full window and it never moved
        heartbeat = parse_time(note.heartbeat_at)
        if heartbeat is None or self._wall() - heartbeat > self.expire_after:
            return STALE
        return ASSUMED
