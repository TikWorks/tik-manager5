"""Acting on what a sync found: hide a record the tracker dropped, restore one it brought
back.

Sync never deletes (``tik_manager5.trackers.sync``). TM4 omitted cancelled and deleted
tracker entities silently, and nothing said why something vanished. Here a person decides,
from the finding:

- ``hide`` writes the reversible ``deleted`` annotation and stamps the record's tracker
  link with ``hidden: {by_sync: true, reason}``, so everyone can see the hide came from the
  tracker, and later syncs stay quiet about it until the tracker brings it back. Hiding a
  category hides its works with it; hiding a task or subproject hides what is under it.
- ``restore`` undoes it (or undoes a person's delete of a record still live on the
  tracker).
"""

from __future__ import annotations

from typing import Any

from tik_manager5.core.annotations import tracker_field
from tik_manager5.trackers.port import TrackerError

__all__ = ["REASONS", "hide", "restore"]

REASONS = ("canceled", "missing")


def _link_value(engine, record_id: str, tracker: str) -> dict[str, Any]:
    value = engine.index.value(record_id, tracker_field(tracker))
    if not isinstance(value, dict) or not value.get("id"):
        raise TrackerError(f"{engine.index.label(record_id)!r} is not linked to {tracker}")
    return dict(value)


def hide(engine, tracker: str, record_id: str, reason: str = "missing") -> None:
    """Hide a linked record the tracker cancelled or deleted (reversible)."""
    if reason not in REASONS:
        raise ValueError(f"reason must be one of {', '.join(REASONS)}")
    engine.refresh()
    value = _link_value(engine, record_id, tracker)
    value["hidden"] = {"by_sync": True, "reason": reason}
    engine.annotate(record_id, tracker_field(tracker), value)
    if not engine.index.is_deleted(record_id):
        engine.delete(record_id)


def restore(engine, tracker: str, record_id: str) -> None:
    """Show a hidden linked record again; the next sync updates it as usual."""
    engine.refresh()
    value = _link_value(engine, record_id, tracker)
    if value.pop("hidden", None) is not None:
        engine.annotate(record_id, tracker_field(tracker), value)
    if engine.index.is_deleted(record_id):
        engine.restore(record_id)
