"""What every engine operation needs: the store, the project root, the policy and the index."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from tik_manager5.core.machine import host_name, same_host
from tik_manager5.core.records import Record
from tik_manager5.engine.auth import (
    READ_CAPABILITIES,
    Policy,
    Principal,
    authorize,
    capability_for,
)
from tik_manager5.engine.errors import ReadOnlyProject, WrongKind
from tik_manager5.engine.index import IndexPort
from tik_manager5.engine.numbering import Numbering
from tik_manager5.store.port import Claim, StorePort

__all__ = ["EngineContext"]


@dataclass
class EngineContext:
    store: StorePort
    project_root: Path
    policy: Policy
    index: IndexPort
    #: Stamped on every record written, so ``created_by@host`` is the store actor.
    host: str = field(default_factory=host_name)
    #: Claims numbers: with claim files alone, or through the project's relay.
    numbering: Numbering = field(default_factory=Numbering)
    #: The studio whose settings the project inherits (``tik_manager5.engine.settings.Studio``),
    #: looked up when first needed; None when there is no studio folder.
    studio: Callable[[], Any] = field(default=lambda: None)
    #: Why the project is read-only right now ("" when it is not): a project bound to a
    #: studio this machine does not know (the studio lock, decision 0013).
    read_only: Callable[[], str] = field(default=lambda: "")
    #: Called with each record this context wrote (a studio tells its other readers in
    #: this process to read again).
    on_write: Callable[[Record], None] | None = None
    #: Where this machine reads a version's file (``tik_manager5.localization``): its
    #: local copy when it holds one, else the project folder's. None: the project folder.
    locator: Callable[[Record, str | None], Path] | None = None

    def project_id(self) -> str | None:
        projects = self.index.records("project")
        return projects[0].id if projects else None

    def shared_setting(self, section: str, key: str) -> Any:
        """A project or studio setting (``tik_manager5.core.settings``): the project's value,
        else the studio's, else the built-in default. A studio folder that cannot be read
        right now gives the default, never an error."""
        from tik_manager5.core import settings as st

        definition = st.section(section).key(key)
        default = definition.default if definition is not None else None
        project_id = self.project_id()
        if project_id is not None:
            value = self.index.value(project_id, st.field_for(section, key))
            if value is not None:
                return value
        try:
            studio = self.studio()
            value = studio.values(section).get(key) if studio is not None else None
        except OSError:
            value = None
        return default if value is None else value

    def claim_next(
        self,
        stream_id: str,
        owner_token: str,
        user: str,
        *,
        extra: Mapping[str, Any] | None = None,
    ) -> Claim:
        """Claim the next number of a stream (a work's work versions, a publish's publish
        versions), through the project's relay when it has one."""
        return self.numbering.claim_next(
            self.store, self.index, stream_id, owner_token, user, extra=extra, host=self.host
        )

    def abandon_claim(
        self, stream_id: str, number: int, owner_token: str, reason: str = ""
    ) -> Claim:
        return self.numbering.abandon(
            self.store, self.index, stream_id, number, owner_token, reason
        )

    def authorize(self, principal: Principal, action: str, target_id: str | None) -> None:
        if capability_for(action) not in READ_CAPABILITIES:
            reason = self.read_only()
            if reason:
                raise ReadOnlyProject(reason)
        authorize(principal, action, target_id, self.policy)
        from tik_manager5.engine.omit import check_open

        check_open(self, action, target_id)

    def write(self, record: Record) -> Record:
        """Write a record once, append its ``record.created`` event and index it.

        The record is stamped with this engine's ``host``; use the returned record.
        """
        if not same_host(record.host, self.host):
            record = replace(record, host=self.host)
        self.store.put_record(record)
        event = self.store.append_event(
            "record.created",
            record.id,
            {"kind": record.kind, "parent_id": record.parent_id},
        )
        self.index.add(record, event)
        if self.on_write is not None:
            self.on_write(record)
        return record

    def get(self, record_id: str, kind: str | None = None) -> Record:
        record = self.index.get(record_id)
        if kind is not None and record.kind != kind:
            raise WrongKind(f"{record_id} is a {record.kind}, expected a {kind}")
        return record

    def abs_path(self, rel_path: str) -> Path:
        return self.project_root.joinpath(*rel_path.split("/"))

    def file_path(self, record: Record, rel_path: str | None = None) -> Path:
        """The path this machine reads a version's file from (``rel_path``, else its scene):
        its local copy when this machine holds one (decision 0014), else the project's."""
        rel = rel_path if rel_path is not None else str(record.body.get("scene_path") or "")
        if self.locator is not None:
            return self.locator(record, rel)
        return self.abs_path(rel)

    def rel_path(self, path: str | os.PathLike[str]) -> str:
        """POSIX path relative to the project root. Raises ``ValueError`` if outside it."""
        absolute = Path(os.path.abspath(path))
        root = Path(os.path.abspath(self.project_root))
        return absolute.relative_to(root).as_posix()

    def category_path_names(self, category: Record) -> tuple[list[str], str, str]:
        """(subproject names from the top, task name, category name) used to build paths.

        Uses the names and parents records were created with: renaming or moving
        (TM5-171) never moves files, so the chain is ``parent_id``, not the index's
        logical parent.
        """
        task = self.get(category.parent_id or "", "task")
        subprojects: list[str] = []
        seen = {task.id}
        parent_id = task.parent_id
        while parent_id is not None and parent_id not in seen:
            seen.add(parent_id)
            parent = self.index.find(parent_id)
            if parent is None or parent.kind != "subproject":
                break
            subprojects.append(parent.body.get("name", ""))
            parent_id = parent.parent_id
        subprojects.reverse()
        return subprojects, task.body.get("name", ""), category.body.get("name", "")

    def work_path_names(self, work: Record) -> tuple[list[str], str, str, str, str]:
        """(subproject names, task name, category name, dcc, work name) of a work."""
        category = self.get(work.parent_id or "", "category")
        subprojects, task_name, category_name = self.category_path_names(category)
        return (
            subprojects,
            task_name,
            category_name,
            work.body.get("dcc", ""),
            work.body.get("name", ""),
        )
