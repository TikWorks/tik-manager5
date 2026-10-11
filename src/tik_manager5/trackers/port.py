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
=================  ===============================================

An adapter turns its tracker's entities into ``TrackerEntity`` (``asset_type``, ``asset``,
``episode``, ``sequence``, ``shot``) and ``TrackerTask`` (one per tracker task: a TM5
category), with TM4's metadata names already mapped (``start_frame``, ``end_frame``, ``fps``).
``tik_manager5.trackers.sync`` maps those onto subprojects, tasks and categories the way TM4 does.

Adapters are standard library only, like the rest of the engine. Errors are
``TrackerError`` subclasses with a sentence a person can act on.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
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
    "TrackerEntity",
    "TrackerTask",
    "TrackerSnapshot",
    "PostedComment",
    "TrackerPort",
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


@dataclass(frozen=True)
class TrackerProject:
    id: str
    name: str
    status: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "status": self.status}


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
    ) -> PostedComment:
        """Comment on a task for a new publish version, moving it to ``status`` when given
        (TM4's ``publish_version``). ``work`` (the work's label) and ``version`` (the publish
        version's number) name what trackers with versions of their own create."""
        ...
