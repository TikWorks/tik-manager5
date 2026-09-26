"""Creating project, folder, task, work, product, principal and grant records; annotations."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from tik.core.records import Record
from tik.engine import naming
from tik.engine.auth import CAPABILITIES, PRINCIPAL_TYPES, Principal
from tik.engine.context import EngineContext
from tik.engine.errors import InvalidName, NameCollision, WrongKind
from tik.engine.index import ANNOTATION_FIELDS

__all__ = ["Projects"]

# Children whose names share one directory on disk.
_DIR_SIBLINGS = ("folder", "task")


class Projects:
    def __init__(self, ctx: EngineContext):
        self.ctx = ctx

    # Helpers ---------------------------------------------------------------
    def _parent(self, parent_id: str, allowed: Iterable[str]) -> Record:
        parent = self.ctx.get(parent_id)
        allowed = tuple(allowed)
        if parent.kind not in allowed:
            raise WrongKind(f"a {parent.kind} cannot be the parent here; expected {allowed}")
        return parent

    def _check_collision(self, name: str, siblings: Iterable[Record]) -> None:
        naming.sanitize_component(name)  # raises InvalidName early
        siblings = list(siblings)
        # Deleted siblings still own their folders on disk, so they count.
        hit = naming.find_collision(name, [s.body.get("name", "") for s in siblings])
        if hit is not None:
            owner = next(s for s in siblings if s.body.get("name", "") == hit)
            raise NameCollision(name, hit, owner.id)

    def _siblings(self, parent_id: str, kinds: Iterable[str]) -> list[Record]:
        kinds = tuple(kinds)
        return [
            r for r in self.ctx.index.children(parent_id, include_deleted=True) if r.kind in kinds
        ]

    @staticmethod
    def _require_text(value: Any, what: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise InvalidName(f"{what} must be a non-empty string")
        return value

    # Hierarchy -------------------------------------------------------------
    def create_project(
        self, principal: Principal, name: str, settings: Mapping[str, Any] | None = None
    ) -> Record:
        self.ctx.authorize(principal, "create_project", None)
        self._require_text(name, "project name")
        body = {"name": name, "settings": dict(settings or {})}
        return self.ctx.write(Record.new("project", None, principal.id, body))

    def create_folder(
        self, principal: Principal, parent_id: str, name: str, folder_type: str
    ) -> Record:
        self.ctx.authorize(principal, "create_folder", parent_id)
        self._parent(parent_id, ("project", "folder"))
        self._require_text(folder_type, "folder_type")
        self._check_collision(name, self._siblings(parent_id, _DIR_SIBLINGS))
        body = {"name": name, "folder_type": folder_type}
        return self.ctx.write(Record.new("folder", parent_id, principal.id, body))

    def create_task(self, principal: Principal, parent_id: str, name: str, step: str) -> Record:
        self.ctx.authorize(principal, "create_task", parent_id)
        self._parent(parent_id, ("project", "folder"))
        self._require_text(step, "step")
        naming.sanitize_component(step)
        self._check_collision(name, self._siblings(parent_id, _DIR_SIBLINGS))
        body = {"name": name, "step": step}
        return self.ctx.write(Record.new("task", parent_id, principal.id, body))

    def create_work(self, principal: Principal, task_id: str, name: str, dcc: str) -> Record:
        self.ctx.authorize(principal, "create_work", task_id)
        self._parent(task_id, ("task",))
        self._require_text(dcc, "dcc")
        dcc_key = naming.collision_key(dcc)
        if dcc_key == naming.PUBLISH_DIR:
            raise InvalidName(f"{dcc!r} is reserved for the publish folder")
        same_dcc = [
            w
            for w in self._siblings(task_id, ("work",))
            if naming.collision_key(w.body.get("dcc", "_")) == dcc_key
        ]
        self._check_collision(name, same_dcc)
        body = {"name": name, "dcc": dcc}
        return self.ctx.write(Record.new("work", task_id, principal.id, body))

    def create_product(
        self, principal: Principal, task_id: str, name: str, product_type: str
    ) -> Record:
        self.ctx.authorize(principal, "create_product", task_id)
        self._parent(task_id, ("task",))
        self._require_text(product_type, "product_type")
        self._check_collision(name, self._siblings(task_id, ("product",)))
        body = {"name": name, "product_type": product_type}
        return self.ctx.write(Record.new("product", task_id, principal.id, body))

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

    def create_grant(
        self,
        principal: Principal,
        project_id: str,
        principal_id: str,
        scope_id: str,
        capabilities: Iterable[str],
    ) -> Record:
        """Grant ``capabilities`` on ``scope_id`` and its subtree.

        Revoke with a ``deleted`` annotation on the grant.
        """
        self.ctx.authorize(principal, "create_grant", scope_id)
        self._parent(project_id, ("project",))
        caps = sorted(set(capabilities))
        unknown = set(caps) - CAPABILITIES
        if unknown:
            raise ValueError(f"unknown capabilities {sorted(unknown)}")
        if project_id not in self.ctx.index.lineage(scope_id):
            raise ValueError(f"scope {scope_id} is not inside project {project_id}")
        body = {"principal_id": principal_id, "scope_id": scope_id, "capabilities": caps}
        return self.ctx.write(Record.new("grant", project_id, principal.id, body))

    # Annotations -----------------------------------------------------------
    def annotate(self, principal: Principal, target_id: str, field: str, value: Any) -> Record:
        if field not in ANNOTATION_FIELDS:
            raise ValueError(f"field must be one of {sorted(ANNOTATION_FIELDS)}")
        self.ctx.authorize(principal, f"annotate.{field}", target_id)
        target = self.ctx.get(target_id)
        if target.kind == "annotation":
            raise WrongKind("annotations cannot be annotated")
        value = _validate_value(field, value)
        body = {"field": field, "value": value}
        return self.ctx.write(Record.new("annotation", target_id, principal.id, body))

    def rename(self, principal: Principal, target_id: str, label: str) -> Record:
        """Change the display label. Files on disk keep the name the record was created with."""
        return self.annotate(principal, target_id, "label", label)

    def delete(self, principal: Principal, target_id: str) -> Record:
        return self.annotate(principal, target_id, "deleted", True)

    def revive(self, principal: Principal, target_id: str) -> Record:
        return self.annotate(principal, target_id, "deleted", False)


def _validate_value(field: str, value: Any) -> Any:
    if field == "deleted":
        if not isinstance(value, bool):
            raise ValueError("deleted must be true or false")
        return value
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
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    return value
