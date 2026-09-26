"""What every engine operation needs: the store, the project root, the policy and the index."""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass, field, replace
from pathlib import Path

from tik.core.records import Record
from tik.engine.auth import Policy, Principal, authorize
from tik.engine.errors import WrongKind
from tik.engine.index import IndexPort
from tik.store.port import StorePort

__all__ = ["EngineContext"]


@dataclass
class EngineContext:
    store: StorePort
    project_root: Path
    policy: Policy
    index: IndexPort
    #: Stamped on every record written, so ``created_by@host`` is the store actor.
    host: str = field(default_factory=socket.gethostname)

    def authorize(self, principal: Principal, action: str, target_id: str | None) -> None:
        authorize(principal, action, target_id, self.policy)

    def write(self, record: Record) -> Record:
        """Write a record once, append its ``record.created`` event and index it.

        The record is stamped with this engine's ``host``; use the returned record.
        """
        if record.host != self.host:
            record = replace(record, host=self.host)
        self.store.put_record(record)
        event = self.store.append_event(
            "record.created",
            record.id,
            {"kind": record.kind, "parent_id": record.parent_id},
        )
        self.index.add(record, event)
        return record

    def get(self, record_id: str, kind: str | None = None) -> Record:
        record = self.index.get(record_id)
        if kind is not None and record.kind != kind:
            raise WrongKind(f"{record_id} is a {record.kind}, expected a {kind}")
        return record

    def abs_path(self, rel_path: str) -> Path:
        return self.project_root.joinpath(*rel_path.split("/"))

    def rel_path(self, path: str | os.PathLike[str]) -> str:
        """POSIX path relative to the project root. Raises ``ValueError`` if outside it."""
        absolute = Path(os.path.abspath(path))
        root = Path(os.path.abspath(self.project_root))
        return absolute.relative_to(root).as_posix()

    def task_path_names(self, task: Record) -> tuple[list[str], str, str]:
        """(folder names from the top, task name, step) used to build paths.

        Uses the names records were created with: renaming never moves files.
        """
        folders = [
            r.body.get("name", "") for r in self.index.ancestors(task.id) if r.kind == "folder"
        ]
        folders.reverse()
        return folders, task.body.get("name", ""), task.body.get("step", "")
