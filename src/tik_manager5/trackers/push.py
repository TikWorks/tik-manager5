"""Tell the tracker about a publish: TM4's "publish to management".

TM4's publish dialog posts a comment (the publish notes) on the management task chosen for
the category, optionally moving it to a status, and a failure there never fails the publish.
TM5 does the same without a dialog choice: a publish version's category is linked to one
tracker task by sync, so that task gets the comment.

- ``after_publish`` is an engine publish hook (``Engine.publish_hooks``): it runs once the
  publish version is committed, in whatever process published (the DCC panel, a farm job),
  when the project's link says ``push_on_publish``. It never raises.
- What happened is a ``tracker.<name>`` annotation on the publish version: ``posted`` (with
  the comment id) or ``pending`` (with why). ``push_pending`` (``tik tracker push``, the
  hub's sync) retries the pending ones; a posted one is never posted twice.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from tik_manager5.core.annotations import tracker_field
from tik_manager5.core.errors import TikError
from tik_manager5.core.records import Record
from tik_manager5.engine import Engine
from tik_manager5.trackers.links import ProjectLink, project_link, record_link
from tik_manager5.trackers.port import TrackerError, TrackerPort

__all__ = [
    "PushOutcome",
    "after_publish",
    "publish_target",
    "push_publish_version",
    "pending_publish_versions",
    "push_pending",
    "comment_text",
]

LOG = logging.getLogger(__name__)

#: How long a publish waits for the tracker before marking the push pending.
PUBLISH_TIMEOUT = 10.0

TrackerFactory = Callable[[ProjectLink], TrackerPort]


@dataclass(frozen=True)
class PushOutcome:
    publish_version_id: str
    tracker: str
    state: str  # "posted", "pending", "would_post", "skipped"
    message: str
    task_id: str = ""
    comment_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "publish_version_id": self.publish_version_id,
            "tracker": self.tracker,
            "state": self.state,
            "message": self.message,
            "task_id": self.task_id,
            "comment_id": self.comment_id,
        }


def _default_factory(link: ProjectLink, timeout: float | None = None) -> TrackerPort:
    from tik_manager5.trackers import open_tracker

    return open_tracker(link.tracker, link.url, timeout=timeout)


def publish_target(engine: Engine, publish_version: Record, tracker: str) -> tuple[str, str] | None:
    """(task id on the tracker, label path) for a publish version, from its category's
    link; None when the category is not linked."""
    index = engine.index
    chain = index.ancestors(publish_version.id)
    category = next((r for r in chain if r.kind == "category"), None)
    if category is None:
        return None
    link = record_link(index, category, tracker)
    if link is None or link.entity != "task":
        return None
    work = next((r for r in chain if r.kind == "work"), None)
    return link.id, index.label(work.id) if work is not None else ""


def comment_text(engine: Engine, publish_version: Record, work_label: str) -> str:
    number = publish_version.body.get("number")
    version = f"v{number:03d}" if isinstance(number, int) else "a new version"
    author = str(publish_version.body.get("author") or publish_version.created_by)
    notes = engine.current_notes(publish_version).strip()
    head = f"Published {work_label} {version} from Tik Manager ({author})."
    return f"{head}\n\n{notes}" if notes else head


def push_publish_version(
    engine: Engine,
    publish_version_id: str,
    tracker: str = "kitsu",
    *,
    dry_run: bool = False,
    force: bool = False,
    factory: TrackerFactory | None = None,
    timeout: float | None = None,
) -> PushOutcome:
    """Post one publish version to its category's tracker task and record the outcome.

    Already posted: skipped unless ``force``. Tracker failures become a ``pending`` record
    and outcome; nothing raises for them.
    """
    index = engine.index
    record = engine.get(publish_version_id)
    if record.kind != "publish_version":
        raise TikError(f"{publish_version_id} is a {record.kind}, not a publish version")
    link = project_link(index, tracker)
    if link is None:
        return PushOutcome(
            record.id, tracker, "skipped", f"The project is not linked to {tracker}."
        )
    target = publish_target(engine, record, tracker)
    if target is None:
        return PushOutcome(
            record.id, tracker, "skipped", "Its category is not linked to a tracker task."
        )
    task_id, work_label = target
    field = tracker_field(tracker)
    marker = index.value(record.id, field)
    if isinstance(marker, dict) and marker.get("state") == "posted" and not force:
        return PushOutcome(
            record.id,
            tracker,
            "skipped",
            "Already posted.",
            task_id,
            str(marker.get("comment_id") or ""),
        )
    if index.is_deleted(record.id):
        return PushOutcome(
            record.id, tracker, "skipped", "The publish version is deleted.", task_id
        )
    text = comment_text(engine, record, work_label)
    status = link.publish_status or None
    if dry_run:
        to = f" and set the status to {status}" if status else ""
        return PushOutcome(
            record.id, tracker, "would_post", f"Would comment{to}: {text.splitlines()[0]}", task_id
        )
    make = factory or (lambda lk: _default_factory(lk, timeout))
    try:
        port = make(link)
        number = record.body.get("number")
        posted = port.post_publish(
            task_id,
            text,
            status,
            work=work_label,
            version=number if isinstance(number, int) else None,
        )
    except TrackerError as exc:
        engine.annotate(
            record.id, field, {"state": "pending", "task_id": task_id, "error": str(exc)}
        )
        return PushOutcome(record.id, tracker, "pending", str(exc), task_id)
    value = {
        "state": "posted",
        "task_id": task_id,
        "comment_id": posted.id,
        "status": posted.status,
    }
    if posted.version_id:
        value["version_id"] = posted.version_id
    engine.annotate(record.id, field, value)
    shown = f" ({posted.status})" if posted.status else ""
    label = getattr(port, "label", tracker)
    return PushOutcome(
        record.id, tracker, "posted", f"Posted to {label}{shown}.", task_id, posted.id
    )


def pending_publish_versions(engine: Engine, tracker: str = "kitsu") -> list[Record]:
    """Publish versions whose push is pending, oldest number first per publish."""
    index = engine.index
    field = tracker_field(tracker)
    out = []
    for record in index.records("publish_version"):
        marker = index.value(record.id, field)
        if (
            isinstance(marker, dict)
            and marker.get("state") == "pending"
            and not index.is_deleted(record.id)
        ):
            out.append(record)
    return sorted(out, key=lambda r: (r.parent_id or "", r.body.get("number") or 0, r.id))


def push_pending(
    engine: Engine,
    tracker: str = "kitsu",
    *,
    dry_run: bool = False,
    factory: TrackerFactory | None = None,
) -> list[PushOutcome]:
    engine.refresh()
    return [
        push_publish_version(engine, r.id, tracker, dry_run=dry_run, factory=factory)
        for r in pending_publish_versions(engine, tracker)
    ]


def after_publish(engine: Engine, publish_version: Record) -> str | None:
    """The engine publish hook: post to every linked tracker that wants publishes.

    Returns a line for the artist, or None when nothing is linked. Never raises.
    """
    from tik_manager5.trackers import TRACKERS

    lines = []
    for name in TRACKERS:
        try:
            link = project_link(engine.index, name)
            if link is None or not link.push_on_publish:
                continue
            if publish_target(engine, publish_version, name) is None:
                continue
            outcome = push_publish_version(
                engine, publish_version.id, name, timeout=PUBLISH_TIMEOUT
            )
        except Exception as exc:  # noqa: BLE001 - a tracker never fails a publish
            LOG.warning("posting the publish to %s failed: %s", name, exc, exc_info=True)
            lines.append(f"{name}: not posted ({exc})")
            continue
        label = TRACKERS[name].label
        if outcome.state == "posted":
            lines.append(f"{label}: {outcome.message}")
        elif outcome.state == "pending":
            lines.append(
                f"{label}: not posted yet ({outcome.message}). `tik tracker push` or the hub's "
                "Sync retries it."
            )
    return "\n".join(lines) or None
