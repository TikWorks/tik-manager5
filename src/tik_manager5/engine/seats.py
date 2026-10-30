"""What an external seat may see and do: the seat view and ``SeatPolicy`` (decision 0007).

A freelancer never mounts the share. They reach the project through the gateway, which
serves them only this view of it:

- the tasks they are assigned to (live ``assignment`` records naming them), with their
  categories, works, publishes and publish versions;
- of the work versions there, only their own (``body.author``), and only their own
  submissions;
- the inputs those tasks depend on: every publish version listed in the ``inputs`` of a
  work version or publish version under an assigned task (the publish manifests), the
  publishes and publish versions an assignment names in its own ``inputs``, and for each
  input's publish its live and its newest publish version, so a seat can update;
- the names of the records above an assigned task (project, subprojects), so paths
  resolve, and nothing else of them;
- the annotations of everything visible (labels, statuses, the reviewers' notes, metadata,
  submission states), except production tracker links and the relay address.

``SeatPolicy`` is the gateway's policy: a ``GrantPolicy`` whose external principals are
judged by their view. Reading needs the record in the view; ``read_files`` needs it to be a
work version or publish version in the view; writing (``write_work_versions``, ``submit``)
needs it under an assigned task whose assignment lists the capability.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from tik_manager5.core.annotations import is_tracker_field
from tik_manager5.core.records import Record
from tik_manager5.engine.auth import (
    CAPABILITIES,
    GrantPolicy,
    Principal,
    assignment_capabilities,
    live_assignments,
)

if TYPE_CHECKING:
    from tik_manager5.engine.index import IndexPort

__all__ = ["HIDDEN_FIELDS", "SeatView", "SeatPolicy", "seat_view"]

#: Annotation fields a seat never sees: where the studio's relay is, and its tracker links.
HIDDEN_FIELDS = frozenset({"relay"})

_READ = frozenset({"read_meta"})
_FILE_KINDS = ("work_version", "publish_version")


def _hidden(field: object) -> bool:
    return field in HIDDEN_FIELDS or is_tracker_field(field)


@dataclass(frozen=True)
class SeatView:
    """One principal's view of a project. Ids only; the index holds the records."""

    principal_id: str
    assignments: tuple[Record, ...] = ()
    #: task id -> capabilities its assignments give
    tasks: Mapping[str, frozenset[str]] = field(default_factory=dict)
    #: records under an assigned task the seat sees -> the assigned task they are under
    subtree: Mapping[str, str] = field(default_factory=dict)
    #: records above an assigned task: their names only
    context: frozenset[str] = frozenset()
    #: input publish versions and their publishes
    inputs: frozenset[str] = frozenset()
    #: annotations on any of the above (tracker links and the relay left out)
    annotations: frozenset[str] = frozenset()
    #: of ``inputs``, the publish versions (whose files may be read)
    input_versions: frozenset[str] = frozenset()

    def can_read(self, record_id: str) -> bool:
        return (
            record_id in self.subtree
            or record_id in self.context
            or record_id in self.inputs
            or record_id in self.annotations
        )

    def can_read_files(self, record_id: str) -> bool:
        return record_id in self.subtree or record_id in self.input_versions

    def allows(self, capability: str, record_id: str | None) -> bool:
        if record_id is None or capability not in CAPABILITIES:
            return False
        if capability == "read_meta":
            return self.can_read(record_id)
        if capability == "read_files":
            return self.can_read_files(record_id)
        task = self.subtree.get(record_id)
        return task is not None and capability in self.tasks.get(task, frozenset())

    def visible_ids(self) -> set[str]:
        return set(self.subtree) | set(self.context) | set(self.inputs) | set(self.annotations)


def seat_view(index: IndexPort, principal_id: str) -> SeatView:
    """Compute what ``principal_id`` may see (see the module docstring). Reads the index as
    it is; refresh it first."""
    assignments = live_assignments(index, principal_id)
    tasks: dict[str, set[str]] = {}
    explicit_inputs: list[str] = []
    for assignment in assignments:
        caps = assignment_capabilities(assignment)
        tasks.setdefault(assignment.parent_id or "", set()).update(caps)
        explicit_inputs.extend(i for i in assignment.body.get("inputs") or () if isinstance(i, str))

    subtree: dict[str, str] = {}
    consumed: list[str] = []
    for task_id in tasks:
        subtree[task_id] = task_id
        stack = [task_id]
        while stack:
            parent = stack.pop()
            for child in index.children(parent):
                if not _seat_sees(child, principal_id):
                    # Not shown, but what the task's other work versions used is still
                    # what the task depends on.
                    if child.kind == "work_version":
                        consumed.extend(child.body.get("inputs") or ())
                    continue
                subtree[child.id] = task_id
                if child.kind in _FILE_KINDS:
                    consumed.extend(child.body.get("inputs") or ())
                stack.append(child.id)

    context: set[str] = set()
    for task_id in tasks:
        context.update(index.lineage(task_id)[1:])
    context -= set(subtree)

    input_versions: set[str] = set()
    publishes: set[str] = set()
    for ref in list(dict.fromkeys([*explicit_inputs, *consumed])):
        record = index.find(ref) if isinstance(ref, str) else None
        if record is None or index.is_deleted(record.id):
            continue
        if record.kind == "publish_version":
            input_versions.add(record.id)
            publishes.add(record.parent_id or "")
        elif record.kind == "publish":
            publishes.add(record.id)
    for publish_id in publishes:
        newest = index.publish_versions(publish_id)
        if newest:
            input_versions.add(newest[-1].id)
        live = _live(index, publish_id)
        if live is not None:
            input_versions.add(live)
    inputs = (input_versions | publishes) - set(subtree)
    input_versions -= set(subtree)

    visible = set(subtree) | context | inputs
    annotations = {
        record.id
        for record in index.records("annotation")
        if record.parent_id in visible and not _hidden(record.body.get("field"))
    }
    return SeatView(
        principal_id=principal_id,
        assignments=tuple(assignments),
        tasks={task: frozenset(caps) for task, caps in tasks.items()},
        subtree=subtree,
        context=frozenset(context),
        inputs=frozenset(inputs),
        annotations=frozenset(annotations),
        input_versions=frozenset(input_versions),
    )


def _seat_sees(record: Record, principal_id: str) -> bool:
    """Under an assigned task: a seat sees everything but other people's work versions,
    submissions and assignments."""
    if record.kind == "work_version":
        return record.body.get("author") == principal_id
    if record.kind in ("submission", "assignment"):
        return record.body.get("principal_id") == principal_id
    return True


def _live(index: IndexPort, publish_id: str) -> str | None:
    """The publish version ``live/<publish id>`` names, when it is a live one of the publish."""
    from tik_manager5.engine.publishing import live_pointer

    try:
        pointer = index.store.read_pointer(live_pointer(publish_id))
    except Exception:  # noqa: BLE001 - a hint; the newest publish version is shown anyway
        return None
    if pointer is None:
        return None
    record = index.find(pointer.value)
    if record is None or record.parent_id != publish_id or index.is_deleted(record.id):
        return None
    return record.id


class SeatPolicy(GrantPolicy):
    """The gateway's policy. Studio members are judged as by ``GrantPolicy``; external
    principals by their seat view (assignments), and by any ``grant`` record naming them.

    Views are cached per principal until the project gains a record (records are
    write-once, so the count only grows; an ended assignment is a new annotation).
    """

    def __init__(self, source, member_defaults: Iterable[str] = _READ | {"read_files"}):
        super().__init__(source, member_defaults)
        self._views: dict[str, tuple[int, SeatView]] = {}
        self._lock = threading.Lock()
        self._fresh = threading.local()

    @contextmanager
    def fresh(self):
        """Judge against the index as it is inside the block, without re-reading the store
        for every check. The caller has just refreshed the index on this thread and holds
        the lock that keeps other writers out (the gateway's ``host.lock``), so one request
        judges many records against one snapshot. Views still rebuild when the index grows
        (this request's own writes). Other threads are not affected."""
        depth = getattr(self._fresh, "depth", 0)
        self._fresh.depth = depth + 1
        try:
            yield self
        finally:
            self._fresh.depth = depth

    def view(self, principal_id: str) -> SeatView:
        if not getattr(self._fresh, "depth", 0):
            self.index.refresh()
        generation = self.index.count()
        with self._lock:
            cached = self._views.get(principal_id)
        if cached is not None and cached[0] == generation:
            return cached[1]
        view = seat_view(self.index, principal_id)
        with self._lock:
            self._views[principal_id] = (generation, view)
        return view

    def allows(self, principal: Principal, capability: str, target_id: str | None) -> bool:
        if principal.type != "external":
            return super().allows(principal, capability, target_id)
        if capability not in CAPABILITIES or target_id is None:
            return False
        if self.view(principal.id).allows(capability, target_id):
            return True
        chain = set(self.index.lineage(target_id))
        return bool(chain) and self.granted(principal, capability, chain)
