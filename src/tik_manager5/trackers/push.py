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

TM5-144 adds what TM4's publish dialog had and more:

- **A status per publish.** The publish window shows the category's tracker task and its
  status at the last sync (``publish_choices``) and offers the statuses an artist may set
  (``allowed_statuses``: the studio's ``publish.tracker_statuses``, else every artist
  status but the approval ones). The choice reaches the hook through
  ``Engine.publish_options["tracker"]`` and is kept on a pending push, so a retry sets the
  same status.
- **Thumbnail and preview.** The publish version's thumbnail and its first preview movie are
  uploaded onto what the post made (``TrackerPort.attach_media``: a Kitsu preview revision
  numbered as the publish version, Flow's Version image and movie, ftrack components). An
  upload that fails leaves the post ``posted`` with ``media: "pending"``; the retry uploads
  only the media.
- **The right author.** The post is made as the tracker person whose email is the
  publishing person's (``author_email``), where the tracker allows posting for someone.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from tik_manager5.core.annotations import tracker_field
from tik_manager5.core.errors import TikError
from tik_manager5.core.records import Record
from tik_manager5.engine import Engine
from tik_manager5.trackers.links import ProjectLink, project_link, record_link
from tik_manager5.trackers.port import MOVIE_SUFFIXES, PostedComment, TrackerError, TrackerPort

__all__ = [
    "APPROVAL",
    "PushOutcome",
    "after_publish",
    "allowed_statuses",
    "author_email",
    "media_of",
    "publish_choices",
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

#: Status names only supervisors set, unless the studio's allowlist names them.
APPROVAL = re.compile(r"\b(approved|final|done|completed?|closed)\b", re.IGNORECASE)


def allowed_statuses(engine: Engine, statuses: Iterable[str]) -> list[str]:
    """The statuses an artist may move a task to on publish: the studio's
    ``publish.tracker_statuses`` allowlist when set, else all but the approval ones."""
    from tik_manager5.core.paths import split_aliases

    found = [str(s) for s in statuses if str(s).strip()]
    try:
        listed = engine.settings().get("publish", "tracker_statuses", "")
    except Exception:  # noqa: BLE001 - settings never stop a publish
        listed = ""
    allow = {a.casefold() for a in split_aliases(listed)} if listed else set()
    if allow:
        return [s for s in found if s.casefold() in allow]
    return [s for s in found if not APPROVAL.search(s)]


def _category_link(engine: Engine, record_id: str, tracker: str):
    index = engine.index
    category = next((r for r in index.ancestors(record_id) if r.kind == "category"), None)
    if category is None:
        return None
    link = record_link(index, category, tracker)
    return link if link is not None and link.entity == "task" else None


def publish_choices(engine: Engine, work_version_id: str) -> list[dict[str, Any]]:
    """What the publish window offers per linked tracker: the task the publish posts to,
    its status at the last sync, the statuses the artist may pick (from the last sync, so
    it works offline) and the default (the link's ``publish_status``)."""
    from tik_manager5.trackers import TRACKERS
    from tik_manager5.trackers.auto import last_sync

    out = []
    for name in TRACKERS:
        link = project_link(engine.index, name)
        if link is None or not link.push_on_publish:
            continue
        task = _category_link(engine, work_version_id, name)
        if task is None:
            continue
        last = last_sync(engine.store, name)
        cached = [str(s) for s in (last.extra.get("statuses") or [])] if last else []
        statuses = allowed_statuses(engine, cached)
        default = link.publish_status if link.publish_status in statuses else ""
        out.append(
            {
                "tracker": name,
                "label": TRACKERS[name].label,
                "task_id": task.id,
                "task": task.name,
                "status": task.status,
                "statuses": statuses,
                "default": default,
            }
        )
    return out


def author_email(engine: Engine, record: Record) -> str:
    """The email of the person who made ``record``: the project's principal record whose
    id or name is its author."""
    author = str(record.body.get("author") or record.created_by or "")
    if not author:
        return ""
    wanted = author.casefold()
    for person in engine.index.records("principal"):
        body = person.body
        if wanted in (person.id.casefold(), str(body.get("name") or "").casefold()):
            email = str(body.get("email") or "").strip()
            if email:
                return email
    return ""


def media_of(engine: Engine, record: Record) -> tuple[str | None, str | None]:
    """(thumbnail, preview movie) files of a publish version, or None each."""
    thumbnail = None
    if record.body.get("thumbnail"):
        path = engine.ctx.abs_path(str(record.body["thumbnail"]))
        thumbnail = str(path) if path.is_file() else None
    movie = None
    for element in record.body.get("elements") or []:
        if not isinstance(element, dict) or not element.get("preview"):
            continue
        rel = str(element.get("path") or "")
        if rel.lower().endswith(MOVIE_SUFFIXES):
            path = engine.ctx.abs_path(rel)
            if path.is_file():
                movie = str(path)
                break
    return thumbnail, movie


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


_KEEP = object()


def push_publish_version(
    engine: Engine,
    publish_version_id: str,
    tracker: str = "kitsu",
    *,
    dry_run: bool = False,
    force: bool = False,
    factory: TrackerFactory | None = None,
    timeout: float | None = None,
    status: Any = _KEEP,
) -> PushOutcome:
    """Post one publish version to its category's tracker task, upload its thumbnail and
    preview, and record the outcome.

    ``status`` is the artist's choice for this publish: a status name, or "" to leave the
    task's status. Left out, a pending push keeps the choice it was made with, else the
    link's ``publish_status`` applies. A choice the studio does not allow artists is
    dropped (the task keeps its status). Already posted: skipped unless ``force``, except
    that media still pending is uploaded. Tracker failures become a ``pending`` record and
    outcome; nothing raises for them.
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
    marker = dict(marker) if isinstance(marker, dict) else {}
    make = factory or (lambda lk: _default_factory(lk, timeout))
    if marker.get("state") == "posted" and not force:
        if marker.get("media") == "pending" and not dry_run:
            return _retry_media(engine, record, link, marker, make)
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
    if status is _KEEP:
        status = marker["status_choice"] if "status_choice" in marker else link.publish_status
    chosen = str(status or "")
    dropped = ""
    if chosen and chosen != link.publish_status and not allowed_statuses(engine, [chosen]):
        dropped = f" {chosen} is for supervisors; the status was left alone."
        chosen = ""
    if dry_run:
        to = f" and set the status to {chosen}" if chosen else ""
        return PushOutcome(
            record.id,
            tracker,
            "would_post",
            f"Would comment{to}: {text.splitlines()[0]}{dropped}",
            task_id,
        )
    email = author_email(engine, record)
    number = record.body.get("number")
    try:
        port = make(link)
        posted = port.post_publish(
            task_id,
            text,
            chosen or None,
            work=work_label,
            version=number if isinstance(number, int) else None,
            author_email=email,
        )
    except TrackerError as exc:
        engine.annotate(
            record.id,
            field,
            {"state": "pending", "task_id": task_id, "error": str(exc), "status_choice": chosen},
        )
        return PushOutcome(record.id, tracker, "pending", str(exc) + dropped, task_id)
    value: dict[str, Any] = {
        "state": "posted",
        "task_id": task_id,
        "comment_id": posted.id,
        "status": posted.status,
    }
    if posted.version_id:
        value["version_id"] = posted.version_id
    label = getattr(port, "label", tracker)
    media_note = _attach(engine, record, port, posted, value)
    engine.annotate(record.id, field, value)
    shown = f" ({posted.status})" if posted.status else ""
    return PushOutcome(
        record.id,
        tracker,
        "posted",
        f"Posted to {label}{shown}.{media_note}{dropped}",
        task_id,
        posted.id,
    )


def _attach(engine: Engine, record: Record, port, posted: PostedComment, value: dict) -> str:
    """Upload the publish's thumbnail and preview; note the outcome in ``value``. Returns
    a sentence for the artist (empty when there was nothing to upload)."""
    thumbnail, movie = media_of(engine, record)
    attach = getattr(port, "attach_media", None)
    if attach is None or (thumbnail is None and movie is None):
        return ""
    number = record.body.get("number")
    try:
        sent = attach(
            posted,
            thumbnail=thumbnail,
            movie=movie,
            revision=number if isinstance(number, int) else None,
        )
    except TrackerError as exc:
        value["media"] = "pending"
        value["media_error"] = str(exc)
        return f" The preview was not uploaded yet ({exc})."
    value.pop("media_error", None)
    value["media"] = sorted(sent)
    return f" Uploaded the {' and '.join(sorted(sent))}." if sent else ""


def _retry_media(engine: Engine, record: Record, link: ProjectLink, marker: dict, make):
    tracker = link.tracker
    posted = PostedComment(
        str(marker.get("comment_id") or ""),
        str(marker.get("task_id") or ""),
        str(marker.get("status") or ""),
        str(marker.get("version_id") or ""),
    )
    try:
        port = make(link)
    except TrackerError as exc:
        return PushOutcome(record.id, tracker, "pending", str(exc), posted.task_id, posted.id)
    note = _attach(engine, record, port, posted, marker)
    engine.annotate(record.id, tracker_field(tracker), marker)
    state = "pending" if marker.get("media") == "pending" else "posted"
    return PushOutcome(
        record.id,
        tracker,
        state,
        note.strip() or "Nothing to upload.",
        posted.task_id,
        posted.id,
    )


def pending_publish_versions(engine: Engine, tracker: str = "kitsu") -> list[Record]:
    """Publish versions whose push (or whose preview upload) is pending, oldest number
    first per publish."""
    index = engine.index
    field = tracker_field(tracker)
    out = []
    for record in index.records("publish_version"):
        marker = index.value(record.id, field)
        if (
            isinstance(marker, dict)
            and (marker.get("state") == "pending" or marker.get("media") == "pending")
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
    make = factory or _opened_once()
    return [
        push_publish_version(engine, r.id, tracker, dry_run=dry_run, factory=make)
        for r in pending_publish_versions(engine, tracker)
    ]


def _opened_once() -> TrackerFactory:
    """The default factory, opening (and signing in to) each server once for a run of
    pushes. A failed open is not kept, so the next push tries again."""
    opened: dict[tuple[str, str], TrackerPort] = {}

    def make(link: ProjectLink) -> TrackerPort:
        key = (link.tracker, link.url)
        port = opened.get(key)
        if port is None:
            port = opened[key] = _default_factory(link)
        return port

    return make


def after_publish(engine: Engine, publish_version: Record) -> str | None:
    """The engine publish hook: post to every linked tracker that wants publishes.

    Returns a line for the artist, or None when nothing is linked. Never raises. The
    artist's status choice per tracker comes from ``engine.publish_options["tracker"]``
    (``{name: status}``, "" to leave the status).
    """
    from tik_manager5.trackers import TRACKERS

    options = getattr(engine, "publish_options", None) or {}
    choices = options.get("tracker") if isinstance(options, dict) else None
    choices = choices if isinstance(choices, dict) else {}
    lines = []
    for name in TRACKERS:
        try:
            link = project_link(engine.index, name)
            if link is None or not link.push_on_publish:
                continue
            if publish_target(engine, publish_version, name) is None:
                continue
            extra: dict[str, Any] = {}
            if name in choices:
                extra["status"] = str(choices[name] or "")
            outcome = push_publish_version(
                engine, publish_version.id, name, timeout=PUBLISH_TIMEOUT, **extra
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
