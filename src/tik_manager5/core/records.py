"""The record envelope shared by every entity.

A record is written once and never changed. Anything that changes over time
(a name, a status, a note, deletion) is a new ``annotation`` record that points
at its target, so no two writers ever touch the same file.

Hierarchy is ``parent_id`` pointers, never paths.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from tik_manager5.core import canonical
from tik_manager5.core.errors import SchemaTooNew
from tik_manager5.core.ids import is_id, new_id
from tik_manager5.core.machine import host_name

__all__ = ["SCHEMA_VERSION", "KINDS", "Record", "utc_now"]

#: Bump when the envelope or any body layout changes. Readers accept older
#: versions and refuse newer ones.
SCHEMA_VERSION = 1

#: Every record kind the Phase 1 schema knows.
KINDS = frozenset(
    {
        "project",  # root; body: name, settings
        "subproject",  # body: name, subproject_type (asset, sequence, shot, ...); nests
        "task",  # body: name; holds categories
        "category",  # one kind of work in a task (Model, Rig, ...); body: name
        "work",  # one artist stream of scene files for a category in one DCC; body: name, dcc
        "work_version",  # one saved scene; body: number, author, derived_from, scene_path, ...
        "publish",  # the one publish of a work, named after it; body: name
        "publish_version",  # one publish package; body: number, work_version_id, elements, ...
        "annotation",  # per-actor mutable facts about a target: label, status, note, deleted
        "principal",  # user, service account or external seat
        "grant",  # principal + subtree + capabilities
        "assignment",  # a principal assigned to a task; derives its grant (external seats)
        "submission",  # an external seat's publish, held in the studio's inbox until accepted
        "review",  # one send of a version for review; body: note, media, reviewers, ...
        "review_note",  # a reviewer's note under a review; body: text, frame, strokes, ...
        "studio",  # root of a studio folder's store: studio settings are annotations on it
        "studio_identity",  # a studio's uid, for studios made before it had one
        "studio_project",  # a studio's acceptance of a bound project (the studio lock)
    }
)


def utc_now() -> str:
    """ISO-8601 UTC timestamp with millisecond precision. Display only; never used for order."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class Record:
    kind: str
    id: str
    parent_id: str | None
    created_by: str
    created_at: str
    host: str
    body: dict[str, Any] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"unknown record kind {self.kind!r}")
        if not is_id(self.id):
            raise ValueError(f"record id must be a UUIDv7 string, got {self.id!r}")
        if self.parent_id is not None and not is_id(self.parent_id):
            raise ValueError(f"parent_id must be a UUIDv7 string, got {self.parent_id!r}")

    @classmethod
    def new(
        cls,
        kind: str,
        parent_id: str | None,
        created_by: str,
        body: dict[str, Any] | None = None,
        meta: dict[str, Any] | None = None,
        *,
        id: str | None = None,
        host: str | None = None,
    ) -> Record:
        return cls(
            kind=kind,
            id=id or new_id(),
            parent_id=parent_id,
            created_by=created_by,
            created_at=utc_now(),
            host=host or host_name(),
            body=dict(body or {}),
            meta=dict(meta or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "id": self.id,
            "parent_id": self.parent_id,
            "schema_version": self.schema_version,
            "created_by": self.created_by,
            "created_at": self.created_at,
            "host": self.host,
            "body": self.body,
            "meta": self.meta,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Record:
        version = int(data.get("schema_version", 1))
        if version > SCHEMA_VERSION:
            raise SchemaTooNew(
                f"record {data.get('id')} has schema {version}; this TM5 reads up to "
                f"{SCHEMA_VERSION}"
            )
        kind = data.get("kind")
        if isinstance(kind, str) and kind and kind not in KINDS:
            # New kinds arrive without a schema bump: a newer TM5 wrote it, so it reads
            # like a too-new record (skipped and counted), not like a damaged one.
            raise SchemaTooNew(
                f"record {data.get('id')} has kind {kind!r}; this TM5 does not know it"
            )
        return cls(
            kind=data["kind"],
            id=data["id"],
            parent_id=data.get("parent_id"),
            created_by=data["created_by"],
            created_at=data["created_at"],
            host=data.get("host", ""),
            body=dict(data.get("body") or {}),
            meta=dict(data.get("meta") or {}),
            schema_version=version,
        )

    @property
    def revision(self) -> str:
        """Content hash of the record. Stable across machines and filesystems."""
        return canonical.content_hash(self.to_dict())
