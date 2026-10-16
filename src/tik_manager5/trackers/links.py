"""Where TM5 keeps tracker links: ``tracker.<name>`` annotations (docs/schema.md).

Records are write-once, so linking is an annotation like any other change, and the latest
change wins (docs/decisions/0003):

- on the **project**: the link settings, ``ProjectLink`` (server URL, tracker project,
  whether a publish posts a comment and which status it sets). No credentials, ever.
- on a **subproject, task or category**: the tracker entity it mirrors,
  ``{"entity": "asset", "id": "<tracker id>", "name": "<name at the last sync>",
  "data": {<metadata at the last sync>}}``. The remembered name and data let a re-sync
  tell a change made on the tracker from a change made in TM5.
- on a **publish version**: what its publish posted (``state`` ``posted`` with the comment
  id, or ``pending`` with the error when the tracker could not be reached).

A null value unlinks.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from tik_manager5.core.annotations import tracker_field
from tik_manager5.core.records import Record

__all__ = [
    "LINKED_KINDS",
    "ProjectLink",
    "RecordLink",
    "project_record",
    "project_link",
    "record_link",
    "record_links",
]

#: Records sync links to tracker entities.
LINKED_KINDS = ("subproject", "task", "category")


@dataclass(frozen=True)
class ProjectLink:
    tracker: str
    url: str
    project_id: str
    project_name: str = ""
    push_on_publish: bool = True
    publish_status: str = ""
    #: The tracker owns the structure: subprojects, tasks and linked categories change
    #: there and arrive by sync; the engine refuses changing them here (TM5-145).
    drives_structure: bool = False

    def to_value(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "project_id": self.project_id,
            "project_name": self.project_name,
            "push_on_publish": self.push_on_publish,
            "publish_status": self.publish_status,
            "drives_structure": self.drives_structure,
        }

    def to_dict(self) -> dict[str, Any]:
        return {"tracker": self.tracker, **self.to_value()}

    @classmethod
    def from_value(cls, tracker: str, value: Any) -> ProjectLink | None:
        if not isinstance(value, dict) or not value.get("url") or not value.get("project_id"):
            return None
        return cls(
            tracker,
            str(value["url"]),
            str(value["project_id"]),
            str(value.get("project_name") or ""),
            bool(value.get("push_on_publish", True)),
            str(value.get("publish_status") or ""),
            bool(value.get("drives_structure", False)),
        )


@dataclass(frozen=True)
class RecordLink:
    """A subproject, task or category linked to a tracker entity."""

    record: Record
    entity: str
    id: str
    name: str
    data: dict[str, Any]
    #: Set when a person hid the record from a sync finding (``trackers.findings.hide``):
    #: ``{"by_sync": true, "reason": "canceled" | "missing"}``.
    hidden: dict[str, Any] | None = None
    #: A tracker task's status at the last sync (on a category's link).
    status: str = ""

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.record.kind, self.entity, self.id)

    def to_dict(self) -> dict[str, Any]:
        return {"entity": self.entity, "id": self.id, "name": self.name}


def project_record(index) -> Record | None:
    projects = index.records("project")
    return projects[0] if projects else None


def project_link(index, tracker: str) -> ProjectLink | None:
    project = project_record(index)
    if project is None:
        return None
    return ProjectLink.from_value(tracker, index.value(project.id, tracker_field(tracker)))


def record_link(index, record: Record, tracker: str) -> RecordLink | None:
    value = index.value(record.id, tracker_field(tracker))
    if not isinstance(value, dict) or not value.get("id") or not value.get("entity"):
        return None
    data = value.get("data")
    hidden = value.get("hidden")
    return RecordLink(
        record,
        str(value["entity"]),
        str(value["id"]),
        str(value.get("name") or ""),
        dict(data) if isinstance(data, dict) else {},
        dict(hidden) if isinstance(hidden, dict) else None,
        str(value.get("status") or ""),
    )


def record_links(index, tracker: str, kinds: Iterable[str] = LINKED_KINDS) -> list[RecordLink]:
    """Every linked record of ``kinds``, deleted ones included, ordered by record id."""
    out = []
    for kind in kinds:
        for record in index.records(kind):
            link = record_link(index, record, tracker)
            if link is not None:
                out.append(link)
    return sorted(out, key=lambda link: link.record.id)
