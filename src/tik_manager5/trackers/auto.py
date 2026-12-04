"""Automatic tracker sync: on opening a project, on switching to it and on a schedule.

TM4 synced a management-driven project whenever it opened, so new shots and tasks reached
artists without anyone running a sync, but it pulled everything every time. Here:

- **Change detection, not a full pull.** An adapter that can (``change_cursor``: Kitsu's
  newest project event, Flow's newest EventLogEntry id) says where the tracker's own event
  log stands. The last sync remembers it; when it has not moved, nothing is pulled. The
  cursor is the tracker's, never a clock.
- **One machine syncs.** Each sync claims the next number in the project's
  ``tracker-sync.<name>`` claim stream, the store's exclusive create that work versions
  use. Whoever gets the number syncs; everyone else sees ``busy`` and does nothing. The
  claim holds the cursor it synced to and the tracker's statuses, so the last good sync is
  the highest recorded claim, and the statuses can be shown when the tracker is offline.
  A sync that fails abandons its claim; one that dies is passed over once it is stale.
- **Nothing is deleted.** Sync never deletes; what it finds (gone, cancelled, moved) is
  returned for a person to act on (``findings``: hide it, or restore one hidden earlier).
- **Offline is a state, not an error.** An unreachable tracker gives ``offline``, with the
  time this process first saw it so and the statuses of the last sync.
"""

from __future__ import annotations

import contextlib
import os
import secrets
import threading
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any

from tik_manager5.core.errors import ClaimCollision, TikError
from tik_manager5.core.machine import host_name
from tik_manager5.core.records import utc_now
from tik_manager5.store.port import Claim, ClaimState
from tik_manager5.trackers import linked_tracker, open_tracker, require_link, tracker_info
from tik_manager5.trackers.links import project_record
from tik_manager5.trackers.port import (
    TrackerAuthError,
    TrackerError,
    TrackerNotLinked,
    TrackerUnavailable,
)
from tik_manager5.trackers.sync import Sync

__all__ = [
    "AutoSyncStatus",
    "auto_sync",
    "last_sync",
    "sync_stream",
]

#: A claim older than this that never became a sync is passed over.
STALE_AFTER = timedelta(minutes=30)

#: (tracker, url) -> when this process first failed to reach it (cleared on success).
_OFFLINE: dict[tuple[str, str], str] = {}
_OFFLINE_LOCK = threading.Lock()


def sync_stream(name: str) -> str:
    return f"tracker-sync.{name}"


@dataclass
class AutoSyncStatus:
    #: ``not_linked``, ``login`` (no login, or refused), ``offline``, ``busy`` (another
    #: machine is syncing), ``up_to_date``, ``synced`` (something was written), ``failed``.
    state: str
    tracker: str = ""
    label: str = ""
    message: str = ""
    #: What a sync wrote: ``{create, link, update, define}``.
    counts: dict[str, int] = field(default_factory=dict)
    findings: list[dict[str, Any]] = field(default_factory=list)
    failed: list[dict[str, Any]] = field(default_factory=list)
    #: The tracker's statuses (live, or from the last sync when offline).
    statuses: list[str] = field(default_factory=list)
    offline_since: str = ""
    #: The last good sync: ``{number, user, host, at, cursor}``.
    last: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "tracker": self.tracker,
            "label": self.label,
            "message": self.message,
            "counts": dict(self.counts),
            "findings": list(self.findings),
            "failed": list(self.failed),
            "statuses": list(self.statuses),
            "offline_since": self.offline_since,
            "last": self.last,
        }


def last_sync(store, name: str) -> Claim | None:
    """The highest recorded claim of the tracker's sync stream: the last good sync."""
    recorded = [c for c in store.list_claims(sync_stream(name)) if c.state == ClaimState.RECORDED]
    return max(recorded, key=lambda c: c.number, default=None)


def _describe(claim: Claim | None) -> dict[str, Any] | None:
    if claim is None:
        return None
    return {
        "number": claim.number,
        "user": claim.user,
        "host": claim.host,
        "at": claim.claimed_at,
        "cursor": str(claim.extra.get("cursor") or ""),
    }


def _stale(claim: Claim, now: datetime, stale_after: timedelta) -> bool:
    try:
        at = datetime.fromisoformat(claim.claimed_at.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return True
    return now - at >= stale_after


def auto_sync(
    engine,
    tracker: str | None = None,
    *,
    force: bool = False,
    now: datetime | None = None,
    lock=None,
) -> AutoSyncStatus:
    """Sync the project with its tracker when the tracker changed since the last sync.

    ``force`` syncs even when the change cursor has not moved (a person asked). ``lock``
    (a context manager) is held only while the index is read or written, never while the
    tracker is asked. Never raises for the tracker's sake: every outcome is a state.
    """
    lock = lock if lock is not None else contextlib.nullcontext()
    try:
        with lock:
            name = linked_tracker(engine, tracker)
            link = require_link(engine, name)
    except (TrackerNotLinked, TikError, ValueError):
        return AutoSyncStatus("not_linked", message="Not linked to a production tracker.")
    label = tracker_info(name).label
    status = AutoSyncStatus("up_to_date", name, label)
    store = engine.store
    marker = last_sync(store, name)
    status.last = _describe(marker)
    cached = [str(s) for s in (marker.extra.get("statuses") or [])] if marker else []
    key = (name, link.url)
    try:
        port = open_tracker(name, link.url)
        port.connect()
        cursor_of = getattr(port, "change_cursor", None)
        cursor = cursor_of(link.project_id) if cursor_of is not None else None
        statuses = list(port.statuses())
    except TrackerUnavailable as exc:
        with _OFFLINE_LOCK:
            since = _OFFLINE.setdefault(key, utc_now())
        return replace(
            status, state="offline", message=str(exc), statuses=cached, offline_since=since
        )
    except TrackerAuthError as exc:
        return replace(status, state="login", message=str(exc), statuses=cached)
    except TrackerError as exc:
        return replace(status, state="failed", message=str(exc), statuses=cached)
    with _OFFLINE_LOCK:
        _OFFLINE.pop(key, None)
    status.statuses = statuses
    previous = marker.extra.get("cursor") if marker is not None else None
    # An empty cursor (no event yet) still compares; None (the tracker cannot say) never,
    # on either side: a sync made without a cursor must not match a later empty one.
    if not force and cursor is not None and previous is not None and previous == cursor:
        status.message = f"Nothing new on {label} since the last sync."
        return status

    now = now or datetime.now(timezone.utc)
    stream = sync_stream(name)
    claims = store.list_claims(stream)
    top = max(claims, key=lambda c: c.number, default=None)
    if (
        top is not None
        and top.state == ClaimState.CLAIMING
        and not _stale(top, now, STALE_AFTER)
        and (marker is None or top.number > marker.number)
    ):
        return replace(
            status,
            state="busy",
            message=f"{top.user or 'Someone'} on {top.host or 'another machine'} is syncing "
            f"with {label}.",
        )
    number = (top.number if top is not None else 0) + 1
    token = secrets.token_hex(16)
    info = {
        "user": engine.principal.id,
        "host": getattr(engine.ctx, "host", None) or host_name(),
        "pid": os.getpid(),
        "tracker": name,
        "cursor": cursor,  # None stays None: "cannot say" is not "no event yet"
        "statuses": statuses,
    }
    try:
        store.claim(stream, number, token, info)
    except ClaimCollision:
        return replace(status, state="busy", message=f"Another machine is syncing with {label}.")
    try:
        snapshot = port.pull(link.project_id)
        sync = Sync(engine, port, link)
        with lock:
            emails = sync.people_emails()
        people = sync.lookup_people(emails)
        with lock:
            result = sync.apply(sync.plan(snapshot), people)
        with lock:
            project = project_record(engine.index)
        store.promote_claim(stream, number, token, project.id if project else "")
    except Exception as exc:  # noqa: BLE001 - disk full, share gone, an adapter's bug
        # Never leave the claim CLAIMING, or every machine reads "busy" until it is stale.
        message = str(exc) or type(exc).__name__
        with contextlib.suppress(Exception):
            store.abandon_claim(stream, number, token, message)
        state = "offline" if isinstance(exc, TrackerUnavailable) else "failed"
        return replace(status, state=state, message=message, statuses=statuses)
    status.last = _describe(last_sync(store, name))
    status.counts = result.plan.counts()
    status.findings = [f.to_dict() for f in result.plan.findings]
    status.failed = [f.to_dict() for f in result.failed]
    written = len(result.applied)
    status.state = "synced" if written else "up_to_date"
    if written:
        status.message = f"{written} change{'s' if written != 1 else ''} from {label}."
    else:
        status.message = f"{label} and this project already match."
    review = sum(1 for f in result.plan.findings if f.action)
    if review:
        status.message += f" {review} to review."
    return status
