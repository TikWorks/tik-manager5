"""The tracker port: what TM5 needs from a production tracker.

Tik Manager 4 talks to Kitsu and ShotGrid through ``management_core.ManagementCore``
(``authenticate``, ``get_projects``, ``get_all_assets``/``get_all_shots``/``request_tasks``,
``get_available_status_lists``, ``publish_version``). This port keeps those five jobs and
nothing else, in tracker-neutral shapes, so Kitsu, Flow (ShotGrid), ftrack and SyncSketch
adapters can share one sync and one push:

=================  ===============================================
TM4                TM5 port
=================  ===============================================
authenticate       ``connect()``
get_projects       ``projects()`` / ``project(id)``
get_all_* + tasks  ``pull(project_id)`` -> ``TrackerSnapshot``
status lists       ``statuses()``
publish_version    ``post_publish(task_id, text, status)``
(new in TM5)       ``attach_media(posted, thumbnail, movie)``
=================  ===============================================

An adapter turns its tracker's entities into ``TrackerEntity`` (``asset_type``, ``asset``,
``episode``, ``sequence``, ``shot``) and ``TrackerTask`` (one per tracker task: a TM5
category), with TM4's metadata names already mapped (``start_frame``, ``end_frame``, ``fps``).
``tik_manager5.trackers.sync`` maps those onto subprojects, tasks and categories the way TM4 does.

Adapters are standard library only, like the rest of the engine. Errors are
``TrackerError`` subclasses with a sentence a person can act on.
"""

from __future__ import annotations

import mimetypes
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from tik_manager5.core.errors import TikError

__all__ = [
    "ENTITY_KINDS",
    "TrackerError",
    "TrackerAuthError",
    "TrackerUnavailable",
    "TrackerNotFound",
    "TrackerNotLinked",
    "TrackerUser",
    "TrackerProject",
    "CLOSED_STATUSES",
    "fetch_image",
    "iso_date",
    "TrackerEntity",
    "TrackerTask",
    "TrackerSnapshot",
    "PostedComment",
    "TrackerPort",
    "MEDIA_LIMIT",
    "MOVIE_SUFFIXES",
    "multipart",
    "read_media",
]

#: The tracker entities sync knows, in the order parents come before children.
ENTITY_KINDS = ("asset_type", "asset", "episode", "sequence", "shot")


class TrackerError(TikError):
    """A production tracker refused or could not answer. The message is for people."""


class TrackerAuthError(TrackerError):
    """No credentials, or the tracker refused them (wrong password, expired token)."""


class TrackerUnavailable(TrackerError):
    """The tracker could not be reached or failed (server down, timeout, 5xx)."""


class TrackerNotFound(TrackerError):
    """The tracker does not know that project, task or entity (any more)."""


class TrackerNotLinked(TrackerError):
    """The TM5 project is not linked to that tracker."""


@dataclass(frozen=True)
class TrackerUser:
    id: str
    name: str
    login: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "login": self.login}


#: Project statuses that mean the project is over: the project browser hides them first.
CLOSED_STATUSES = ("closed", "archived", "inactive", "hidden", "done", "complete", "completed")


@dataclass(frozen=True)
class TrackerProject:
    """A tracker project, as the project browser lists it. ``start`` and ``end`` are ISO
    dates (``2026-10-01``) or empty; ``thumbnail_url`` is what the adapter's ``thumbnail``
    fetches (empty: no picture)."""

    id: str
    name: str
    status: str = ""
    start: str = ""
    end: str = ""
    thumbnail_url: str = ""
    #: Project settings in TM4's metadata names (``fps``, ``resolution`` as text), which a
    #: project made from this one starts with.
    metadata: Mapping[str, Any] = field(default_factory=dict, compare=False)

    @property
    def closed(self) -> bool:
        return self.status.strip().casefold() in CLOSED_STATUSES

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "status": self.status,
            "start": self.start,
            "end": self.end,
            "thumbnail": bool(self.thumbnail_url),
            "closed": self.closed,
            "metadata": dict(self.metadata),
        }


def iso_date(value: Any) -> str:
    """A tracker's date or date-time (``2026-10-01T00:00:00``, ``2026-10-01``) as
    ``2026-10-01``; empty when it is not one."""
    text = str(value or "").strip()[:10]
    if len(text) == 10 and text[4] == "-" and text[7] == "-" and text.replace("-", "").isdigit():
        return text
    return ""


#: The largest thumbnail fetched; anything bigger is not a thumbnail.
THUMBNAIL_LIMIT = 4 * 1024 * 1024


def fetch_image(opener, url: str, headers: Mapping[str, str], timeout: float) -> bytes | None:
    """GET an image for the project browser. None on any failure: a missing picture never
    stops anyone picking a project."""
    import urllib.request

    request = urllib.request.Request(url, headers=dict(headers), method="GET")
    try:
        with opener(request, timeout=timeout) as response:
            raw = response.read(THUMBNAIL_LIMIT + 1)
    except Exception:  # noqa: BLE001 - network, HTTP or TLS: no picture
        return None
    if not raw or len(raw) > THUMBNAIL_LIMIT:
        return None
    return bytes(raw)


@dataclass(frozen=True)
class TrackerEntity:
    """One asset type, asset, episode, sequence or shot.

    ``parent_id``: an asset's asset type, a sequence's episode, a shot's sequence (or None).
    ``metadata`` uses TM4's key names (``start_frame``, ``end_frame``, ``fps``), as TM4's
    Kitsu sync maps ``frame_in``, ``frame_out`` and ``fps``.
    """

    id: str
    entity: str
    name: str
    parent_id: str | None = None
    canceled: bool = False
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TrackerTask:
    """One tracker task on an entity. TM4 makes it a category named after its task type."""

    id: str
    entity_id: str
    name: str
    status: str = ""
    order: int = 0


@dataclass(frozen=True)
class TrackerSnapshot:
    """Everything sync needs from one tracker project, read in one go."""

    project: TrackerProject
    entities: tuple[TrackerEntity, ...] = ()
    tasks: tuple[TrackerTask, ...] = ()

    def of(self, entity: str) -> list[TrackerEntity]:
        return [e for e in self.entities if e.entity == entity]


@dataclass(frozen=True)
class PostedComment:
    """What ``post_publish`` left on the tracker: the comment (a Kitsu comment, an ftrack or
    Flow note) and, where the tracker has them, the version it made (an ftrack AssetVersion,
    a Flow Version)."""

    id: str
    task_id: str
    status: str = ""
    version_id: str = ""


#: The largest thumbnail or preview movie uploaded with a publish.
MEDIA_LIMIT = 2 * 1024 * 1024 * 1024
#: Preview files a tracker plays as a movie.
MOVIE_SUFFIXES = (".mov", ".mp4", ".m4v", ".avi", ".webm", ".mkv")


def read_media(path: str | Path | None) -> tuple[str, bytes] | None:
    """(file name, bytes) of a thumbnail or preview to upload; None when there is none,
    it is missing or it is too big."""
    if not path:
        return None
    source = Path(path)
    try:
        if not source.is_file() or source.stat().st_size > MEDIA_LIMIT:
            return None
        return source.name, source.read_bytes()
    except OSError:
        return None


def multipart(field_name: str, filename: str, data: bytes) -> tuple[bytes, str]:
    """A ``multipart/form-data`` body holding one file: (body, content type)."""
    boundary = "tik" + secrets.token_hex(16)
    kind = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    safe = filename.replace('"', "_").replace("\r", "_").replace("\n", "_")
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field_name}"; filename="{safe}"\r\n'
        f"Content-Type: {kind}\r\n\r\n"
    ).encode()
    tail = f"\r\n--{boundary}--\r\n".encode()
    return head + data + tail, f"multipart/form-data; boundary={boundary}"


@runtime_checkable
class TrackerPort(Protocol):
    """One connection to one tracker server. ``name`` is the link key (``kitsu``),
    ``label`` the human name (``Kitsu``)."""

    name: str
    label: str
    url: str

    def connect(self) -> TrackerUser:
        """Log in (or check the token) and say who we are. ``TrackerAuthError`` when refused."""
        ...

    def projects(self) -> list[TrackerProject]:
        """The projects this login can see."""
        ...

    def project(self, project_id: str) -> TrackerProject: ...

    def pull(self, project_id: str) -> TrackerSnapshot:
        """Asset types, assets, episodes, sequences, shots and their tasks."""
        ...

    def statuses(self) -> list[str]:
        """Task status names an artist may set (TM4's ``get_available_status_lists``)."""
        ...

    def post_publish(
        self,
        task_id: str,
        text: str,
        status: str | None = None,
        *,
        work: str = "",
        version: int | None = None,
        author_email: str = "",
    ) -> PostedComment:
        """Comment on a task for a new publish version, moving it to ``status`` when given
        (TM4's ``publish_version``). ``work`` (the work's label) and ``version`` (the publish
        version's number) name what trackers with versions of their own create.
        ``author_email`` is the artist who published: the post is made as the tracker person
        with that email when the tracker allows it, else as the logged-in user."""
        ...

    def attach_media(
        self,
        posted: PostedComment,
        *,
        thumbnail: str | Path | None = None,
        movie: str | Path | None = None,
        revision: int | None = None,
    ) -> list[str]:
        """Upload the publish's thumbnail and preview movie onto what ``post_publish``
        made (TM4 uploaded the playblast to Kitsu or ShotGrid). ``revision`` is the publish
        version number. Returns what was attached (``thumbnail``, ``movie``)."""
        ...
