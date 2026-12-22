"""Metadata on the project, subprojects and tasks, inherited down the tree as in TM4.

A value set on a record is one ``metadata.<key>`` annotation on it (records stay
write-once); setting the key again or unsetting it (a null value) is a newer
annotation, and the latest change wins (docs/reference/schema.md, Annotations). Reading
walks from the record up to the project: the nearest record with a value for a
key gives it, so a shot's ``start_frame`` overrides the project's and a task
under the shot inherits the shot's. Every resolved value says where it came from.

Categories, works and their versions carry no metadata of their own; they see
their task's (TM4's ``get_metadata(parent_task)``).
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from tik_manager5.core import metadata as md
from tik_manager5.core.records import Record
from tik_manager5.engine.auth import Principal
from tik_manager5.engine.context import EngineContext
from tik_manager5.engine.errors import WrongKind
from tik_manager5.engine.project import Projects

__all__ = ["MetadataItem", "ResolvedMetadata", "Metadata"]


@dataclass(frozen=True)
class Source:
    """The record a value was set on."""

    id: str
    kind: str
    label: str

    def to_dict(self) -> dict[str, str]:
        return {"id": self.id, "kind": self.kind, "label": self.label}


@dataclass(frozen=True)
class MetadataItem:
    """One resolved key.

    ``value`` comes from ``source`` (the nearest record up the tree that sets it).
    ``overridden`` is true when ``source`` is the record asked about (never for a category
    or work: they carry no metadata of their own). ``inherited`` /
    ``inherited_from`` are what the record would get without its own value (the value
    itself when it is not overridden; None when nothing above sets the key).
    ``conflicted``: the source's value is one of concurrent edits (see ``index.conflicts``).
    """

    key: str
    value: Any
    type: str
    source: Source
    overridden: bool
    inherited: Any = None
    inherited_from: Source | None = None
    conflicted: bool = False
    defined: bool = False

    @property
    def text(self) -> str:
        return md.format_value(self.value, self.type)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "value": self.value,
            "text": self.text,
            "type": self.type,
            "source": self.source.to_dict(),
            "overridden": self.overridden,
            "inherited": self.inherited,
            "inherited_text": md.format_value(self.inherited, self.type),
            "inherited_from": self.inherited_from.to_dict() if self.inherited_from else None,
            "conflicted": self.conflicted,
            "defined": self.defined,
        }


@dataclass(frozen=True)
class ResolvedMetadata:
    """Every key a record sees, defined keys first (TM4's order), then custom ones by name."""

    record_id: str
    #: The record whose metadata applies: the record itself, or a category's/work's task.
    owner_id: str
    items: tuple[MetadataItem, ...]
    definitions: Mapping[str, md.MetadataDefinition] = field(default_factory=dict)

    @property
    def values(self) -> dict[str, Any]:
        """``{key: value}``: what a DCC or a plugin applies (TM4's ``Metadata.get_value``)."""
        return {i.key: i.value for i in self.items}

    def get(self, key: str, default: Any = None) -> Any:
        item = self.item(key)
        return default if item is None else item.value

    def item(self, key: str) -> MetadataItem | None:
        return next((i for i in self.items if i.key == key), None)

    def __iter__(self) -> Iterator[MetadataItem]:
        return iter(self.items)

    def __len__(self) -> int:
        return len(self.items)

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "owner_id": self.owner_id,
            "values": self.values,
            "items": [i.to_dict() for i in self.items],
            "definitions": [d.to_dict() for d in self.definitions.values()],
        }


class Metadata:
    """Read, set and unset metadata. Writes go through ``Projects.annotate``."""

    def __init__(self, ctx: EngineContext, projects: Projects):
        self.ctx = ctx
        self.projects = projects

    def _owner(self, record: Record) -> Record:
        """The project, subproject or task whose metadata ``record`` sees."""
        if record.kind in md.METADATA_KINDS:
            return record
        for ancestor in self.ctx.index.ancestors(record.id):
            if ancestor.kind in md.METADATA_KINDS:
                return ancestor
        raise WrongKind(f"a {record.kind} has no metadata")

    def overrides(self, record_id: str) -> dict[str, Any]:
        """The values set on this record itself (unset keys left out)."""
        index = self.ctx.index
        out = {}
        for key in index.metadata_keys(record_id):
            value = index.value(record_id, md.field_for(key))
            if value is not None:
                out[key] = value
        return out

    def resolve(self, principal: Principal, record_id: str) -> ResolvedMetadata:
        self.ctx.authorize(principal, "read", record_id)
        index = self.ctx.index
        index.refresh()
        record = self.ctx.get(record_id)
        owner = self._owner(record)
        definitions = self.projects.definitions(owner.id)
        # Nearest first: the owner, then each record above it.
        chain = [owner] + [a for a in index.ancestors(owner.id) if a.kind in md.METADATA_KINDS]
        found: dict[str, list[tuple[Record, Any]]] = {}
        for holder in chain:
            for key, value in self.overrides(holder.id).items():
                found.setdefault(key, []).append((holder, value))
        ordered = [k for k in definitions if k in found] + sorted(
            k for k in found if k not in definitions
        )
        items = []
        for key in ordered:
            (holder, value), *above = found[key]
            source = self._source(holder)
            overridden = holder.id == record.id
            if overridden and above:
                inherited, inherited_from = above[0][1], self._source(above[0][0])
            elif overridden:
                inherited, inherited_from = None, None
            else:
                inherited, inherited_from = value, source
            definition = definitions.get(key)
            items.append(
                MetadataItem(
                    key=key,
                    value=value,
                    type=definition.type if definition else md.guess_type(value),
                    source=source,
                    overridden=overridden,
                    inherited=inherited,
                    inherited_from=inherited_from,
                    conflicted=bool(index.conflicts(holder.id, md.field_for(key))),
                    defined=definition is not None,
                )
            )
        return ResolvedMetadata(record.id, owner.id, tuple(items), definitions)

    def _source(self, record: Record) -> Source:
        return Source(record.id, record.kind, self.ctx.index.label(record.id))

    def _target(self, record_id: str) -> Record:
        record = self.ctx.get(record_id)
        if record.kind not in md.METADATA_KINDS:
            raise WrongKind(
                f"metadata is set on a project, subproject or task; {record_id} is a {record.kind}"
            )
        return record

    def set(self, principal: Principal, record_id: str, key: str, value: Any) -> Record:
        """Set ``key`` on a project, subproject or task (an override of what it inherits)."""
        self._target(record_id)
        if value is None:
            raise md.InvalidMetadata(f"{key}: a value cannot be null; unset the key to inherit")
        return self.projects.annotate(principal, record_id, md.field_for(key), value)

    def set_text(self, principal: Principal, record_id: str, key: str, text: str) -> Record:
        """Set ``key`` from what a person typed, read by its type
        (``tik_manager5.core.metadata``)."""
        self._target(record_id)
        value = md.parse_text(key, text, self.projects.definitions(record_id))
        return self.set(principal, record_id, key, value)

    def unset(self, principal: Principal, record_id: str, key: str) -> Record:
        """Remove this record's own value of ``key``: it inherits again (TM4's reset)."""
        self._target(record_id)
        field_name = md.field_for(key)
        self.ctx.index.refresh()
        if self.ctx.index.value(record_id, field_name) is None:
            label = self.ctx.index.label(record_id)
            raise md.InvalidMetadata(f"{key} is not set on {label!r}; it already inherits")
        return self.projects.annotate(principal, record_id, field_name, None)
