"""The engine: save, version up and publish rules on top of any ``StorePort``.

``Engine`` is the one entry point the DCC bridge and the sidecar use. It binds
one principal; the operation classes underneath (``Projects``, ``Versions``,
``Publishing``) take the principal explicitly so a server can share them.
"""

from __future__ import annotations

import os
import socket
from collections.abc import Callable, Iterable, Mapping
from datetime import timedelta
from pathlib import Path
from typing import Any

from tik.cache.local import LocalCache
from tik.core.records import Record
from tik.engine.auth import (
    AllowAllPolicy,
    GrantPolicy,
    Policy,
    Principal,
    actor_for,
    authorize,
)
from tik.engine.cache_index import CacheIndex, as_index
from tik.engine.context import EngineContext
from tik.engine.index import IndexPort, ProjectIndex
from tik.engine.project import Projects
from tik.engine.publishing import OutOfDate, Publishing, PublishTicket
from tik.engine.versions import OpenContext, SceneHandler, Versions
from tik.store.port import Claim, StorePort

#: The metadata folder inside a project root (docs/decisions/0001, decision 2).
METADATA_DIR = ".tik"

__all__ = [
    "METADATA_DIR",
    "Engine",
    "Principal",
    "Policy",
    "AllowAllPolicy",
    "GrantPolicy",
    "authorize",
    "actor_for",
    "IndexPort",
    "ProjectIndex",
    "CacheIndex",
    "SceneHandler",
    "OpenContext",
    "PublishTicket",
    "OutOfDate",
]


class Engine:
    def __init__(
        self,
        store: StorePort,
        project_root: str | os.PathLike[str],
        principal: Principal,
        policy: Policy | None = None,
        *,
        index: IndexPort | LocalCache | None = None,
        host: str | None = None,
        thumbnail_size: tuple[int, int] = (220, 124),
    ):
        """``index`` is any ``IndexPort``, or a ``LocalCache`` (wrapped in ``CacheIndex``).
        By default the policy's index is reused when it reads this store, else a
        ``ProjectIndex`` is built.

        ``host`` is stamped on every record. By default it is taken from the store
        actor when that is ``actor_for(principal, host)``, so the event actor of every
        record equals its ``created_by@host``; otherwise it is this machine's name.
        """
        if index is None:
            index = getattr(policy, "index", None)
            if index is None or getattr(index, "store", None) is not store:
                index = ProjectIndex(store)
        else:
            index = as_index(index)
        if host is None:
            prefix = f"{principal.id}@"
            actor = store.actor
            host = actor[len(prefix) :] if actor.startswith(prefix) else socket.gethostname()
        self.principal = principal
        self.ctx = EngineContext(
            store=store,
            project_root=Path(project_root),
            policy=policy if policy is not None else AllowAllPolicy(),
            index=index,
            host=host,
        )
        self.projects = Projects(self.ctx)
        self.versions = Versions(self.ctx, thumbnail_size)
        self.publishing = Publishing(self.ctx, self.projects)

    @classmethod
    def open(
        cls,
        project_root: str | os.PathLike[str],
        principal: Principal,
        policy: Policy | None = None,
        *,
        metadata_root: str | os.PathLike[str] | None = None,
        host: str | None = None,
        cache_path: str | os.PathLike[str] | None = None,
        **store_options: Any,
    ) -> Engine:
        """An engine on a project folder: ``FileStore(<root>/.tik, actor_for(principal, host))``.

        ``cache_path`` indexes through a ``LocalCache`` at that path instead of memory.
        """
        from tik.store.fs import FileStore

        root = Path(project_root)
        meta = Path(metadata_root) if metadata_root is not None else root / METADATA_DIR
        host = host or socket.gethostname()
        store = FileStore(meta, actor_for(principal, host), **store_options)
        index = LocalCache(cache_path, store) if cache_path is not None else None
        return cls(store, root, principal, policy, index=index, host=host)

    @property
    def store(self) -> StorePort:
        return self.ctx.store

    @property
    def index(self) -> IndexPort:
        return self.ctx.index

    @property
    def project_root(self) -> Path:
        return self.ctx.project_root

    def authorize(self, action: str, target_id: str | None) -> None:
        self.ctx.authorize(self.principal, action, target_id)

    def refresh(self) -> None:
        self.index.refresh()

    # Records ---------------------------------------------------------------
    def get(self, record_id: str) -> Record:
        self.authorize("read", record_id)
        return self.ctx.get(record_id)

    def create_project(self, name: str, settings: Mapping[str, Any] | None = None) -> Record:
        return self.projects.create_project(self.principal, name, settings)

    def create_folder(self, parent_id: str, name: str, folder_type: str) -> Record:
        return self.projects.create_folder(self.principal, parent_id, name, folder_type)

    def create_task(self, parent_id: str, name: str, step: str) -> Record:
        return self.projects.create_task(self.principal, parent_id, name, step)

    def create_work(self, task_id: str, name: str, dcc: str) -> Record:
        return self.projects.create_work(self.principal, task_id, name, dcc)

    def create_product(self, task_id: str, name: str, product_type: str) -> Record:
        return self.projects.create_product(self.principal, task_id, name, product_type)

    def create_principal(
        self, project_id: str, name: str, principal_type: str = "user", email: str = ""
    ) -> Record:
        return self.projects.create_principal(
            self.principal, project_id, name, principal_type, email
        )

    def create_grant(
        self, project_id: str, principal_id: str, scope_id: str, capabilities: Iterable[str]
    ) -> Record:
        return self.projects.create_grant(
            self.principal, project_id, principal_id, scope_id, capabilities
        )

    def annotate(self, target_id: str, field: str, value: Any) -> Record:
        return self.projects.annotate(self.principal, target_id, field, value)

    # Queries ---------------------------------------------------------------
    def children(
        self, parent_id: str, kind: str | None = None, *, include_deleted: bool = False
    ) -> list[Record]:
        self.authorize("read", parent_id)
        return self.index.children(parent_id, kind, include_deleted=include_deleted)

    def label(self, record_id: str) -> str:
        self.authorize("read", record_id)
        return self.index.label(record_id)

    def status(self, record_id: str) -> str | None:
        self.authorize("read", record_id)
        return self.index.status(record_id)

    def is_deleted(self, record_id: str) -> bool:
        self.authorize("read", record_id)
        return self.index.is_deleted(record_id)

    # Versions --------------------------------------------------------------
    def version_up(
        self,
        work_id: str,
        handler: SceneHandler,
        notes: str = "",
        derived_from: str | OpenContext | None = None,
        *,
        file_format: str | None = None,
    ) -> Record:
        return self.versions.version_up(
            work_id, self.principal, handler, notes, derived_from, file_format=file_format
        )

    def save(self, version_id: str, handler: SceneHandler) -> Record:
        return self.versions.save(version_id, self.principal, handler)

    def open_version(self, version_id: str) -> OpenContext:
        return self.versions.open_version(version_id, self.principal)

    def latest_version(self, work_id: str) -> Record | None:
        return self.versions.latest(work_id, self.principal)

    def abandoned_claims(
        self, work_id: str | None = None, *, stale_after: timedelta = timedelta(hours=1)
    ) -> list[Claim]:
        return self.versions.abandoned_claims(self.principal, work_id, stale_after=stale_after)

    # Publishing ------------------------------------------------------------
    def prepare_publish(
        self, work_version_id: str, product_name: str, product_type: str
    ) -> PublishTicket:
        return self.publishing.prepare_publish(
            work_version_id, self.principal, product_name, product_type
        )

    def commit_publish(
        self,
        ticket: PublishTicket,
        elements,
        entry_role: str,
        inputs: Iterable[str] | None = None,
        notes: str = "",
    ) -> Record:
        return self.publishing.commit_publish(
            ticket, self.principal, elements, entry_role, inputs, notes
        )

    def publish(
        self,
        work_version_id: str,
        product_name: str,
        product_type: str,
        elements: Any | Callable[[Path], Any],
        entry_role: str,
        inputs: Iterable[str] | None = None,
        notes: str = "",
    ) -> Record:
        return self.publishing.publish(
            work_version_id,
            self.principal,
            product_name,
            product_type,
            elements,
            entry_role,
            inputs,
            notes,
        )

    def resolve(self, product_id: str, pinned_number: int | None = None) -> Record | None:
        return self.publishing.resolve(product_id, self.principal, pinned_number)

    def verify_publish(self, publish_id: str) -> list[str]:
        return self.publishing.verify(publish_id, self.principal)

    def consumers_of(self, publish_id: str) -> list[Record]:
        return self.publishing.consumers_of(publish_id, self.principal)

    def inputs_of(self, record_id: str) -> list[Record]:
        return self.publishing.inputs_of(record_id, self.principal)

    def out_of_date(self, record_id: str) -> list[OutOfDate]:
        return self.publishing.out_of_date(record_id, self.principal)
