"""Creating project, subproject, task, category, work, principal and grant records; annotations.

Publish records are created by ``tik_manager5.engine.publishing`` on a work's first publish.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

from tik_manager5.core import metadata as md
from tik_manager5.core import settings as st
from tik_manager5.core.annotations import (
    INGEST_STATES,
    INPUT_STATES,
    RESERVED_ANNOTATION_FIELDS,
    REVIEW_STATES,
    TASK_STATUSES,
    input_of,
    tracker_of,
)
from tik_manager5.core.errors import TikError
from tik_manager5.core.ids import is_id
from tik_manager5.core.records import Record
from tik_manager5.engine import naming
from tik_manager5.engine.auth import (
    ASSIGNMENT_CAPABILITIES,
    CAPABILITIES,
    PRINCIPAL_TYPES,
    SYNC_PRINCIPAL,
    Principal,
)
from tik_manager5.engine.context import EngineContext
from tik_manager5.engine.deletion import (
    DELETE_PREFIX,
    delete_action,
    erased,
    impact,
    rename_action,
)
from tik_manager5.engine.errors import (
    BatchRefused,
    InvalidName,
    NameCollision,
    ParentDeleted,
    StructureLocked,
    WrongKind,
)
from tik_manager5.engine.index import (
    ANNOTATION_FIELDS,
    MOVABLE_KINDS,
    is_annotation_field,
    stored_chain,
    stored_parent,
)
from tik_manager5.engine.omit import OMIT_KINDS, OMITTED, REASON_PREFIX
from tik_manager5.relay.client import check_url

__all__ = ["Projects", "STRUCTURE_KINDS", "VERSION_KINDS"]

#: Annotations a tracker-driven project refuses on linked structure, and what to do instead.
_LOCKED_FIELDS = {
    "label": "rename it",
    "deleted": "delete or restore it",
    "subproject_type": "change its type",
    "parent": "move it",
    "category_order": "reorder its categories",
    "task_status": "change its status",
}

#: A bare login a project with no studio assigns (TM5-176), as the OS names it: ``kutlu``,
#: or ``machine\kutlu`` / ``DOMAIN\kutlu`` on Windows. No spaces, ``@``, ``/`` or ``:``.
_LOGIN = re.compile(r"(?:[^\s@/\\:]{1,64}\\)?[^\s@/\\:]{1,64}")

# Children whose names share one directory on disk.
_DIR_SIBLINGS = ("subproject", "task")

#: The project structure a person edits by hand: renamed, deleted and restored by label.
#: Labels are unique among the live siblings of one kind (case-insensitive).
STRUCTURE_KINDS = ("subproject", "task", "category")

#: Numbered records under a work. Deleted and restored by annotation; files never move.
VERSION_KINDS = ("work_version", "publish_version")
#: Settings sections that say who may change what: changing them needs manage_access.
ACCESS_SECTIONS = ("access", "roles")


#: Annotation fields only a person (a ``principal`` record) has (decision 0013).
_PERSON_FIELDS = ("login", "email", "initials", "aliases", "restricted")

#: How the structure lock names a tracker.
_TRACKER_LABELS = {"kitsu": "Kitsu", "flow": "Flow", "ftrack": "ftrack"}


class Projects:
    def __init__(self, ctx: EngineContext):
        self.ctx = ctx
        #: Set while an owner overrides a tracker's structure lock (``Engine.override_lock``).
        self.lock_override: str | None = None

    # The tracker structure lock (TM5-145) ---------------------------------------------
    def structure_owner(self, record_id: str) -> str | None:
        """The tracker whose project link drives this project's structure
        (``drives_structure``), or None."""
        index = self.ctx.index
        lineage = index.lineage(record_id) if index.find(record_id) is not None else []
        project_id = lineage[-1] if lineage else None
        if project_id is None:
            return None
        for field in index.annotated_fields(project_id, "tracker."):
            value = index.value(project_id, field)
            if isinstance(value, dict) and value.get("drives_structure"):
                return tracker_of(field)
        return None

    def _linked_to(self, record_id: str, tracker: str) -> dict[str, Any] | None:
        value = self.ctx.index.value(record_id, f"tracker.{tracker}")
        if isinstance(value, dict) and value.get("id") and value.get("entity"):
            return value
        return None

    def _check_lock(
        self,
        principal: Principal,
        record_id: str,
        what: str,
        *,
        linked_only: bool = True,
        metadata_key: str | None = None,
    ) -> None:
        """Refuse a structure change the project's tracker owns. ``linked_only``: only a
        record linked to the tracker is locked (a rename, delete, restore, type or synced
        metadata value); otherwise the change is refused anywhere under the project (a new
        subproject or task)."""
        if principal.type == "service" and principal.id == SYNC_PRINCIPAL.id:
            return
        if self.lock_override is not None:
            return
        tracker = self.structure_owner(record_id)
        if tracker is None:
            return
        if linked_only:
            link = self._linked_to(record_id, tracker)
            if link is None:
                return  # made here (an override): not the tracker's
            if metadata_key is not None and metadata_key not in (link.get("data") or {}):
                return
        label = _TRACKER_LABELS.get(tracker, tracker)
        where = self._path(record_id)
        raise StructureLocked(
            f"{where} is managed by {label}: {what} there, then sync with {label}.",
            tracker,
        )

    def _path(self, record_id: str) -> str:
        index = self.ctx.index
        record = index.get(record_id)
        if record.kind == "project":
            return "This project's structure"
        names = [index.label(r.id) for r in index.ancestors(record_id) if r.kind != "project"]
        return "/".join([*reversed(names), index.label(record_id)])

    # Helpers ---------------------------------------------------------------
    def _parent(self, parent_id: str, allowed: Iterable[str]) -> Record:
        parent = self.ctx.get(parent_id)
        allowed = tuple(allowed)
        if parent.kind not in allowed:
            raise WrongKind(f"a {parent.kind} cannot be the parent here; expected {allowed}")
        return parent

    def _check_collision(self, name: str, siblings: Iterable[Record]) -> None:
        naming.sanitize_component(name)  # raises InvalidName early
        # Deleted siblings still own their folders on disk, so they count; one deleted
        # permanently (purged, nothing left over) owns nothing any more.
        siblings = [s for s in siblings if not erased(self.ctx.index, s.id)]
        hit = naming.find_collision(name, [s.body.get("name", "") for s in siblings])
        if hit is not None:
            owner = next(s for s in siblings if s.body.get("name", "") == hit)
            if self.ctx.index.is_deleted(owner.id):
                message = (
                    f"{name!r} is taken by the deleted {owner.kind} {hit!r}, whose folder is "
                    "still on disk: restore it, delete it permanently to free the name, or pick "
                    "another name"
                )
            else:
                message = f"{name!r} is taken: the {owner.kind} {hit!r} uses that folder on disk"
            raise NameCollision(name, hit, owner.id, message)

    def _check_label(
        self, parent_id: str | None, kind: str, label: str, exclude_id: str | None = None
    ) -> None:
        """Refuse ``label`` when a live sibling of the same kind shows the same label."""
        key = naming.collision_key(label)
        for sibling in self.ctx.index.children(parent_id, kind):
            if sibling.id == exclude_id:
                continue
            shown = self.ctx.index.label(sibling.id)
            try:
                clash = naming.collision_key(shown) == key
            except InvalidName:
                continue
            if clash:
                raise NameCollision(
                    label,
                    shown,
                    sibling.id,
                    f"there is already a {kind} named {shown!r} here",
                )

    def _siblings(self, parent_id: str, kinds: Iterable[str]) -> list[Record]:
        kinds = tuple(kinds)
        return [
            # Folders on disk: what was created here, moved away or not (TM5-171).
            r
            for r in self.ctx.index.folder_children(parent_id)
            if r.kind in kinds
        ]

    @staticmethod
    def _require_text(value: Any, what: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise InvalidName(f"{what} must be a non-empty string")
        return value

    # Hierarchy -------------------------------------------------------------
    def create_project(
        self,
        principal: Principal,
        name: str,
        settings: Mapping[str, Any] | None = None,
        *,
        id: str | None = None,  # noqa: A002 - the record's id, as Record.new names it
    ) -> Record:
        self.ctx.authorize(principal, "create_project", None)
        self._require_text(name, "project name")
        body = {"name": name, "settings": dict(settings or {})}
        return self.ctx.write(Record.new("project", None, principal.id, body, id=id))

    def create_subproject(
        self, principal: Principal, parent_id: str, name: str, subproject_type: str
    ) -> Record:
        self.ctx.authorize(principal, "create_subproject", parent_id)
        self._parent(parent_id, ("project", "subproject"))
        self._check_lock(principal, parent_id, "add subprojects", linked_only=False)
        naming.check_name(name, "subproject name")
        _check_type(subproject_type)
        self._check_collision(name, self._siblings(parent_id, _DIR_SIBLINGS))
        self._check_label(parent_id, "subproject", name)
        body = {"name": name, "subproject_type": subproject_type}
        return self.ctx.write(Record.new("subproject", parent_id, principal.id, body))

    def create_task(
        self,
        principal: Principal,
        parent_id: str,
        name: str,
        categories: Iterable[str] = (),
    ) -> Record:
        """Create a task and, as TM4 does, its first categories (``Model``, ``Rig``...)."""
        categories = self._check_task(principal, parent_id, name, categories)
        return self._write_task(principal, parent_id, name, categories)

    def create_tasks(
        self,
        principal: Principal,
        parent_ids: Iterable[str],
        name: str,
        categories: Iterable[str] = (),
    ) -> list[Record]:
        """The same task (name and categories) under each of ``parent_ids``: TM4's New
        Task (Multiple Selection). Every parent is checked before anything is written, so
        a name taken under one of them refuses the whole batch (``BatchRefused`` lists
        each parent's problem) instead of stopping halfway as TM4 did."""
        parent_ids = list(dict.fromkeys(parent_ids))
        if not parent_ids:
            raise InvalidName("pick at least one subproject for the task")
        categories = list(categories)
        problems: list[tuple[str, str]] = []
        checked: list[str] = []
        for parent_id in parent_ids:
            try:
                checked = self._check_task(principal, parent_id, name, categories)
            except (TikError, ValueError) as exc:
                problems.append((parent_id, str(exc)))
        if problems:
            raise BatchRefused(problems)
        return [self._write_task(principal, p, name, checked) for p in parent_ids]

    def _check_task(
        self, principal: Principal, parent_id: str, name: str, categories: Iterable[str]
    ) -> list[str]:
        """Everything ``create_task`` refuses, checked without writing; the categories."""
        self.ctx.authorize(principal, "create_task", parent_id)
        self._parent(parent_id, ("project", "subproject"))
        self._check_lock(principal, parent_id, "add tasks", linked_only=False)
        naming.check_name(name, "task name")
        categories = list(categories)
        for category in categories:
            naming.check_name(category, "category name")
        for i, category in enumerate(categories):
            hit = naming.find_collision(category, categories[:i])
            if hit is not None:
                raise NameCollision(
                    category, hit, None, f"category {category!r} is listed twice ({hit!r})"
                )
        self._check_collision(name, self._siblings(parent_id, _DIR_SIBLINGS))
        self._check_label(parent_id, "task", name)
        return categories

    def _write_task(
        self, principal: Principal, parent_id: str, name: str, categories: list[str]
    ) -> Record:
        body = {"name": name}
        task = self.ctx.write(Record.new("task", parent_id, principal.id, body))
        for category in categories:
            self.create_category(principal, task.id, category)
        return task

    def create_category(self, principal: Principal, task_id: str, name: str) -> Record:
        self.ctx.authorize(principal, "create_category", task_id)
        self._parent(task_id, ("task",))
        self._check_lock(principal, task_id, "add its tasks")
        naming.check_name(name, "category name")
        self._check_collision(name, self._siblings(task_id, ("category",)))
        self._check_label(task_id, "category", name)
        body = {"name": name}
        return self.ctx.write(Record.new("category", task_id, principal.id, body))

    def create_work(self, principal: Principal, category_id: str, name: str, dcc: str) -> Record:
        """Create a work named as TM4 names it: ``<task>_<category>_<name>``.

        ``name`` is what the artist typed (it may be empty); the record keeps the
        constructed name, which is also the work's folder and file name on disk.
        """
        self.ctx.authorize(principal, "create_work", category_id)
        category = self._parent(category_id, ("category",))
        self._require_text(dcc, "dcc")
        if not isinstance(name, str):
            raise InvalidName("work name must be a string")
        _subprojects, task_name, category_name = self.ctx.category_path_names(category)
        full_name = naming.construct_work_name(task_name, category_name, name.strip())
        naming.sanitize_component(dcc)
        naming.work_dir_component(full_name)
        dcc_key = naming.collision_key(dcc)
        same_dcc = [
            w
            for w in self._siblings(category_id, ("work",))
            if naming.collision_key(w.body.get("dcc", "_")) == dcc_key
        ]
        self._check_collision(full_name, same_dcc)
        body = {"name": full_name, "dcc": dcc}
        return self.ctx.write(Record.new("work", category_id, principal.id, body))

    # Access control records ------------------------------------------------
    def create_principal(
        self,
        principal: Principal,
        project_id: str,
        name: str,
        principal_type: str = "user",
        email: str = "",
    ) -> Record:
        self.ctx.authorize(principal, "create_principal", project_id)
        self._parent(project_id, ("project",))
        if principal_type not in PRINCIPAL_TYPES:
            raise ValueError(f"principal_type must be one of {sorted(PRINCIPAL_TYPES)}")
        body = {"name": name, "principal_type": principal_type, "email": email}
        return self.ctx.write(Record.new("principal", project_id, principal.id, body))

    def create_assignment(
        self,
        principal: Principal,
        task_id: str,
        principal_id: str,
        capabilities: Iterable[str] | None = None,
        inputs: Iterable[str] = (),
    ) -> Record:
        """Assign ``principal_id`` to a task. The assignment derives its grant on the task
        (``capabilities``, by default ``ASSIGNMENT_CAPABILITIES``); ``inputs`` are publishes
        or publish versions outside the task the assignee may read too (decision 0007).

        End it with a ``deleted`` annotation on the assignment.
        """
        self.ctx.authorize(principal, "create_assignment", task_id)
        self.ctx.index.refresh()
        task = self._parent(task_id, ("task",))
        self._check_lock(principal, task.id, "assign people")
        self._check_assignee(task.id, principal_id)
        caps = sorted(set(ASSIGNMENT_CAPABILITIES if capabilities is None else capabilities))
        unknown = set(caps) - CAPABILITIES
        if unknown:
            raise ValueError(f"unknown capabilities {sorted(unknown)}")
        refs = list(dict.fromkeys(inputs))
        for ref in refs:
            found = self.ctx.index.find(ref)
            if found is None or found.kind not in ("publish", "publish_version"):
                raise WrongKind(f"input {ref} is not a publish or publish version")
        body = {
            "principal_id": principal_id,
            "task_id": task.id,
            "capabilities": caps,
            "inputs": refs,
        }
        return self.ctx.write(Record.new("assignment", task.id, principal.id, body))

    def _check_assignee(self, task_id: str, principal_id: str) -> None:
        """Refuse ``principal_id`` unless it is a principal of the task's project, a live
        studio person or (with no studio) a login."""
        lineage = self.ctx.index.lineage(task_id)
        assignee = self.ctx.index.find(principal_id)
        if assignee is None or assignee.kind != "principal" or assignee.parent_id != lineage[-1]:
            if not self._studio_person(principal_id) and not self._login_here(principal_id):
                raise WrongKind(f"{principal_id} is not a principal of this project")

    def _assigned(self, principal: Principal, task_id: str) -> bool:
        """``principal`` has a live assignment to the task."""
        index = self.ctx.index
        for record in index.records("assignment"):
            if record.parent_id != task_id or index.is_deleted(record.id):
                continue
            if principal.is_me(record.body.get("principal_id")):
                return True
        return False

    def _login_here(self, principal_id: str) -> bool:
        """A project with no studio names people by their login (records' ``created_by``):
        any login can be assigned there, as anyone can work there (TM5-176)."""
        studio = self.ctx.studio() if callable(getattr(self.ctx, "studio", None)) else None
        if studio is not None:
            return False
        text = str(principal_id or "")
        return bool(_LOGIN.fullmatch(text)) and not is_id(text)  # a record id is no login

    def _studio_person(self, principal_id: str) -> bool:
        """``principal_id`` is a live person of the studio this project is bound to (studio
        people are assigned like the project's own principals, decision 0013)."""
        studio = self.ctx.studio() if callable(getattr(self.ctx, "studio", None)) else None
        if studio is None:
            return False
        from tik_manager5.engine.people import People

        person = People(studio).find(principal_id)
        return person is not None and person.active

    # Annotations -----------------------------------------------------------
    def annotate(
        self,
        principal: Principal,
        target_id: str,
        field: str,
        value: Any,
        *,
        reserved: bool = False,
        action: str | None = None,
    ) -> Record:
        """Write one annotation. It supersedes what this index sees for (target, field).

        The index is refreshed first so the writer sees the latest state; ``body.supersedes``
        lists every actor's latest annotation of the field (schema.md "Annotations").
        Notes are a log and supersede nothing. Reserved fields (``ingest``) are written only
        by their own module (``tik_manager5.inbox``), which passes ``reserved=True``.
        ``action`` replaces the one the field needs (omitting your own work, ``omit``).
        """
        if (field in RESERVED_ANNOTATION_FIELDS or input_of(field)) and not reserved:
            raise ValueError(f"{field} is written by its own commands, not as an annotation")
        if not is_annotation_field(field):
            raise ValueError(
                f"field must be one of {sorted(ANNOTATION_FIELDS)}, metadata.<key>, "
                "tracker.<name> or setting.<section>.<key>"
            )
        metadata_key = md.key_of(field)
        tracker = tracker_of(field)
        setting = st.split_field(field)
        self.ctx.index.refresh()
        target = self.ctx.index.find(target_id) if tracker is not None else None
        if metadata_key is not None:
            action = "annotate.metadata"
        elif setting is not None:
            # Who may change what is access, not a setting.
            action = "annotate.access" if setting[0] in ACCESS_SECTIONS else "annotate.setting"
        elif input_of(field) is not None:
            # An ingest into a work version (TM5-175): whoever may save its next version.
            action = "annotate.input"
        elif tracker is not None:
            # Linking structure configures the project; recording what a publish posted to
            # the tracker is part of publishing.
            publish_kinds = ("publish", "publish_version")
            published = target is not None and target.kind in publish_kinds
            action = "annotate.tracker_publish" if published else "annotate.tracker"
        elif action is None:
            action = self._owner_action(principal, target_id, field, value) or f"annotate.{field}"
        self.ctx.authorize(principal, action, target_id)
        target = self.ctx.get(target_id)
        if target.kind == "annotation":
            raise WrongKind("annotations cannot be annotated")
        if target.kind in STRUCTURE_KINDS:
            if field in _LOCKED_FIELDS:
                self._check_lock(principal, target_id, _LOCKED_FIELDS[field])
            elif metadata_key is not None:
                self._check_lock(
                    principal,
                    target_id,
                    f"change {metadata_key}",
                    metadata_key=metadata_key,
                )
        if tracker is not None:
            value = _check_tracker_value(field, value)
        elif input_of(field) is not None:
            if target.kind != "work_version":
                raise WrongKind(
                    f"an ingest goes into a work version; {target_id} is a {target.kind}"
                )
            value = _check_input_value(value)
        elif setting is not None:
            if target.kind not in ("project", "studio"):
                raise WrongKind(
                    f"settings are set on the project or the studio; {target_id} is a {target.kind}"
                )
            # null unsets it there (it inherits again); a value is checked against its
            # declaration, for the scope the target is.
            if value is not None:
                value = st.check_value(*setting, value, target.kind)
        elif metadata_key is not None:
            if target.kind not in md.METADATA_KINDS:
                raise WrongKind(
                    f"metadata is set on a project, subproject or task; {target_id} is a "
                    f"{target.kind}"
                )
            # null unsets the key here (the record inherits again); anything else is checked
            # against the project's definitions (TM4's metadata types).
            if value is not None:
                value = md.check_value(metadata_key, value, self.definitions(target_id))
        else:
            value = _validate_value(field, value)
        if field == "subproject_type" and target.kind != "subproject":
            raise WrongKind(f"only a subproject has a type; {target_id} is a {target.kind}")
        if field == "studio" and target.kind != "project":
            raise WrongKind(
                f"a studio binding is set on the project; {target_id} is a {target.kind}"
            )
        if field in _PERSON_FIELDS and target.kind != "principal":
            raise WrongKind(f"{field} is set on a person; {target_id} is a {target.kind}")
        if field == "tm4_commons" and target.kind != "studio":
            raise WrongKind(f"tm4_commons is set on a studio; {target_id} is a {target.kind}")
        if field in ("promoted", "live_set") and target.kind != "publish":
            raise WrongKind(f"{field} is set on a publish; {target_id} is a {target.kind}")
        if field == "acknowledged" and target.kind != "grant":
            raise WrongKind(f"only a recovered owner grant is acknowledged; {target_id} is not")
        if field == "released" and target.kind != "studio_project":
            raise WrongKind(
                f"only a studio's accepted project is released; {target_id} is a {target.kind}"
            )
        if field == "relay" and target.kind != "project":
            raise WrongKind(f"a relay is set on the project; {target_id} is a {target.kind}")
        if field == "task_status" and target.kind != "task":
            raise WrongKind(f"only a task has a status; {target_id} is a {target.kind}")
        if field == "thumbnail" and target.kind not in VERSION_KINDS:
            raise WrongKind(f"only a version has a thumbnail; {target_id} is a {target.kind}")
        if field == "preview" and target.kind not in VERSION_KINDS:
            raise WrongKind(f"only a version has previews; {target_id} is a {target.kind}")
        if field == "review" and target.kind not in VERSION_KINDS:
            raise WrongKind(f"only a version is reviewed; {target_id} is a {target.kind}")
        if field == "resolved" and target.kind != "review_note":
            raise WrongKind(f"only a review note is resolved; {target_id} is a {target.kind}")
        if field in ("storage", "sync_request") and target.kind not in VERSION_KINDS:
            raise WrongKind(f"only a version has a {field}; {target_id} is a {target.kind}")
        if field == "checks" and target.kind != "work_version":
            raise WrongKind(f"only a work version has quick checks; {target_id} is a {target.kind}")
        if field == "hooks" and target.kind not in ("work_version", "publish_version"):
            raise WrongKind(f"only a version has hooks; {target_id} is a {target.kind}")
        if field == "scene_sha256" and target.kind != "work_version":
            raise WrongKind(f"only a work version has a scene hash; {target_id} is a {target.kind}")
        if field == "ingest" and target.kind != "submission":
            raise WrongKind(
                f"only a submission has an ingest state; {target_id} is a {target.kind}"
            )
        if field == "deleted" and value is False:
            self._check_not_purged(target)
        if field == "parent":
            value = self._check_move(principal, target, value)
        if field == "category_order":
            value = self._check_category_order(target, value)
        # The editing rules hold for every client, annotations.set included.
        if target.kind in STRUCTURE_KINDS or target.kind == "work":
            if field == "label":
                naming.check_name(value, f"{target.kind} name")
                self._check_sibling_label(target, value)
            elif field == "deleted" and value is False:
                self._check_restore(target)
        elif field == "deleted" and value is False:
            self._check_ancestors(target)  # work versions, publishes, publish versions
        body: dict[str, Any] = {"field": field, "value": value}
        # Latest change wins: the edit supersedes what its writer saw (schema.md,
        # Annotations). Notes stay a log either way; this only picks the text to show.
        seen = self.ctx.index.latest_per_actor(target_id, field)
        body["supersedes"] = sorted(r.id for r in seen)
        return self.ctx.write(Record.new("annotation", target_id, principal.id, body))

    def definitions(self, record_id: str) -> dict[str, md.MetadataDefinition]:
        """The metadata definitions of the project ``record_id`` is in: TM4's defaults, any
        imported from TM4 (``project_metadata.json``, commons ``metadata.json``), then the
        studio's and the project's ``metadata`` settings (decision 0011)."""
        from tik_manager5.engine.settings import metadata_definitions

        lineage = self.ctx.index.lineage(record_id)
        root = self.ctx.index.find(lineage[-1]) if lineage else None
        is_project = root is not None and root.kind == "project"
        settings = root.body.get("settings") if is_project else {}
        base = md.definitions_from_tm4(settings)
        project_values: dict[str, Any] = {}
        if is_project:
            prefix = f"{st.FIELD_PREFIX}metadata."
            for field_name in self.ctx.index.annotated_fields(root.id, prefix):
                value = self.ctx.index.value(root.id, field_name)
                if value is not None:
                    project_values[field_name[len(prefix) :]] = value
        try:
            studio = self.ctx.studio()
            studio_values = studio.values("metadata") if studio is not None else {}
        except OSError:
            studio_values = {}
        return metadata_definitions(project_values, studio_values, base)

    def _check_sibling_label(self, target: Record, label: str) -> None:
        if target.kind != "work":
            parent_id = self.ctx.index.parent_of(target.id)
            self._check_label(parent_id, target.kind, label, exclude_id=target.id)
            return
        # Works of different DCCs live in different folders: only one DCC's works clash.
        dcc = naming.collision_key(target.body.get("dcc", "") or "_")
        key = naming.collision_key(label)
        for sibling in self.ctx.index.children(target.parent_id, "work"):
            if sibling.id == target.id:
                continue
            if naming.collision_key(sibling.body.get("dcc", "") or "_") != dcc:
                continue
            shown = self.ctx.index.label(sibling.id)
            try:
                clash = naming.collision_key(shown) == key
            except InvalidName:
                continue
            if clash:
                raise NameCollision(
                    label,
                    shown,
                    sibling.id,
                    f"there is already a {target.body.get('dcc', '')} work named {shown!r} here",
                )

    # Moving and reordering (TM5-171) -------------------------------------------------
    def _check_move(self, principal: Principal, target: Record, value: Any) -> str | None:
        """Everything a ``parent`` annotation must satisfy, from any client: a subproject
        or task, into a live project or subproject of the same project, never into itself
        or below itself, and no live sibling there showing the same label. Moving back
        to where it was created writes null (no move)."""
        if target.kind not in MOVABLE_KINDS:
            raise WrongKind(f"only a subproject or a task moves; {target.id} is a {target.kind}")
        index = self.ctx.index
        if value is None:
            value = target.parent_id
        if not isinstance(value, str) or not value:
            raise ValueError("parent must be the id of a project or subproject")
        parent = self._parent(value, ("project", "subproject"))
        # A move that sits back under its created parent because it looped with a move
        # made on another machine can still be written over (that settles the loop).
        if value == index.parent_of(target.id) == stored_parent(index, target):
            raise ValueError(f"it is already under {index.label(value)!r}")
        above = index.lineage(parent.id)
        if target.id in above:
            raise ValueError("a subproject cannot move into itself or below itself")
        if target.id in stored_chain(index, parent.id):
            raise ValueError(
                f"{index.label(parent.id)!r} was moved below it on another machine: move "
                f"{index.label(parent.id)!r} somewhere else first"
            )
        if above[-1:] != index.lineage(target.id)[-1:]:
            raise ValueError("it can only move within its own project")
        for record_id in above:
            if index.is_deleted(record_id):
                raise ParentDeleted(
                    f"the {index.get(record_id).kind} {index.label(record_id)!r} is deleted: "
                    "restore it first"
                )
        self.ctx.authorize(principal, f"create_{target.kind}", parent.id)
        self._check_lock(principal, parent.id, f"move {target.kind}s here", linked_only=False)
        self._check_label(parent.id, target.kind, index.label(target.id), exclude_id=target.id)
        return None if value == target.parent_id else value

    def _check_category_order(self, target: Record, value: Any) -> list[str]:
        """A task's categories, every id once, in the new order."""
        if target.kind != "task":
            raise WrongKind(f"only a task orders its categories; {target.id} is a {target.kind}")
        if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) for v in value):
            raise ValueError("category_order must be a list of category ids")
        if len(set(value)) != len(value):
            raise ValueError("category_order names a category twice")
        mine = {c.id for c in self.ctx.index.children(target.id, "category", include_deleted=True)}
        stray = [v for v in value if v not in mine]
        if stray:
            raise ValueError(f"{stray[0]} is not a category of this task")
        return list(value)

    def move(self, principal: Principal, target_id: str, parent_id: str) -> Record:
        """Move a subproject or task under another project or subproject: a ``parent``
        annotation (latest change wins; conflicts show). No file moves: new work versions
        keep writing to the folders it was created in."""
        return self.annotate(principal, target_id, "parent", parent_id)

    def order_categories(
        self, principal: Principal, task_id: str, category_ids: Iterable[str]
    ) -> Record:
        """Show a task's categories in this order (TM4 shows them in a fixed order)."""
        return self.annotate(principal, task_id, "category_order", list(category_ids))

    def _check_ancestors(self, target: Record) -> None:
        index = self.ctx.index
        for ancestor_id in index.lineage(target.id)[1:]:
            if index.is_deleted(ancestor_id):
                ancestor = index.get(ancestor_id)
                raise ParentDeleted(
                    f"the {ancestor.kind} {index.label(ancestor_id)!r} above it is deleted: "
                    "restore that first"
                )

    def _check_restore(self, target: Record) -> None:
        self._check_ancestors(target)
        label = self.ctx.index.label(target.id)
        try:
            self._check_sibling_label(target, label)
        except NameCollision as exc:
            raise NameCollision(
                exc.name,
                exc.existing,
                exc.existing_id,
                f"a live {target.kind} is already named {exc.existing!r}: rename one of them "
                "before restoring",
            ) from None

    def _structure(self, target_id: str) -> Record:
        target = self.ctx.get(target_id)
        if target.kind not in STRUCTURE_KINDS:
            raise WrongKind(
                f"{target_id} is a {target.kind}; expected a subproject, task or category"
            )
        return target

    def _owner_action(
        self, principal: Principal, target_id: str, field: str, value: Any
    ) -> str | None:
        """TM4's owner rules for a plain annotation: deleting, restoring and renaming
        your own work, editing your own notes (``tik_manager5.engine.deletion``); moving
        a task you are assigned to along, short of done (TM5-176); resolving the review
        notes on your own version and deleting one you wrote, both also open to whoever
        holds ``review`` (TM5-200)."""
        if field not in ("deleted", "label", "note", "task_status", "resolved"):
            return None
        target = self.ctx.index.find(target_id)
        if target is None:
            return None
        if field == "task_status":
            # The lead (``assign``) marks a task done or reopens it; its people move it
            # between not started, in progress, review and retake.
            current = self.ctx.index.value(target_id, "task_status")
            if target.kind != "task" or "done" in (value, current):
                return None
            return "task_status_own" if self._assigned(principal, target_id) else None
        if field == "deleted":
            if target.kind in ("grant", "principal"):
                return "create_grant"
            if target.kind == "assignment":
                return "create_assignment"
            if target.kind == "review_note" and principal.is_me(target.created_by):
                if self._reviews(principal, target_id):
                    return "review_note_delete_reviewer"
                return "review_note_delete_own"
            return delete_action(self.ctx.index, principal, target, restoring=value is not True)
        if field == "label":
            return rename_action(principal, target)
        if field == "resolved":
            if self._reviews(principal, target_id):
                return None
            return "resolved_own" if self._on_my_version(principal, target) else None
        author = target.body.get("author") or target.created_by
        if target.kind in VERSION_KINDS and principal.is_me(author):
            return "note_own"
        return None

    def _reviews(self, principal: Principal, target_id: str) -> bool:
        return self.ctx.policy.allows(principal, "review", target_id)

    def _on_my_version(self, principal: Principal, note: Record) -> bool:
        """``note`` is a review note on a version ``principal`` made (TM5-200)."""
        if note.kind != "review_note":
            return False
        review = self.ctx.index.find(note.parent_id or "")
        version = self.ctx.index.find(review.parent_id or "") if review is not None else None
        return version is not None and principal.is_me(
            version.body.get("author") or version.created_by
        )

    def rename(self, principal: Principal, target_id: str, label: str) -> Record:
        """Change the display label. Files on disk keep the name the record was created with."""
        return self.annotate(principal, target_id, "label", label)

    def delete(self, principal: Principal, target_id: str, reason: str = "") -> Record:
        """Tombstone a record. It and everything under it are hidden; no file is touched.
        ``reason`` is kept as a note ("Deleted: ...", TM5-148)."""
        target = self.ctx.get(target_id)
        action = delete_action(self.ctx.index, principal, target)
        if not isinstance(reason, str):
            raise ValueError("the reason must be a string")
        record = self.annotate(principal, target_id, "deleted", True, action=action)
        if reason.strip():
            self.annotate(
                principal,
                target_id,
                "note",
                DELETE_PREFIX + reason.strip(),
                action=action or "annotate.deleted",
            )
        return record

    def revive(self, principal: Principal, target_id: str) -> Record:
        target = self.ctx.get(target_id)
        action = delete_action(self.ctx.index, principal, target, restoring=True)
        return self.annotate(principal, target_id, "deleted", False, action=action)

    def _check_not_purged(self, target: Record) -> None:
        index = self.ctx.index
        for record_id in index.lineage(target.id):
            purged = index.value(record_id, "purged")
            if isinstance(purged, dict):
                when = str(purged.get("at") or "")[:10]
                what = "its files were" if record_id == target.id else "the files under it were"
                raise ValueError(
                    f"{what} purged from disk by {purged.get('by') or '?'} on {when}: "
                    "it cannot come back"
                )

    def restore_with_parents(self, principal: Principal, target_id: str) -> Record:
        """TM4's Resurrect: restore the deleted records above ``target_id``, top down, then
        it. Every name is checked first, so a clash writes nothing. Returns the target's
        annotation (or its current state's record when it was not deleted itself)."""
        index = self.ctx.index
        index.refresh()
        target = self.ctx.get(target_id)
        chain = [index.get(i) for i in reversed(index.lineage(target_id)) if index.is_deleted(i)]
        if not chain:
            raise ValueError(f"{target.kind} {index.label(target_id)!r} is not deleted")
        for record in chain:
            self._check_not_purged(record)
            if record.kind in STRUCTURE_KINDS or record.kind == "work":
                try:
                    self._check_sibling_label(record, index.label(record.id))
                except NameCollision as exc:
                    raise NameCollision(
                        exc.name,
                        exc.existing,
                        exc.existing_id,
                        f"a live {record.kind} is already named {exc.existing!r}: rename "
                        "one of them before restoring",
                    ) from None
        last = None
        for record in chain:
            last = self.revive(principal, record.id)
        return last

    def delete_impact(self, principal: Principal, target_id: str) -> dict[str, int]:
        self.ctx.authorize(principal, "read", target_id)
        return impact(self.ctx.index, target_id)

    def rename_structure(self, principal: Principal, target_id: str, label: str) -> Record:
        """Rename a subproject, task or category (label only; folders keep their names)."""
        self._structure(target_id)
        return self.rename(principal, target_id, label)

    def delete_structure(self, principal: Principal, target_id: str, reason: str = "") -> Record:
        """Delete a subproject, task or category: an annotation, never a file operation."""
        self._structure(target_id)
        return self.delete(principal, target_id, reason)

    def restore_structure(
        self, principal: Principal, target_id: str, with_parents: bool = False
    ) -> Record:
        """Undo a delete. Refused under a deleted parent (unless ``with_parents``) or when a
        live sibling took the label."""
        self._structure(target_id)
        if with_parents:
            return self.restore_with_parents(principal, target_id)
        return self.revive(principal, target_id)

    # Works, work versions and publish versions -----------------------------
    def _of_kind(self, target_id: str, kinds: tuple[str, ...]) -> Record:
        target = self.ctx.get(target_id)
        if target.kind not in kinds:
            raise WrongKind(f"{target_id} is a {target.kind}; expected a {' or '.join(kinds)}")
        return target

    def rename_work(self, principal: Principal, work_id: str, label: str) -> Record:
        """Rename a work: a label annotation. Its folder and files keep the constructed
        name (``<task>_<category>_<name>``) it was created with."""
        self._of_kind(work_id, ("work",))
        return self.rename(principal, work_id, label)

    def delete_work(self, principal: Principal, work_id: str, reason: str = "") -> Record:
        """Delete a work: it, its work versions and its publish leave listings. No file is
        touched."""
        self._of_kind(work_id, ("work",))
        return self.delete(principal, work_id, reason)

    def restore_work(
        self, principal: Principal, work_id: str, with_parents: bool = False
    ) -> Record:
        self._of_kind(work_id, ("work",))
        if with_parents:
            return self.restore_with_parents(principal, work_id)
        return self.revive(principal, work_id)

    def delete_version(self, principal: Principal, record_id: str, reason: str = "") -> Record:
        """Delete a work version or publish version (an annotation; its files stay)."""
        self._of_kind(record_id, VERSION_KINDS)
        return self.delete(principal, record_id, reason)

    def restore_version(
        self, principal: Principal, record_id: str, with_parents: bool = False
    ) -> Record:
        """Undo a delete. Refused while the work (or anything above it) is deleted, unless
        ``with_parents``."""
        self._of_kind(record_id, VERSION_KINDS)
        if with_parents:
            return self.restore_with_parents(principal, record_id)
        return self.revive(principal, record_id)

    # Omit and revive (TM5-147) ---------------------------------------------
    def _omit_action(self, principal: Principal, target: Record) -> str:
        """``omit_own`` for a work (or its publish) the principal made; a lead's otherwise."""
        work = target
        if target.kind == "publish":
            work = self.ctx.index.find(target.parent_id or "") or target
        mine = principal.is_me(target.created_by) or principal.is_me(work.created_by)
        return "omit_own" if target.kind != "task" and mine else "annotate.status"

    def omit(self, principal: Principal, target_id: str, reason: str = "") -> Record:
        """Omit a task, work or publish: a ``status`` annotation, with the reason as a note.
        It stays readable and listed for whoever shows omitted items; ``revive`` undoes it."""
        target = self._of_kind(target_id, OMIT_KINDS)
        action = self._omit_action(principal, target)
        if not isinstance(reason, str):
            raise ValueError("the reason must be a string")
        record = self.annotate(principal, target_id, "status", OMITTED, action=action)
        if reason.strip():
            self.annotate(
                principal, target_id, "note", REASON_PREFIX + reason.strip(), action=action
            )
        return record

    def revive_omitted(self, principal: Principal, target_id: str) -> Record:
        target = self._of_kind(target_id, OMIT_KINDS)
        if self.ctx.index.status(target_id) != OMITTED:
            raise ValueError(f"{target.kind} {self.ctx.index.label(target_id)!r} is not omitted")
        return self.annotate(
            principal, target_id, "status", None, action=self._omit_action(principal, target)
        )

    def add_note(self, principal: Principal, record_id: str, text: str) -> Record:
        """Edit the notes of a work version or publish version: a ``note`` annotation. Notes
        are a log, so the earlier text stays readable (``notes_of``)."""
        self._of_kind(record_id, VERSION_KINDS)
        if not isinstance(text, str):
            raise ValueError("notes must be a string")
        return self.annotate(principal, record_id, "note", text)

    def notes_of(self, principal: Principal, record_id: str) -> list[dict[str, Any]]:
        """The notes log of a work version or publish version: the notes it was saved with,
        then every note annotation (by record id, for display only). ``current`` marks the
        text to show, picked by the annotation rule (schema.md, Annotations)."""
        self.ctx.authorize(principal, "read", record_id)
        target = self._of_kind(record_id, VERSION_KINDS)
        index = self.ctx.index
        picked = index.current(record_id, "note")
        out = [
            {
                "id": target.id,
                "text": str(target.body.get("notes") or ""),
                "author": str(target.body.get("author") or target.created_by),
                "at": target.created_at,
                "original": True,
                "current": picked is None,
            }
        ]
        for note in sorted(index.notes(record_id), key=lambda r: r.id):
            value = note.body.get("value")
            out.append(
                {
                    "id": note.id,
                    "text": "" if value is None else str(value),
                    "author": note.created_by,
                    "at": note.created_at,
                    "original": False,
                    "current": picked is not None and note.id == picked.id,
                }
            )
        return out

    def current_notes(self, record: Record) -> str:
        """The notes to show: the picked note annotation, else the notes it was saved with."""
        picked = self.ctx.index.current(record.id, "note")
        value = record.body.get("notes") if picked is None else picked.body.get("value")
        return "" if value is None else str(value)

    def set_subproject_type(
        self, principal: Principal, subproject_id: str, subproject_type: str
    ) -> Record:
        """Change a subproject's type (``asset``, ``shot``, ...) with a ``subproject_type``
        annotation; the record keeps the type it was created with."""
        return self.annotate(principal, subproject_id, "subproject_type", subproject_type)


def _check_type(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError("subproject_type must be a non-empty string without outer spaces")
    return value


def _check_tracker_value(field: str, value: Any) -> Any:
    """A tracker link is a JSON object (or null: unlinked) that survives canonical JSON."""
    if value is None:
        return None
    if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
        raise ValueError(f"{field} must be a JSON object or null")
    try:
        return json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError):
        raise ValueError(f"{field} must hold only JSON values") from None


def is_email(value: Any) -> bool:
    """Whether a person's ``email`` annotation can hold this value (an address, not "")."""
    return isinstance(value, str) and bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value))


def _validate_value(field: str, value: Any) -> Any:
    if field == "scene_sha256":
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
            raise ValueError("scene_sha256 must be a sha256 hex digest")
        return value
    if field == "checks":
        if not isinstance(value, dict) or not isinstance(value.get("results"), list):
            raise ValueError("checks must be an object with the checks' results")
        return json.loads(json.dumps(value, allow_nan=False, default=str))
    if field == "hooks":
        if not isinstance(value, dict) or not isinstance(value.get("ran"), list):
            raise ValueError("hooks must be an object with the hooks that ran")
        return json.loads(json.dumps(value, allow_nan=False, default=str))
    if field == "deleted":
        if not isinstance(value, bool):
            raise ValueError("deleted must be true or false")
        return value
    if field == "purged":
        if not isinstance(value, dict) or not isinstance(value.get("files"), list):
            raise ValueError("purged must be an object with the files removed")
        return json.loads(json.dumps(value, allow_nan=False))
    if field == "thumbnail":
        if (
            not isinstance(value, dict)
            or not isinstance(value.get("path"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", str(value.get("sha256")))
        ):
            raise ValueError("thumbnail must be an object with the image's path and sha256")
        return json.loads(json.dumps(value, allow_nan=False))
    if field == "preview":
        files = value.get("files") if isinstance(value, dict) else None
        if (
            not isinstance(files, list)
            or not files
            or not all(
                isinstance(f, dict)
                and isinstance(f.get("path"), str)
                and re.fullmatch(r"[0-9a-f]{64}", str(f.get("sha256")))
                for f in files
            )
        ):
            raise ValueError("preview must be an object with the files it wrote, hashed")
        return json.loads(json.dumps(value, allow_nan=False))
    if field == "storage":
        # Where a localized version's file is (decision 0014): written only by
        # tik_manager5.localization after a verified send, a loss or a purge.
        from tik_manager5.localization.storage import check_storage_value

        return check_storage_value(value)
    if field == "sync_request":
        # Ask to Send: a log, like notes. ``{note}``; plain text is taken as the note.
        if isinstance(value, str):
            value = {"note": value}
        if not isinstance(value, dict) or not isinstance(value.get("note", ""), str):
            raise ValueError("sync_request must be an object with a note")
        return {"note": value.get("note", "")}
    if field == "tag":
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, (list, tuple)) or not all(isinstance(t, str) for t in value):
            raise ValueError("tag must be a string or a list of strings")
        return sorted(set(value))
    if field == "label":
        if not isinstance(value, str) or not value.strip():
            raise ValueError("label must be a non-empty string")
        return value
    if field == "subproject_type":
        return _check_type(value)
    if field == "task_status":
        # null clears it: the task reads as not started again.
        if value is not None and value not in TASK_STATUSES:
            raise ValueError(f"task_status must be one of {list(TASK_STATUSES)} or null")
        return value
    if field == "review":
        if (
            not isinstance(value, dict)
            or value.get("state") not in REVIEW_STATES
            or not is_id(value.get("review"))
            or not isinstance(value.get("note", ""), str)
        ):
            raise ValueError(
                f"review must be {{state, review, note}} with a state of {list(REVIEW_STATES)}"
            )
        return {"state": value["state"], "review": value["review"], "note": value.get("note", "")}
    if field == "resolved":
        # ``by`` is the version that answers the note, null when ticked by hand.
        if value is False:
            return False
        if (
            not isinstance(value, dict)
            or "by" not in value
            or not (value["by"] is None or is_id(value["by"]))
        ):
            raise ValueError("resolved must be {by: a version id or null}, or false to reopen")
        return {"by": value["by"]}
    if field == "category_order":
        return value  # checked against the task's categories (Projects._check_category_order)
    if field == "ingest":
        if not isinstance(value, dict) or value.get("state") not in INGEST_STATES:
            raise ValueError(f"ingest must be an object whose state is one of {INGEST_STATES}")
        try:
            return json.loads(json.dumps(value, allow_nan=False))
        except (TypeError, ValueError):
            raise ValueError("ingest must hold only JSON values") from None
    if field == "studio":
        return _check_binding(value)
    if field in ("login", "aliases"):
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, (list, tuple)) or not all(
            isinstance(v, str) and v.strip() for v in value
        ):
            raise ValueError(f"{field} must be a list of names")
        values = [v.strip().casefold() if field == "login" else v.strip() for v in value]
        return list(dict.fromkeys(values))
    if field == "tm4_commons":
        if not isinstance(value, Mapping) or not value.get("commons_id"):
            raise ValueError("tm4_commons names a TM4 commons: {commons_id, commons_name}")
        return dict(value)
    if field in ("promoted", "live_set"):
        if not isinstance(value, Mapping) or not isinstance(value.get("publish_version_id"), str):
            raise ValueError(f"{field} names a publish version: {{publish_version_id, ...}}")
        return dict(value)
    if field in ("restricted", "acknowledged"):
        if not isinstance(value, bool):
            raise ValueError(f"{field} must be true or false")
        return value
    if field == "email":
        if value in (None, ""):
            return ""
        if not is_email(value):
            raise ValueError(f"{value!r} is not an email address")
        return value.strip()
    if field == "initials":
        if not isinstance(value, str) or len(value.strip()) > 4:
            raise ValueError("initials are up to four letters")
        return value.strip()
    if field == "released":
        if not isinstance(value, bool):
            raise ValueError("released must be true or false")
        return value
    if field == "relay":
        # The relay's address, or null (or "") to stop using one. Never its secret.
        if value is None or value == "":
            return None
        return check_url(value)
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    return value


def _check_input_value(value: Any) -> dict[str, Any]:
    """An ``input.<id>`` value (TM5-175): ``{state, route, mode?, role?}``, short strings."""
    if not isinstance(value, Mapping) or value.get("state") not in INPUT_STATES:
        raise ValueError(f"an input's state is one of {INPUT_STATES}")
    out = {"state": value["state"]}
    for key in ("route", "mode", "role"):
        text = value.get(key)
        if text in (None, ""):
            continue
        if not isinstance(text, str) or len(text) > 200:
            raise ValueError(f"an input's {key} is a short string")
        out[key] = text
    return out


def _check_binding(value: Any) -> dict[str, Any] | None:
    """A project's ``studio`` binding: ``{uid, name, roots: {windows, linux, darwin}}``, or
    null for a personal project (TM4's unrestricted)."""
    if value is None:
        return None
    from tik_manager5.core.ids import is_id

    if not isinstance(value, dict) or not is_id(value.get("uid")):
        raise ValueError("studio must be {uid, name, roots} or null (a personal project)")
    roots = value.get("roots") or {}
    if not isinstance(roots, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in roots.items()
    ):
        raise ValueError("studio roots must map an OS name to a folder")
    return {"uid": value["uid"], "name": str(value.get("name") or ""), "roots": dict(roots)}
