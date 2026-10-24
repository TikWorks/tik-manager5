"""Pull a tracker project's structure into a TM5 project, the way TM4 does it.

TM4's Kitsu sync (``management/kitsu/main.py``, ``SyncBlock``) builds this tree, and so
does this module:

```
project
├── Assets                    subproject (asset)       one per project
│   └── <asset type>          subproject (asset)       Character, Prop...
│       └── <asset>           task                     Hero
│           └── <task type>   category                 Modeling, Rigging...
└── Shots                     subproject (shot)
    └── <episode>             subproject (episode)     when the project has episodes
        └── <sequence>        subproject (sequence)    SQ010; its frame range and fps
            ├── <sequence>    task                     only when the sequence has tasks
            └── <shot>        task                     SH0010; frame_in/out and fps
                └── <task type> category               Layout, Animation...
```

Rules:

- **Created through the engine's normal calls** (``create_subproject``, ``create_task``,
  ``create_category``), so every naming rule holds. Each record gets a ``tracker.<name>``
  link annotation holding the tracker id, so a re-sync finds it again whatever it is called.
- **Never duplicated.** A record is found by its link first, then (once) by its label among
  the live siblings, which adopts a record someone made by hand.
- **Never deleted.** An entity gone from the tracker, cancelled there, or deleted in TM5 is
  reported (``findings``), never deleted, restored or moved here. TM4 omits a cancelled
  entity's task; TM5 reports it instead, so nobody's work disappears because of a tracker.
- **Renames on the tracker become labels.** When the tracker's name changed since the last
  sync, the record gets a ``label`` annotation; folders on disk keep their names. A rename
  made in TM5 (tracker name unchanged) is kept.
- **Metadata** (``start_frame``, ``end_frame``, ``fps``): set when the record is created
  or linked, and again only when the tracker's value changed since the last sync.
- **Dry run first.** ``Sync.plan()`` reads the tracker and the index and changes nothing;
  ``Sync.apply(plan)`` writes it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from tik_manager5.core import metadata as md
from tik_manager5.core import settings as st
from tik_manager5.core.annotations import tracker_field
from tik_manager5.core.errors import TikError
from tik_manager5.core.records import Record
from tik_manager5.engine import Engine, naming
from tik_manager5.engine.auth import SYNC_PRINCIPAL
from tik_manager5.engine.errors import InvalidName
from tik_manager5.trackers.links import ProjectLink, RecordLink, project_record, record_links
from tik_manager5.trackers.port import (
    TrackerEntity,
    TrackerError,
    TrackerPort,
    TrackerSnapshot,
    TrackerTask,
)

__all__ = [
    "ROOTS",
    "Change",
    "Finding",
    "SyncPlan",
    "SyncResult",
    "Sync",
    "safe_name",
    "set_metadata",
]

#: The two top subprojects TM4 makes for a tracker project: (link id, name, subproject type).
ROOTS = {"assets": ("Assets", "asset"), "shots": ("Shots", "shot")}

_SUBPROJECT_TYPES = {"asset_type": "asset", "episode": "episode", "sequence": "sequence"}


def safe_name(name: str, fallback: str) -> str:
    """A tracker name as a TM5 name: characters a folder cannot hold become ``_``, outer
    spaces and trailing dots go. Empty names fall back to the tracker id (TM4 does too)."""
    text = (name or "").strip()
    if not text:
        text = fallback
    try:
        text = naming.sanitize_component(text).strip()
    except InvalidName:
        text = naming.sanitize_component(fallback)
    return text


def _by_parent(entities: list[TrackerEntity]) -> dict[str | None, list[TrackerEntity]]:
    """``entities`` grouped by ``parent_id``, each group in the order of ``entities``."""
    grouped: dict[str | None, list[TrackerEntity]] = {}
    for entity in entities:
        grouped.setdefault(entity.parent_id, []).append(entity)
    return grouped


@dataclass
class Change:
    """One thing sync writes. ``op`` is ``create`` (a new record), ``link`` (adopt a record
    with the same label), ``update`` (rename and/or metadata of a linked record) or
    ``define`` (a project category definition for a task type nothing defines yet; ``kind``
    is ``category_definition`` and ``metadata`` the definition)."""

    op: str
    kind: str
    entity: str
    tracker_id: str
    name: str
    path: str
    detail: str
    key: str
    parent: str | None = None
    record_id: str | None = None
    subproject_type: str = ""
    rename_to: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    link: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "op": self.op,
            "kind": self.kind,
            "entity": self.entity,
            "tracker_id": self.tracker_id,
            "name": self.name,
            "path": self.path,
            "detail": self.detail,
            "record_id": self.record_id,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class Finding:
    """Something sync noticed and left alone, for a person to decide.

    ``code``: ``missing`` (gone from the tracker), ``canceled``, ``deleted_here`` (deleted
    in TM5, live on the tracker), ``back`` (hidden from a finding earlier, live on the
    tracker again), ``moved`` (another parent on the tracker), ``taken`` (the name is used
    by another record), ``linked_elsewhere``, ``duplicate``, ``failed``.

    ``action`` is what a person can do about it (``trackers.findings``): ``hide`` (a
    missing or cancelled record), ``restore`` (a hidden one live on the tracker), or empty.
    """

    code: str
    path: str
    message: str
    tracker_id: str = ""
    record_id: str | None = None

    @property
    def action(self) -> str:
        if self.record_id is None:
            return ""
        if self.code in ("missing", "canceled"):
            return "hide"
        if self.code in ("back", "deleted_here"):
            return "restore"
        return ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "path": self.path,
            "message": self.message,
            "tracker_id": self.tracker_id,
            "record_id": self.record_id,
            "action": self.action,
        }


@dataclass
class SyncPlan:
    tracker: str
    label: str
    link: ProjectLink
    changes: list[Change] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    #: tracker entity -> how many the tracker project has
    pulled: dict[str, int] = field(default_factory=dict)

    def counts(self) -> dict[str, int]:
        out = {"create": 0, "link": 0, "update": 0, "define": 0}
        for change in self.changes:
            out[change.op] = out.get(change.op, 0) + 1
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "tracker": self.tracker,
            "label": self.label,
            "link": self.link.to_dict(),
            "changes": [c.to_dict() for c in self.changes],
            "findings": [f.to_dict() for f in self.findings],
            "counts": self.counts(),
            "pulled": dict(self.pulled),
        }


@dataclass
class SyncResult:
    plan: SyncPlan
    dry_run: bool
    applied: list[Change] = field(default_factory=list)
    failed: list[Finding] = field(default_factory=list)
    #: The project's people newly matched to a tracker person by email.
    people: int = 0

    def to_dict(self) -> dict[str, Any]:
        out = self.plan.to_dict()
        out["dry_run"] = self.dry_run
        out["applied"] = len(self.applied)
        out["failed"] = [f.to_dict() for f in self.failed]
        out["people"] = self.people
        return out


@dataclass
class _Node:
    """A record sync works under: an existing one (``record_id``) or one it will create."""

    ref: str
    path: str
    record_id: str | None


class Sync:
    """``plan()`` then ``apply(plan)`` for one tracker on one engine."""

    def __init__(self, engine: Engine, tracker: TrackerPort, link: ProjectLink):
        self.engine = engine
        self.tracker = tracker
        self.link = link
        self.field = tracker_field(tracker.name)

    # Planning ---------------------------------------------------------------------------
    def plan(self, snapshot: TrackerSnapshot | None = None) -> SyncPlan:
        """What a sync would write, reading the tracker (unless given a snapshot) and the
        index. Writes nothing."""
        if snapshot is None:
            snapshot = self.tracker.pull(self.link.project_id)
        engine = self.engine
        engine.refresh()
        index = engine.index
        project = project_record(index)
        if project is None:
            raise TikError("this folder holds no project")
        self._index = index
        self._plan = SyncPlan(self.tracker.name, self.tracker.label, self.link)
        self._links = {link.key: link for link in record_links(index, self.tracker.name)}
        self._seen: set[tuple[str, str, str]] = set()
        self._planned_names: dict[tuple[str, str], set[str]] = {}
        self._serial = 0
        self._hidden: dict[str, bool] = {}
        root = _Node(project.id, "", project.id)

        by_kind: dict[str, list[TrackerEntity]] = {}
        for entity in snapshot.entities:
            by_kind.setdefault(entity.entity, []).append(entity)
        for kind, entities in by_kind.items():
            self._plan.pulled[kind] = len(entities)
            entities.sort(key=lambda e: (e.name.casefold(), e.id))
        self._plan.pulled["task"] = len(snapshot.tasks)
        tasks_of: dict[str, list[TrackerTask]] = {}
        for task in snapshot.tasks:
            tasks_of.setdefault(task.entity_id, []).append(task)

        assets = by_kind.get("asset", [])
        types = by_kind.get("asset_type", [])
        episodes = by_kind.get("episode", [])
        sequences = by_kind.get("sequence", [])
        shots = by_kind.get("shot", [])
        # Children by parent, each list still in the (name, id) order sorted above.
        assets_of = _by_parent(assets)
        sequences_of = _by_parent(sequences)
        shots_of = _by_parent(shots)
        roots: dict[str, _Node | None] = {}

        def make_root(root_id: str) -> None:
            name, subproject_type = ROOTS[root_id]
            roots[root_id] = self._ensure(
                "subproject", "root", root_id, name, root, subproject_type=subproject_type
            )

        def categories(entity_id: str, holder: _Node | None) -> None:
            if holder is None:
                return  # its entity was skipped, and that was reported
            for task in tasks_of.get(entity_id, []):
                self._ensure("category", "task", task.id, task.name, holder, status=task.status)

        def task_of(entity: TrackerEntity, parent: _Node | None) -> None:
            categories(entity.id, self._ensure_entity(entity, parent, "task"))

        def container(entity: TrackerEntity, parent: _Node | None) -> _Node | None:
            """A subproject (asset type, episode, sequence) and, when the tracker has tasks
            on an episode or sequence itself, TM4's task named after it."""
            node = self._ensure_entity(entity, parent, "subproject")
            if node is not None and entity.entity != "asset_type" and entity.id in tasks_of:
                holder = self._ensure("task", entity.entity, entity.id, entity.name, node)
                categories(entity.id, holder)
            return node

        # Assets: Assets / <asset type> / <asset> / <task type>
        if assets:
            make_root("assets")
        type_ids = {t.id for t in types}
        for asset_type in types:
            mine = assets_of.get(asset_type.id, [])
            if not mine:
                continue  # TM4 makes a type's subproject when an asset needs it
            node = container(asset_type, roots.get("assets"))
            for asset in mine:
                task_of(asset, node)
        for asset in assets:
            if asset.parent_id not in type_ids:
                task_of(asset, roots.get("assets"))

        # Shots: Shots / [<episode> /] <sequence> / <shot> / <task type>
        if episodes or sequences or shots:
            make_root("shots")
        episode_ids = {e.id for e in episodes}
        sequence_ids = {q.id for q in sequences}

        def sequence_tree(sequence: TrackerEntity, parent: _Node | None) -> None:
            node = container(sequence, parent)
            for shot in shots_of.get(sequence.id, []):
                task_of(shot, node)

        for episode in episodes:
            node = container(episode, roots.get("shots"))
            for sequence in sequences_of.get(episode.id, []):
                sequence_tree(sequence, node)
        for sequence in sequences:
            if sequence.parent_id not in episode_ids:
                sequence_tree(sequence, roots.get("shots"))
        for shot in shots:
            if shot.parent_id not in sequence_ids:
                task_of(shot, roots.get("shots"))
        self._plan_definitions(snapshot)
        self._report_missing(snapshot)
        return self._plan

    def _plan_definitions(self, snapshot: TrackerSnapshot) -> None:
        """A ``define`` change for each task type no scope defines: a project category of
        type asset or shot by where the task type occurs (any when both), so New Task offers
        it and publishes know it. Studio definitions stay as they are: a project definition
        only adds. Planned on every sync, so a task type added on the tracker later is
        defined too."""
        try:
            defined = self.engine.settings().section("categories")
        except (TikError, ValueError, OSError):
            return  # unreadable settings: categories still sync, undefined
        known = {naming.collision_key(n) for n in defined}
        kind_of = {e.id: e.entity for e in snapshot.entities}
        where: dict[str, set[str]] = {}
        names: dict[str, str] = {}
        for task in sorted(snapshot.tasks, key=lambda t: (t.order, t.name.casefold(), t.id)):
            entity = kind_of.get(task.entity_id)
            if entity is None:
                continue
            name = safe_name(task.name, task.id)
            key = naming.collision_key(name)
            if key in known:
                continue
            names.setdefault(key, name)
            where.setdefault(key, set()).add("asset" if entity == "asset" else "shot")
        for key, name in names.items():
            try:
                naming.check_name(name, "category name")
            except InvalidName:
                continue
            found = where[key]
            kind = next(iter(found)) if len(found) == 1 else ""
            shown = f"{kind} tasks" if kind else "any task"
            self._plan.changes.append(
                Change(
                    "define",
                    "category_definition",
                    "task_type",
                    name,
                    name,
                    f"categories/{name}",
                    f"Define category {name!r} for {shown} (a {self.tracker.label} task type "
                    "nothing defines yet)",
                    self._next_key(),
                    metadata={"type": kind},
                )
            )

    def _hidden_here(self, record_id: str) -> bool:
        """Deleted, or under a deleted record."""
        if record_id in self._hidden:
            return self._hidden[record_id]
        index = self._index
        answer = any(index.is_deleted(rid) for rid in index.lineage(record_id))
        self._hidden[record_id] = answer
        return answer

    def _path_of(self, record_id: str) -> str:
        index = self._index
        names = [index.label(r.id) for r in index.ancestors(record_id) if r.kind != "project"]
        return "/".join([*reversed(names), index.label(record_id)])

    def _ensure_entity(
        self, entity: TrackerEntity, parent: _Node | None, kind: str
    ) -> _Node | None:
        if entity.canceled and (kind, entity.entity, entity.id) not in self._links:
            where = parent.path + "/" if parent and parent.path else ""
            self._plan.findings.append(
                Finding(
                    "canceled",
                    where + safe_name(entity.name, entity.id),
                    f"{self.tracker.label} {entity.entity.replace('_', ' ')} "
                    f"{entity.name or entity.id!r} is cancelled there; nothing was created for it.",
                    entity.id,
                )
            )
            return None
        node = self._ensure(
            kind,
            entity.entity,
            entity.id,
            entity.name,
            parent,
            subproject_type=_SUBPROJECT_TYPES.get(entity.entity, "")
            if kind == "subproject"
            else "",
            metadata=dict(entity.metadata),
            canceled=entity.canceled,
        )
        if node is not None and entity.canceled:
            self._plan.findings.append(
                Finding(
                    "canceled",
                    node.path,
                    f"Cancelled on {self.tracker.label}; it stays in TM5 until it is hidden here.",
                    entity.id,
                    node.record_id,
                )
            )
        return node

    def _next_key(self) -> str:
        self._serial += 1
        return f"new:{self._serial}"

    def _link_value(
        self, entity: str, tracker_id: str, name: str, data: dict[str, Any], status: str = ""
    ) -> dict[str, Any]:
        value: dict[str, Any] = {"entity": entity, "id": tracker_id, "name": name}
        if data:
            value["data"] = dict(sorted(data.items()))
        if status:
            value["status"] = status
        return value

    def _ensure(
        self,
        kind: str,
        entity: str,
        tracker_id: str,
        raw_name: str,
        parent: _Node | None,
        *,
        subproject_type: str = "",
        metadata: dict[str, Any] | None = None,
        canceled: bool = False,
        status: str = "",
    ) -> _Node | None:
        """Find (by link, then by label) or plan the record mirroring one tracker entity.
        ``status`` is a tracker task's status, remembered on its category's link (the
        publish window shows it)."""
        metadata = metadata or {}
        name = safe_name(raw_name, tracker_id) if entity != "root" else raw_name
        key = (kind, entity, tracker_id)
        self._seen.add(key)
        index = self._index
        label = self.tracker.label
        what = f"{label} {entity.replace('_', ' ')}" if entity != "root" else label

        linked = self._links.get(key)
        if linked is not None:
            record = linked.record
            path = self._path_of(record.id)
            if self._hidden_here(record.id) and linked.hidden:
                if not canceled and index.is_deleted(record.id):
                    self._plan.findings.append(
                        Finding(
                            "back",
                            path,
                            f"Hidden because it was {linked.hidden.get('reason') or 'gone'} on "
                            f"{label}, and it is live there again; restore it to sync it.",
                            tracker_id,
                            record.id,
                        )
                    )
                return None  # hidden on purpose: nothing to say until it is back
            if self._hidden_here(record.id):
                # Only the topmost deleted record says so: one under a deleted or hidden
                # record comes back when that record is restored, so it has nothing to add.
                if index.is_deleted(record.id) and not any(
                    index.is_deleted(rid) for rid in index.lineage(record.id)[1:]
                ):
                    self._plan.findings.append(
                        Finding(
                            "deleted_here",
                            path,
                            f"Deleted in TM5 but still on {label}; restore it to sync it again.",
                            tracker_id,
                            record.id,
                        )
                    )
                return None
            # The logical parent (TM5-171): a record moved with ``Engine.move`` to match the
            # tracker is in sync, and one moved only in TM5 is out of sync.
            parent_here = index.parent_of(record.id)
            if parent is not None and parent.record_id and parent_here != parent.record_id:
                self._plan.findings.append(
                    Finding(
                        "moved",
                        path,
                        f"Under {parent.path or 'the project'} on {label}, elsewhere in TM5; "
                        "TM5 keeps it where it is.",
                        tracker_id,
                        record.id,
                    )
                )
            self._plan_update(linked, name, metadata, path, what, status)
            return _Node(record.id, path, record.id)

        if parent is None:
            return None  # the parent was skipped; that was reported
        path = f"{parent.path}/{name}" if parent.path else name
        group = "category" if kind == "category" else "subproject|task"
        planned = self._planned_names.setdefault((parent.ref, group), set())
        if naming.collision_key(name) in planned:
            # Checked before adopting a sibling too: a second entry with a colliding name
            # would otherwise plan a second link onto the record the first one adopted.
            self._plan.findings.append(
                Finding(
                    "duplicate",
                    path,
                    f"{label} has two entries named {name!r} here; only the first was synced.",
                    tracker_id,
                )
            )
            return None
        if parent.record_id is not None:
            for sibling in index.children(parent.record_id, kind):
                if naming.collision_key(index.label(sibling.id)) != naming.collision_key(name):
                    continue
                other = self._links_by_record().get(sibling.id)
                if other is not None:
                    self._plan.findings.append(
                        Finding(
                            "linked_elsewhere",
                            path,
                            f"The {kind} {index.label(sibling.id)!r} is already linked to another "
                            f"{label} entity; {what} {raw_name!r} was not synced.",
                            tracker_id,
                            sibling.id,
                        )
                    )
                    return None
                change = Change(
                    "link",
                    kind,
                    entity,
                    tracker_id,
                    name,
                    path,
                    f"Link the existing {kind} to {what} {raw_name or tracker_id!r}",
                    self._next_key(),
                    record_id=sibling.id,
                    metadata=self._new_metadata(sibling.id, metadata),
                    link=self._link_value(entity, tracker_id, name, metadata, status),
                )
                self._plan.changes.append(change)
                planned.add(naming.collision_key(name))
                return _Node(sibling.id, path, sibling.id)
            kinds = ("category",) if kind == "category" else ("subproject", "task")
            for sibling in index.children(parent.record_id, include_deleted=True):
                if sibling.kind not in kinds:
                    continue
                taken = naming.collision_key(
                    str(sibling.body.get("name", ""))
                ) == naming.collision_key(name)
                shown = naming.collision_key(index.label(sibling.id)) == naming.collision_key(name)
                if taken or (shown and sibling.kind == kind and not index.is_deleted(sibling.id)):
                    state = "deleted " if index.is_deleted(sibling.id) else ""
                    self._plan.findings.append(
                        Finding(
                            "taken",
                            path,
                            f"{name!r} is taken by the {state}{sibling.kind} "
                            f"{index.label(sibling.id)!r}; {what} {raw_name!r} was not synced. "
                            "Rename or restore that one, then sync again.",
                            tracker_id,
                            sibling.id,
                        )
                    )
                    return None
        planned.add(naming.collision_key(name))
        extra = ""
        if metadata:
            extra = (
                " ("
                + ", ".join(f"{k} {md.format_value(v)}" for k, v in sorted(metadata.items()))
                + ")"
            )
        noun = f"{subproject_type} subproject" if kind == "subproject" else kind
        change = Change(
            "create",
            kind,
            entity,
            tracker_id,
            name,
            path,
            f"New {noun} from {what} {raw_name or tracker_id!r}{extra}"
            if entity != "root"
            else f"New {noun} to hold {label}'s {tracker_id}",
            self._next_key(),
            parent=parent.ref,
            subproject_type=subproject_type,
            metadata=dict(metadata),
            link=self._link_value(entity, tracker_id, name, metadata, status),
        )
        self._plan.changes.append(change)
        return _Node(change.key, path, None)

    def _links_by_record(self) -> dict[str, RecordLink]:
        found = getattr(self, "_by_record", None)
        if found is None:
            found = self._by_record = {link.record.id: link for link in self._links.values()}
        return found

    def _new_metadata(self, record_id: str, metadata: dict[str, Any]) -> dict[str, Any]:
        """Tracker values that differ from what the record sets itself."""
        out = {}
        for key, value in metadata.items():
            own = self._index.value(record_id, md.field_for(key))
            if own is None or md.format_value(own) != md.format_value(value):
                out[key] = value
        return out

    def _plan_update(
        self,
        linked: RecordLink,
        name: str,
        metadata: dict[str, Any],
        path: str,
        what: str,
        status: str = "",
    ) -> None:
        index = self._index
        record = linked.record
        rename_to = ""
        details = []
        if linked.entity != "root" and linked.name != name:
            current = index.label(record.id)
            if naming.collision_key(current) != naming.collision_key(name) or current != name:
                clash = None
                for sibling in index.children(index.parent_of(record.id), record.kind):
                    if sibling.id != record.id and naming.collision_key(
                        index.label(sibling.id)
                    ) == naming.collision_key(name):
                        clash = sibling
                if clash is not None:
                    self._plan.findings.append(
                        Finding(
                            "taken",
                            path,
                            f"Renamed to {name!r} on {self.tracker.label}, but a {record.kind} "
                            f"named {index.label(clash.id)!r} is already here; the label was "
                            "left alone.",
                            linked.id,
                            record.id,
                        )
                    )
                    name = linked.name  # keep the old remembered name so it retries
                else:
                    rename_to = name
                    details.append(
                        f"Renamed on {self.tracker.label}: {current!r} -> {name!r} (the label "
                        "only; folders keep their names)"
                    )
        changed_md = {}
        for key, value in metadata.items():
            if key not in linked.data or md.format_value(linked.data[key]) != md.format_value(
                value
            ):
                own = index.value(record.id, md.field_for(key))
                if own is None or md.format_value(own) != md.format_value(value):
                    changed_md[key] = value
                    before = "unset" if own is None else md.format_value(own)
                    details.append(f"{key} {before} -> {md.format_value(value)}")
        if status and status != linked.status:
            details.append(f"Status on {self.tracker.label} {linked.status or 'unset'} -> {status}")
        new_link = self._link_value(
            linked.entity, linked.id, name, metadata or linked.data, status or linked.status
        )
        old_link = self._link_value(
            linked.entity, linked.id, linked.name, linked.data, linked.status
        )
        if not rename_to and not changed_md and new_link == old_link:
            return
        if not details:
            details.append(f"Remember {what}'s current name and values")
        self._plan.changes.append(
            Change(
                "update",
                record.kind,
                linked.entity,
                linked.id,
                name,
                path,
                "; ".join(details),
                self._next_key(),
                record_id=record.id,
                rename_to=rename_to,
                metadata=changed_md,
                link=new_link,
            )
        )

    def _report_missing(self, snapshot: TrackerSnapshot) -> None:
        on_tracker = {e.id for e in snapshot.entities} | {t.id for t in snapshot.tasks}
        missing: set[str] = set()
        for key, linked in sorted(self._links.items(), key=lambda kv: kv[1].record.id):
            if linked.entity == "root" or key in self._seen or linked.id in on_tracker:
                continue
            if self._hidden_here(linked.record.id):
                continue
            missing.add(linked.record.id)
            if any(rid in missing for rid in self._index.lineage(linked.record.id)[1:]):
                continue  # said once, for the record above it
            what = linked.entity.replace("_", " ")
            self._plan.findings.append(
                Finding(
                    "missing",
                    self._path_of(linked.record.id),
                    f"Gone from {self.tracker.label}: its {self.tracker.label} {what} was deleted "
                    "there. It stays in TM5 with its work.",
                    linked.id,
                    linked.record.id,
                )
            )

    # Applying ---------------------------------------------------------------------------
    def apply(self, plan: SyncPlan, people: Mapping[str, str] | None = None) -> SyncResult:
        """Write a plan through the engine, as the tracker sync service person
        (``SYNC_PRINCIPAL``, the one a tracker-driven project lets change its structure).
        A change that fails is reported and skipped, with everything planned under it.
        ``people`` is :meth:`lookup_people`'s answer when the caller asked the tracker before
        taking its lock; without it the tracker is asked here."""
        with self.engine.acting_as(SYNC_PRINCIPAL):
            return self._apply(plan, people)

    def _apply(self, plan: SyncPlan, people: Mapping[str, str] | None = None) -> SyncResult:
        engine = self.engine
        result = SyncResult(plan, dry_run=False)
        ids: dict[str, str] = {}
        failed_keys: set[str] = set()
        for change in plan.changes:
            if change.op == "define":
                try:
                    st.check_value("categories", change.name, dict(change.metadata), "project")
                    engine.set_setting("categories", change.name, dict(change.metadata))
                except (TikError, ValueError) as exc:
                    result.failed.append(Finding("failed", change.path, str(exc), change.name))
                    continue
                result.applied.append(change)
                continue
            parent = change.parent
            if parent is not None and parent.startswith("new:"):
                if parent in failed_keys or parent not in ids:
                    failed_keys.add(change.key)
                    result.failed.append(
                        Finding(
                            "failed",
                            change.path,
                            "Not created: the record above it failed.",
                            change.tracker_id,
                        )
                    )
                    continue
                parent = ids[parent]
            try:
                record_id = self._apply_one(change, parent)
            except (TikError, ValueError) as exc:
                failed_keys.add(change.key)
                result.failed.append(
                    Finding("failed", change.path, str(exc), change.tracker_id, change.record_id)
                )
                continue
            ids[change.key] = record_id
            result.applied.append(change)
            for key, value in change.metadata.items():
                try:
                    set_metadata(engine, record_id, key, value)
                except (TikError, ValueError) as exc:
                    result.failed.append(
                        Finding(
                            "failed",
                            change.path,
                            f"{key} not set: {exc}",
                            change.tracker_id,
                            record_id,
                        )
                    )
        result.people = self._map_people(people)
        return result

    def people_emails(self) -> list[str]:
        """The emails of the project's live people, each once. It catches the index up first
        (people added on other machines count) and reads it only, so a caller holding the
        project's lock can ask the tracker afterwards without it."""
        self.engine.refresh()
        index = self.engine.index
        emails: dict[str, None] = {}
        for person in index.records("principal"):
            email = str(person.body.get("email") or "").strip()
            if email and not index.is_deleted(person.id):
                emails[email] = None
        return list(emails)

    def lookup_people(self, emails: list[str]) -> dict[str, str] | None:
        """Ask the tracker for each email's person id (``""`` when it has none). It never
        reads the index, so it runs outside the project's lock. A tracker that cannot say
        gives None; one that fails stops there and gives what it found so far."""
        find = getattr(self.tracker, "person_id", None)
        if find is None:
            return None
        found: dict[str, str] = {}
        for email in emails:
            try:
                found[email] = str(find(email) or "")
            except TrackerError:
                break
        return found

    def _map_people(self, found: Mapping[str, str] | None = None) -> int:
        """Match the project's people to tracker people by email: a ``tracker.<name>``
        annotation ``{person_id, email}`` on each principal record, so a post can name who
        published. Returns how many changed. A tracker that cannot say is skipped.

        ``found`` is :meth:`lookup_people`'s answer, asked before the caller took its lock;
        without it the tracker is asked here. Each principal is read again now, so an email
        not looked up (changed or added since) waits for the next sync."""
        if found is None:
            found = self.lookup_people(self.people_emails())
            if found is None:
                return 0
        index = self.engine.index
        changed = 0
        for person in index.records("principal"):
            email = str(person.body.get("email") or "").strip()
            if not email or index.is_deleted(person.id):
                continue
            person_id = found.get(email, "")
            if not person_id:
                continue
            current = index.value(person.id, self.field)
            current = current if isinstance(current, dict) else {}
            if current.get("person_id") == person_id and current.get("email") == email:
                continue
            value = {**current, "person_id": person_id, "email": email}
            try:
                self.engine.annotate(person.id, self.field, value)
            except (TikError, ValueError):
                continue
            changed += 1
        return changed

    def _apply_one(self, change: Change, parent: str | None) -> str:
        engine = self.engine
        if change.op == "create":
            assert parent is not None
            record: Record
            if change.kind == "subproject":
                record = engine.create_subproject(
                    parent, change.name, change.subproject_type or "asset"
                )
            elif change.kind == "task":
                record = engine.create_task(parent, change.name)
            else:
                record = engine.create_category(parent, change.name)
            record_id = record.id
        else:
            assert change.record_id is not None
            record_id = change.record_id
            if change.rename_to:
                engine.rename(record_id, change.rename_to)
        engine.annotate(record_id, self.field, change.link)
        return record_id


def set_metadata(engine: Engine, record_id: str, key: str, value: Any) -> None:
    """Kitsu keeps numbers as numbers or as text (``"24"``); read either by the key's type."""
    if isinstance(value, str):
        engine.set_metadata_text(record_id, key, value)
    else:
        engine.set_metadata(record_id, key, value)
