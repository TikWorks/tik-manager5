"""The engine: save, new work version and publish rules on top of any ``StorePort``.

The hierarchy is Tik Manager 4's: project > subproject (nested) > task >
category > work > work version, and each work's one publish > publish version.

``Engine`` is the one entry point the DCC bridge and the sidecar use. It binds
one principal; the operation classes underneath (``Projects``, ``WorkVersions``,
``Publishing``) take the principal explicitly so a server can share them.
"""

from __future__ import annotations

import contextlib
import dataclasses
import logging
import os
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from datetime import timedelta
from pathlib import Path, PurePosixPath
from typing import Any

from tik_manager5.cache.local import LocalCache
from tik_manager5.core.machine import host_name, same_host
from tik_manager5.core.paths import RootMap
from tik_manager5.core.records import Record
from tik_manager5.engine.auth import (
    AllowAllPolicy,
    GrantPolicy,
    Policy,
    Principal,
    actor_for,
    authorize,
)
from tik_manager5.engine.cache_index import CacheIndex, as_index
from tik_manager5.engine.conflicts import Conflicts, ConflictValue, FieldConflict, NotConflicted
from tik_manager5.engine.context import EngineContext
from tik_manager5.engine.errors import WrongKind
from tik_manager5.engine.grants import AccessPolicy
from tik_manager5.engine.index import IndexPort, ProjectIndex
from tik_manager5.engine.ingests import Ingests
from tik_manager5.engine.metadata import Metadata, MetadataItem, ResolvedMetadata
from tik_manager5.engine.numbering import RELAY_FIELD, Numbering, RelayStatus
from tik_manager5.engine.presence import (
    DEFAULT_HEARTBEAT_INTERVAL,
    OpenBy,
    PresenceTracker,
)
from tik_manager5.engine.project import _TRACKER_LABELS, Projects
from tik_manager5.engine.publishing import OutOfDate, Publishing, PublishTicket
from tik_manager5.engine.scene_templates import SceneTemplate
from tik_manager5.engine.settings import ResolvedSettings, Studio, UserSettings
from tik_manager5.engine.work_versions import OpenContext, SceneHandler, WorkVersions
from tik_manager5.engine.works import Works
from tik_manager5.plugins.api import HookEvent
from tik_manager5.plugins.hooks import HookOutcome, Hooks, load_hooks
from tik_manager5.store.port import Claim, Presence, StorePort

#: The metadata folder inside a project root (docs/decisions/0001, decision 2).
METADATA_DIR = ".tik"

_log = logging.getLogger(__name__)

PublishHook = Callable[["Engine", Record], "str | None"]


def default_publish_hooks() -> list[PublishHook]:
    """The hooks every engine starts with: production trackers post publishes
    (``tik_manager5.trackers.push.after_publish``; it does nothing for an unlinked project)."""

    def tracker_push(engine: Engine, record: Record) -> str | None:
        from tik_manager5.trackers.push import after_publish

        return after_publish(engine, record)

    return [tracker_push]


__all__ = [
    "METADATA_DIR",
    "PublishHook",
    "default_publish_hooks",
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
    "OpenBy",
    "Presence",
    "PresenceTracker",
    "MetadataItem",
    "ResolvedMetadata",
    "FieldConflict",
    "ConflictValue",
    "NotConflicted",
    "Numbering",
    "RelayStatus",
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
        thumbnail_size: tuple[int, int] | None = None,
        heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL,
        presence_tracker: PresenceTracker | None = None,
        numbering: Numbering | None = None,
        studio: Studio | None | str = "auto",
        local_files: str | os.PathLike[str] | None = None,
    ):
        """``index`` is any ``IndexPort``, or a ``LocalCache`` (wrapped in ``CacheIndex``).
        By default the policy's index is reused when it reads this store, else a
        ``ProjectIndex`` is built.

        ``host`` is stamped on every record. By default it is taken from the store
        actor when that is ``actor_for(principal, host)``, so the event actor of every
        record equals its ``created_by@host``; otherwise it is this machine's name.

        ``heartbeat_interval`` is how often (seconds) the caller promises to call
        ``heartbeat`` while a work is open; it is written into the presence note so
        readers can size their liveness window. ``presence_tracker`` judges other
        people's notes (see ``tik_manager5.engine.presence``); one is made by default.

        ``numbering`` claims version numbers: through the project's relay when it names
        one (``set_relay``), with this machine's secret from ``tik_manager5.relay.local``. The
        default reads this user's relay settings file.

        ``thumbnail_size`` fixes the thumbnail size; by default the project's preview
        settings give it. ``studio`` is the studio whose settings the project inherits
        (``tik_manager5.engine.settings``): ``"auto"`` finds it from the user's settings or
        ``TIK_STUDIO`` when first needed, None means none.

        ``local_files`` fixes this machine's Local Cache Folder (decision 0014); by default
        the user's ``local_cache.cache_folder`` setting, else the default folder.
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
            host = actor[len(prefix) :] if actor.startswith(prefix) else host_name()
        self.principal = principal
        #: How ``principal`` was found (``tik_manager5.engine.identity``), when it was.
        self.identity = None
        self.ctx = EngineContext(
            store=store,
            project_root=Path(os.path.abspath(project_root)),
            policy=policy if policy is not None else AccessPolicy(),
            index=index,
            host=host,
            numbering=numbering if numbering is not None else Numbering(),
        )
        self._studio_auto = studio == "auto"
        self._studio: Studio | None = None if self._studio_auto else studio  # type: ignore[assignment]
        self._studio_lock = threading.RLock()
        self._choice: tuple[Any, float, Any] | None = None
        self.ctx.studio = self.studio
        if isinstance(self.ctx.policy, AccessPolicy) and self.ctx.policy.engine is None:
            # The project's access mode decides (decision 0013), never the caller.
            self.ctx.policy.engine = self
        self.ctx.read_only = self.read_only_reason
        from tik_manager5.localization.locate import Localizer

        #: Local work (decision 0014): this machine's area, its files DB and ``locate``.
        self.local = Localizer(self, local_files)
        self.ctx.locator = self.local.readable_path
        self.projects = Projects(self.ctx)
        self.work_versions = WorkVersions(self.ctx, thumbnail_size)
        self.work_versions.local = self.local
        self.publishing = Publishing(self.ctx, self.projects)
        self.publishing.local = self.local
        self.works = Works(self.ctx, self.projects, self.work_versions)
        self.ingests = Ingests(self.ctx, self.projects)
        self._metadata = Metadata(self.ctx, self.projects)
        self._conflicts = Conflicts(self.ctx, self.projects, self.publishing)
        self.heartbeat_interval = float(heartbeat_interval)
        self.presence = presence_tracker or PresenceTracker(live_for=3 * self.heartbeat_interval)
        # work id -> the note this engine keeps writing while the work is open
        self._presence_notes: dict[str, dict[str, Any]] = {}
        #: Called as ``hook(engine, publish_version)`` after every committed publish; each
        #: returns a line for the artist or None. Production trackers post here
        #: (``tik_manager5.trackers.push.after_publish``). A hook never fails a publish.
        self.publish_hooks: list[PublishHook] = default_publish_hooks()
        #: What the hooks said about the last publish (the publish's result shows it).
        self.publish_messages: list[str] = []
        #: The artist's choices for the hooks of the publish being made, set by whoever
        #: publishes and cleared after it (``{"tracker": {"kitsu": "WIP"}}``: the status to
        #: move the tracker task to; "" leaves it).
        self.publish_options: dict[str, Any] = {}
        #: Save and publish hooks from the plugin folders and entry points (TM5-170),
        #: loaded the first time a save or publish needs them. A DCC session hands in its
        #: own registry (``hooks.use``), with its DCC's plugin folders.
        self.hooks = Hooks(loader=lambda: load_hooks(self.project_root))
        #: What the post hooks of the last save or new work version said.
        self.hook_messages: list[str] = []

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
        numbering: Numbering | None = None,
        studio: Studio | None | str = "auto",
        local_files: str | os.PathLike[str] | None = None,
        **store_options: Any,
    ) -> Engine:
        """An engine on a project folder: ``FileStore(<root>/.tik, actor_for(principal, host))``.

        ``cache_path`` indexes through a ``LocalCache`` at that path instead of memory.
        """
        from tik_manager5.store.fs import FileStore

        root = Path(project_root)
        meta = Path(metadata_root) if metadata_root is not None else root / METADATA_DIR
        host = host or host_name()
        store = FileStore(meta, actor_for(principal, host), **store_options)
        index = LocalCache(cache_path, store) if cache_path is not None else None
        return cls(
            store,
            root,
            principal,
            policy,
            index=index,
            host=host,
            numbering=numbering,
            studio=studio,
            local_files=local_files,
        )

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

    def adopt(self, principal: Principal) -> None:
        """Act as ``principal`` from now on: records name them, and the store writes as
        ``<their id>@<host>`` (a store that cannot change actor keeps its own)."""
        if principal == self.principal:
            return
        self.principal = principal
        actor = actor_for(principal, self.ctx.host)
        with_actor = getattr(self.store, "with_actor", None)
        if with_actor is not None and self.store.actor != actor:
            store = with_actor(actor)
            self.ctx.store = store
            if getattr(self.ctx.index, "store", None) is not None:
                try:
                    self.ctx.index.store = store
                except AttributeError:
                    pass
        self._choice = None

    # Settings (decision 0011) ------------------------------------------------------
    def studio(self) -> Studio | None:
        """The studio this project inherits settings, people and roles from, or None. With
        ``studio="auto"`` it is chosen for this project (``tik_manager5.engine.studios``):
        the known studio that accepted it, the one its binding names, ``TIK_STUDIO``, then
        the user's default studio. Changing the user's settings applies at once."""
        if not self._studio_auto:
            return self._studio
        return self.studio_choice().studio

    #: How long a studio choice is reused before the known studios are read again.
    STUDIO_CHOICE_MAX_AGE = 5.0

    def studio_choice(self, *, force: bool = False):
        """Which studio this project uses and why (``StudioChoice``)."""
        from tik_manager5.engine.settings import STUDIO_ENV, UserSettings
        from tik_manager5.engine.studios import StudioChoice, choose_studio, known_studios_path

        with self._studio_lock:
            if not self._studio_auto:
                return StudioChoice(self._studio, "explicit" if self._studio else "none")
            project_id = self.ctx.project_id()
            binding = self.index.value(project_id, "studio") if project_id else None
            try:
                known_mtime = known_studios_path().stat().st_mtime_ns
            except OSError:
                known_mtime = 0
            key = (
                project_id,
                repr(binding),
                os.environ.get(STUDIO_ENV, ""),
                UserSettings.load().get("general", "studio_folder", ""),
                known_mtime,
            )
            now = time.monotonic()
            cached = self._choice
            if (
                not force
                and cached is not None
                and cached[0] == key
                and now - cached[1] < self.STUDIO_CHOICE_MAX_AGE
            ):
                return cached[2]
            choice = choose_studio(project_id, binding, self.principal, self.ctx.host, fresh=force)
            self._choice = (key, now, choice)
            return choice

    def read_only_reason(self) -> str:
        """Why this project cannot be changed here ("" when it can): it is bound to a studio
        this machine does not know (the studio lock)."""
        if not self._studio_auto:
            return ""
        return self.studio_choice().locked

    def locate_studio(self, folder: str | os.PathLike[str]) -> Studio:
        """Locate the studio this project is bound to: ``folder`` must hold a studio with
        the binding's uid. It joins this machine's known studios, and the project can be
        changed again at once."""
        from tik_manager5.engine.studios import KnownStudios, open_studio

        choice = self.studio_choice(force=True)
        uid = (choice.binding or {}).get("uid")
        if not uid:
            raise WrongKind("this project is not bound to a studio")
        studio = open_studio(folder, self.principal, self.ctx.host)
        found = studio.uid
        if found != uid:
            name = (choice.binding or {}).get("name") or "its studio"
            what = f"{studio.name} ({found})" if found else "not a studio"
            raise WrongKind(f"{folder} is {what}; this project is bound to {name} ({uid})")
        KnownStudios.load().remember(studio)
        self._choice = None
        return studio

    def bind_studio(self, studio: Studio | None) -> Record:
        """Bind this project to ``studio`` from both sides (the studio accepts it, then the
        project's ``studio`` annotation names it), or with None make it personal (TM4's
        unrestricted; a studio that accepted it keeps it until it releases it)."""
        from tik_manager5.engine.studios import binding_for

        project_id = self.ctx.project_id()
        if project_id is None:
            raise WrongKind("this store has no project record to bind")
        value = None
        if studio is not None:
            self.authorize("annotate.studio", project_id)
            name = self.index.label(project_id)
            studio.accept(project_id, name, {_system(): str(self.project_root)})
            value = binding_for(studio)
        record = self.projects.annotate(self.principal, project_id, "studio", value, reserved=True)
        self._choice = None
        return record

    def chip(self) -> str:
        """Who acts and which studio applies, as every client's chip shows it
        (``tik_manager5.engine.access.chip_text``)."""
        from tik_manager5.engine.access import chip_text

        return chip_text(self)

    def settings(self, user: UserSettings | None = None) -> ResolvedSettings:
        """Every setting as this person sees it in this project: user, project, studio,
        default (``tik_manager5.engine.settings.resolve``)."""
        from tik_manager5.engine.settings import resolve

        return resolve(user=user, project=self, studio=self.studio())

    def set_setting(self, section: str, key: str, value: Any) -> Record:
        """Set (or, with None, unset) a project setting: one annotation on the project."""
        from tik_manager5.core import settings as st

        project_id = self.ctx.project_id()
        if project_id is None:
            raise WrongKind("this store has no project record to hold settings")
        written = self.annotate(project_id, st.field_for(section, key), value)
        if section == "localization":
            self.local.forget_settings()  # what a save or publish does changes at once
        return written

    #: Seconds a read may reuse the last refresh (``refresh_for_read``). 0 (the default):
    #: every read refreshes. The hub's sidecar sets it, since one click asks several reads
    #: and each refresh reads every event log on the share.
    read_max_age = 0.0

    def refresh(self) -> None:
        """Catch the index up with the store. This engine's own writes are in it at once."""
        began = time.monotonic()
        self.index.refresh()
        self._refresh_began = began

    def refresh_for_read(self) -> None:
        """``refresh`` unless one began less than ``read_max_age`` seconds ago: a read may
        miss another machine's change for that long (a share's own caching is longer)."""
        last = getattr(self, "_refresh_began", None)
        if self.read_max_age > 0 and last is not None:
            if time.monotonic() - last < self.read_max_age:
                return
        self.refresh()

    # Records ---------------------------------------------------------------
    def get(self, record_id: str) -> Record:
        self.authorize("read", record_id)
        return self.ctx.get(record_id)

    def folder_of(self, record_id: str) -> dict[str, Any]:
        """Where a record is on disk (``tik_manager5.engine.locations.locate``): its folder
        and file from the names it was created with, its id and ``tik://`` link."""
        from tik_manager5.engine.locations import locate

        return locate(self.ctx, self.get(record_id))

    def create_project(
        self,
        name: str,
        settings: Mapping[str, Any] | None = None,
        *,
        personal: bool = False,
    ) -> Record:
        """Create the project record. It is bound to the studio that applies (the user's
        default studio, or ``TIK_STUDIO``) from both sides, unless ``personal`` (TM4's
        unrestricted) or there is no studio. The studio accepts it first, so a studio this
        person cannot write refuses before anything is written in the project."""
        from tik_manager5.core.ids import new_id

        self.authorize("create_project", None)
        studio = None if personal else self.studio()
        if studio is not None and studio.record() is None:
            studio = None  # a studio folder that is not a studio yet binds nothing
        from tik_manager5.engine.grants import Grants, Rights, creator_grant_id

        # Refuse a bad name before the studio writes anything (its records are write-once).
        self.projects._require_text(name, "project name")
        if studio is None:
            # A personal project's creator owns it: its record names them (created_by).
            return self.projects.create_project(self.principal, name, settings)
        project_id = new_id()
        studio.accept(project_id, name, {_system(): str(self.project_root)})
        creator = Rights(studio).person_for(self.principal)
        Grants(studio).grant_owner(
            creator.id if creator is not None else self.principal.id,
            id=creator_grant_id(project_id),
            project_id=project_id,
        )
        record = self.projects.create_project(self.principal, name, settings, id=project_id)
        from tik_manager5.engine.studios import binding_for

        self.projects.annotate(
            self.principal, record.id, "studio", binding_for(studio), reserved=True
        )
        self._choice = None
        return record

    def create_subproject(self, parent_id: str, name: str, subproject_type: str) -> Record:
        return self.projects.create_subproject(self.principal, parent_id, name, subproject_type)

    def create_task(self, parent_id: str, name: str, categories: Iterable[str] = ()) -> Record:
        """Create a task under a project or subproject, with its first categories."""
        return self.projects.create_task(self.principal, parent_id, name, categories)

    def create_tasks(
        self, parent_ids: Iterable[str], name: str, categories: Iterable[str] = ()
    ) -> list[Record]:
        """The same task under each of ``parent_ids`` (TM4's New Task for a multiple
        selection), all checked before any is written: ``BatchRefused`` writes nothing."""
        return self.projects.create_tasks(self.principal, parent_ids, name, categories)

    def create_category(self, task_id: str, name: str) -> Record:
        return self.projects.create_category(self.principal, task_id, name)

    def create_work(self, category_id: str, name: str, dcc: str) -> Record:
        """Create a work named ``<task>_<category>_<name>``, as TM4 names it."""
        return self.projects.create_work(self.principal, category_id, name, dcc)

    def create_principal(
        self, project_id: str, name: str, principal_type: str = "user", email: str = ""
    ) -> Record:
        return self.projects.create_principal(
            self.principal, project_id, name, principal_type, email
        )

    def annotate(self, target_id: str, field: str, value: Any) -> Record:
        return self.projects.annotate(self.principal, target_id, field, value)

    # External seats (decision 0007) -------------------------------------------------
    def create_assignment(
        self,
        task_id: str,
        principal_id: str,
        capabilities: Iterable[str] | None = None,
        inputs: Iterable[str] = (),
    ) -> Record:
        """Assign a principal (an external seat, usually) to a task. The assignment derives
        its grant; ``inputs`` are publishes outside the task it may read too."""
        return self.projects.create_assignment(
            self.principal, task_id, principal_id, capabilities, inputs
        )

    def end_assignment(self, assignment_id: str) -> Record:
        """End an assignment (a ``deleted`` annotation): its grant goes with it."""
        record = self.ctx.get(assignment_id, "assignment")
        return self.projects.annotate(self.principal, record.id, "deleted", True)

    # Task management (TM5-176) ------------------------------------------------------
    def assign(self, task_ids: Iterable[str], principal_ids: Iterable[str]) -> list[Record]:
        """Put people on tasks (``tik_manager5.engine.tasks.assign``)."""
        from tik_manager5.engine import tasks

        return tasks.assign(self, task_ids, principal_ids)

    def unassign(self, task_ids: Iterable[str], principal_ids: Iterable[str]) -> list[Record]:
        """Take people off tasks: their assignments end."""
        from tik_manager5.engine import tasks

        return tasks.unassign(self, task_ids, principal_ids)

    def set_task_status(self, task_ids: Iterable[str], status: str | None) -> list[Record]:
        """Set tasks' progress (``TASK_STATUSES``; None: not started)."""
        from tik_manager5.engine import tasks

        return tasks.set_status(self, task_ids, status)

    # Editing the structure (subprojects, tasks, categories) -----------------
    def move(self, record_id: str, parent_id: str) -> Record:
        """Move a subproject or task under another project or subproject (TM5-171): a
        ``parent`` annotation. No file moves; new versions keep their original folders."""
        return self.projects.move(self.principal, record_id, parent_id)

    def order_categories(self, task_id: str, category_ids: Iterable[str]) -> Record:
        """Show a task's categories in this order: a ``category_order`` annotation."""
        return self.projects.order_categories(self.principal, task_id, category_ids)

    def duplicate(self, record_id: str, parent_id: str, name: str) -> list[Record]:
        """Copy a subproject or task and the structure under it (never works or files)
        under ``parent_id`` as ``name``. The copy is the first record returned."""
        from tik_manager5.engine.duplicate import duplicate

        return duplicate(self, record_id, parent_id, name)

    def rename(self, record_id: str, label: str) -> Record:
        """Rename a subproject, task or category. Only the label changes; folders on disk
        keep the name the record was created with."""
        return self.projects.rename_structure(self.principal, record_id, label)

    def delete(self, record_id: str, reason: str = "") -> Record:
        """Delete a subproject, task or category (a ``deleted`` annotation). It and
        everything under it disappear from listings; no file is touched. ``reason`` is
        kept as a note."""
        return self.projects.delete_structure(self.principal, record_id, reason)

    def restore(self, record_id: str, with_parents: bool = False) -> Record:
        """Undo a delete (``deleted`` = false). ``with_parents`` restores the deleted
        records above it first (TM4's Resurrect)."""
        return self.projects.restore_structure(self.principal, record_id, with_parents)

    def deleted(self, record_id: str) -> dict[str, Any] | None:
        """``{by, at, reason}`` (and ``purged``) when the record itself is deleted."""
        from tik_manager5.engine.deletion import deleted_info

        self.authorize("read", record_id)
        return deleted_info(self.index, record_id)

    def delete_impact(self, record_id: str) -> dict[str, int]:
        """What deleting ``record_id`` hides: live subprojects, tasks, categories, works,
        work versions and publish versions under it."""
        return self.projects.delete_impact(self.principal, record_id)

    # A production tracker's structure lock (TM5-145) --------------------------------
    def structure_owner(self) -> str | None:
        """The tracker whose link drives this project's structure, or None."""
        projects = self.index.records("project")
        return self.projects.structure_owner(projects[0].id) if projects else None

    @contextlib.contextmanager
    def acting_as(self, principal: Principal):
        """Write as ``principal`` inside the block (tracker sync writes as
        ``SYNC_PRINCIPAL``). Not for concurrent use of one engine; callers hold the
        project lock."""
        previous, self.principal = self.principal, principal
        try:
            yield self
        finally:
            self.principal = previous

    @contextlib.contextmanager
    def override_lock(self, reason: str):
        """Change a tracker-driven project's structure by hand inside the block (an owner
        fixing what the tracker cannot). Needs ``manage_integrations`` on the project and a reason,
        which is kept in the project's history as a note."""
        reason = (reason or "").strip()
        if not reason:
            raise ValueError("say why the tracker's structure lock is overridden")
        project = self.index.records("project")[0]
        self.authorize("override_lock", project.id)
        owner = self.structure_owner()
        owner = _TRACKER_LABELS.get(owner, owner) if owner else "the tracker"
        self.projects.annotate(
            self.principal,
            project.id,
            "note",
            f"Overrode {owner}'s structure lock: {reason}",
        )
        previous, self.projects.lock_override = self.projects.lock_override, reason
        try:
            yield self
        finally:
            self.projects.lock_override = previous

    def set_subproject_type(self, subproject_id: str, subproject_type: str) -> Record:
        return self.projects.set_subproject_type(self.principal, subproject_id, subproject_type)

    # The relay -------------------------------------------------------------------
    def set_relay(self, project_id: str, url: str | None) -> Record:
        """Claim this project's version numbers through the relay at ``url`` (None: stop).

        A ``relay`` annotation on the project record, so every machine follows it once
        the project folder has synced. The secret is per machine (``tik_manager5.relay.local``).
        """
        return self.projects.annotate(self.principal, project_id, RELAY_FIELD, url)

    def relay_url(self, project_id: str) -> str | None:
        self.authorize("read", project_id)
        return Numbering.relay_url(self.index, project_id)

    def relay_status(self, project_id: str | None = None) -> RelayStatus:
        """Whether the project uses a relay and whether it answers (asks it; ~2 s at most).

        ``project_id`` defaults to the first project record in the index.
        """
        if project_id is None:
            projects = self.index.records("project")
            project_id = projects[0].id if projects else None
        if project_id is not None:
            self.authorize("read", project_id)
        return self.ctx.numbering.status(self.index, project_id)

    # Editing works, work versions and publish versions ------------------------
    def create_work_from_file(
        self,
        category_id: str,
        name: str,
        file_path: str | os.PathLike[str],
        dcc: str | None = None,
        notes: str = "",
        vendor: str = "",
    ) -> tuple[Record, Record, bool]:
        """TM4's New Work from File and Save Folder as Work: copy a file or a folder in as
        v001 of a new work (or the next work version of the live work of that name and
        DCC), verified by sha256. Returns ``(work, work_version, created)``. The DCC comes
        from the extension unless given; other files and folders are ``standalone``."""
        work, work_version, created = self.works.create_from_file(
            self.principal,
            category_id,
            name,
            file_path,
            dcc=dcc,
            notes=notes,
            vendor=vendor,
            before_claim=self._new_work_version_pre_hooks(name, notes),
        )
        self._after_new_work_version(work_version)
        return work, work_version, created

    def scene_templates(
        self, dcc: str | None = None, category_id: str | None = None
    ) -> list[SceneTemplate]:
        """Scene templates (TM4's Work from Template, TM5-149) from the project, the studio
        and the user, winners first; ``dcc`` keeps one DCC's, ``category_id`` drops those
        made for other categories."""
        from tik_manager5.engine.scene_templates import list_templates

        projects = self.index.records("project")
        self.authorize("read", category_id or (projects[0].id if projects else None))
        label = self.index.label(category_id) if category_id else None
        studio = self.studio()
        return list_templates(
            self.project_root,
            studio.folder if studio is not None else None,
            dcc=dcc,
            category_label=label,
        )

    def create_work_from_template(
        self, category_id: str, template_id: str, name: str = "", notes: str = ""
    ) -> tuple[Record, Record, bool]:
        """Start a work from a scene template: its file copied in as v001 (or the next work
        version of the live work of that name and DCC), as New Work from File does. The work
        version's ``delivery`` names the template."""
        from tik_manager5.engine.scene_templates import find_template

        studio = self.studio()
        template = find_template(
            self.project_root, studio.folder if studio is not None else None, template_id
        )
        if template is None:
            raise ValueError(f"there is no scene template {template_id!r} any more")
        notes = notes or f"From the template {template.label}"
        work, work_version, created = self.works.create_from_file(
            self.principal,
            category_id,
            name,
            template.path,
            dcc=template.dcc,
            notes=notes,
            template={"id": template.id, "scope": template.scope, "label": template.label},
            before_claim=self._new_work_version_pre_hooks(name, notes),
        )
        self._after_new_work_version(work_version)
        return work, work_version, created

    def _new_work_version_pre_hooks(self, name: str, notes: str) -> Callable[[str, str], None]:
        """The new_work_version pre hooks of a file copied in, run once its work (or the
        category a new work goes in) and DCC are known, before anything is written."""

        def run(target_id: str, dcc: str) -> None:
            found = self.index.find(target_id)
            # A live work names itself (as for any new work version); a new one by its name.
            info = {} if found is not None and found.kind == "work" else {"work": name}
            self._pre_hooks("work_version", "new_work_version", target_id, dcc, notes=notes, **info)

        return run

    def continue_from(self, work_version_id: str, notes: str = "") -> Record:
        """Save an old work version as the next one of its work (``derived_from`` it), a
        verified copy of its file or folder (TM5-160). Hooks and Auto-send latest apply as
        for any new work version."""
        self.authorize("read", work_version_id)
        old = self.ctx.get(work_version_id, "work_version")
        self._pre_hooks("work_version", "new_work_version", old.parent_id or "", notes=notes)
        record = self.works.continue_from(self.principal, work_version_id, notes)
        self._after_new_work_version(record)
        return record

    def record_info(self, record_id: str) -> dict[str, Any]:
        """Everything about a record for the Info view (``engine.record_info``): envelope,
        body, meta, who wrote it (actor, seq, the writer's clock), its annotation history,
        the records it names and where it is on disk."""
        from tik_manager5.engine.record_info import record_info

        return record_info(self.ctx, self.get(record_id))

    def publish_snapshot(
        self,
        work_version_id: str,
        notes: str,
        validations: Iterable[Mapping[str, Any]] | None = None,
        role: str = "snapshot",
    ) -> Record:
        """TM4's Publish Snapshot: publish the work version's file or folder as it is, with
        no DCC. Notes are required; the category's publish gates apply, and so do the
        pre-publish hooks (TM5-170). ``role`` names the element (``snapshot``; Trigger's
        data streams name their kind, ``weights``)."""
        if not isinstance(role, str) or not role.strip():
            raise ValueError("a snapshot's element needs a role")
        self._pre_hooks("publish_version", "publish", work_version_id, notes=notes)
        record = self.works.publish_snapshot(
            self.principal,
            self.publishing,
            work_version_id,
            notes,
            validations=validations,
            **self._required(validations, work_version_id),
            role=role.strip(),
        )
        self._after_publish(record)
        return record

    def direct_publish(
        self,
        category_id: str,
        name: str,
        file_path: str | os.PathLike[str],
        notes: str,
        dcc: str | None = None,
        vendor: str = "",
        validations: Iterable[Mapping[str, Any]] | None = None,
    ) -> tuple[Record, Record, Record]:
        """TM4's Direct Publish: a file or folder becomes a work version and its snapshot
        publish in one step. Returns ``(work, work_version, publish_version)``. Notes are
        checked before anything is copied. A caller that ran the checks that need no DCC
        (``standalone.validate_file``: the category's validators, or the selected publish
        workflow's when a workflow file is selected) passes them as ``validations``, and
        holds the project lock."""
        if not isinstance(notes, str) or not notes.strip():
            raise ValueError("say what this delivery is: a direct publish needs notes")
        work, work_version, _created = self.create_work_from_file(
            category_id, name, file_path, dcc=dcc, notes=notes, vendor=vendor
        )
        return work, work_version, self.publish_snapshot(work_version.id, notes, validations)

    def rename_work(self, work_id: str, label: str) -> Record:
        """A label annotation; the work's folder and files keep their names."""
        return self.projects.rename_work(self.principal, work_id, label)

    def delete_work(self, work_id: str, reason: str = "") -> Record:
        """Delete a work. Your own work with nothing published needs
        ``write_work_versions``; someone else's, or published work, needs ``delete``
        (TM4: an admin's)."""
        return self.projects.delete_work(self.principal, work_id, reason)

    def restore_work(self, work_id: str, with_parents: bool = False) -> Record:
        return self.projects.restore_work(self.principal, work_id, with_parents)

    def omit(self, record_id: str, reason: str = "") -> Record:
        """Omit a task, work or publish (TM5-147): TM4's soft hide, a ``status`` annotation.
        The author of a work omits it with ``write_work_versions``; anyone else needs
        ``review``. ``reason`` is kept as a note."""
        return self.projects.omit(self.principal, record_id, reason)

    def revive(self, record_id: str) -> Record:
        """Undo ``omit``. Deleting and restoring are separate (``delete``, ``restore``)."""
        return self.projects.revive_omitted(self.principal, record_id)

    def omitted(self, record_id: str) -> dict[str, Any] | None:
        """``{by, at, reason}`` when the record is omitted, else None."""
        from tik_manager5.engine.omit import omitted_info

        self.authorize("read", record_id)
        return omitted_info(self.index, record_id)

    def delete_version(self, record_id: str, reason: str = "") -> Record:
        """Delete a work version or publish version (an annotation; files stay). Your own
        unpublished work version needs ``write_work_versions``; anything published needs
        ``publish``."""
        record = self.projects.delete_version(self.principal, record_id, reason)
        self._refresh_stable_paths_of(record_id)
        return record

    def restore_version(self, record_id: str, with_parents: bool = False) -> Record:
        record = self.projects.restore_version(self.principal, record_id, with_parents)
        self._refresh_stable_paths_of(record_id)
        return record

    def _refresh_stable_paths_of(self, record_id: str) -> None:
        # LIVE and PROMOTED skip a deleted publish version (as ``resolve`` does): rewrite
        # them now, not at the next move. The pointers stay, so a restore brings it back.
        target = self.index.find(record_id)
        if target is None or target.kind != "publish_version":
            return
        for problem in self.publishing.refresh_stable_paths(target.parent_id or ""):
            _log.warning("stable paths after deleting or restoring %s: %s", record_id, problem)

    def add_note(self, record_id: str, text: str) -> Record:
        """Edit a work version's or publish version's notes (a note annotation; a log)."""
        return self.projects.add_note(self.principal, record_id, text)

    def replace_thumbnail(
        self, version_id: str, source_path: str | os.PathLike[str], source: str = "file"
    ) -> Record:
        """Make the image at ``source_path`` a work or publish version's thumbnail (TM5-151):
        copied in beside the original, named by a ``thumbnail`` annotation. ``source`` is
        ``viewport``, ``screen`` or ``file``. The author, or anyone with ``review``."""
        from tik_manager5.engine.thumbnails import replace_thumbnail

        return replace_thumbnail(self, version_id, source_path, source)

    def thumbnail_history(self, version_id: str) -> list[dict[str, Any]]:
        """Every thumbnail the version had, current first: ``{path, by, at, source,
        current}``."""
        from tik_manager5.engine.thumbnails import thumbnail_history

        self.authorize("read", version_id)
        return thumbnail_history(self.index, self.index.get(version_id))

    def new_preview_folder(self, version_id: str) -> Path:
        """A new, empty folder for one preview run of a version (TM5-152)."""
        from tik_manager5.engine.previews import new_preview_folder

        return new_preview_folder(self, version_id)

    def record_preview(
        self,
        version_id: str,
        folder: str | os.PathLike[str],
        elements: Iterable[tuple[str, str | os.PathLike[str]]],
        *,
        label: str = "",
        settings: Mapping[str, Any] | None = None,
        modified: bool = False,
    ) -> Record:
        """Hash what a preview run wrote into ``folder`` and record it on the version."""
        from tik_manager5.engine.previews import record_preview

        return record_preview(
            self, version_id, folder, elements, label=label, settings=settings, modified=modified
        )

    def previews_of(self, version_id: str) -> list[dict[str, Any]]:
        """The version's previews, newest first (see ``engine.previews.previews_of``)."""
        from tik_manager5.engine.previews import previews_of

        self.authorize("read", version_id)
        return previews_of(self.index, self.index.get(version_id))

    # Artist review (TM5-200) --------------------------------------------------------
    def send_to_review(
        self,
        version_id: str,
        note: str = "",
        *,
        preview: str | None = None,
        reviewers: Iterable[str] = (),
        answered: Iterable[str] = (),
    ) -> Record:
        """Send a work or publish version for review (``engine.reviews.send``). Returns the
        ``review`` record: the open one when the version is already in review."""
        from tik_manager5.engine import reviews

        return reviews.send(
            self, version_id, note, preview=preview, reviewers=reviewers, answered=answered
        )

    def withdraw_review(self, version_id: str) -> Record:
        """Take a version back out of review."""
        from tik_manager5.engine import reviews

        return reviews.withdraw(self, version_id)

    def decide_review(
        self, version_id: str, state: str, note: str = "", *, task_done: bool = False
    ) -> Record:
        """Decide on a version sent for review, ``approved`` or ``retake``
        (``engine.reviews.decide``). Returns the annotation."""
        from tik_manager5.engine import reviews

        return reviews.decide(self, version_id, state, note, task_done=task_done)

    def add_review_note(
        self,
        review_id: str,
        text: str = "",
        *,
        media: int | None = None,
        media_frame: int | None = None,
        media_frame_to: int | None = None,
        strokes: list[dict] | None = None,
        image: str | os.PathLike[str] | None = None,
        reply_to: str | None = None,
    ) -> Record:
        """Write a note, a drawing or a reply on a review (``engine.reviews.add_note``)."""
        from tik_manager5.engine import reviews

        return reviews.add_note(
            self,
            review_id,
            text,
            media=media,
            media_frame=media_frame,
            media_frame_to=media_frame_to,
            strokes=strokes,
            image=image,
            reply_to=reply_to,
        )

    def resolve_review_notes(
        self, note_ids: Iterable[str], by: str | None = None, *, reopen: bool = False
    ) -> list[Record]:
        """Tick notes as answered by the version ``by`` (None: by hand), or reopen them."""
        from tik_manager5.engine import reviews

        return reviews.resolve(self, note_ids, by, reopen=reopen)

    def delete_review_note(self, note_id: str) -> Record:
        """Delete a note on a review: its author, or anyone with ``create_structure``."""
        from tik_manager5.engine import reviews

        return reviews.delete_note(self, note_id)

    def reviews_of(self, version_id: str) -> list[dict[str, Any]]:
        """The version's reviews with their notes, newest first
        (``engine.reviews.reviews_of``)."""
        from tik_manager5.engine import reviews

        self.authorize("read", version_id)
        return reviews.reviews_of(self, version_id)

    def open_review_notes(self, work_id: str) -> list[dict[str, Any]]:
        """The review notes nobody answered yet on a work's versions and its publish."""
        from tik_manager5.engine import reviews

        self.authorize("read", work_id)
        return reviews.open_notes(self, work_id)

    def review_queue(self) -> list[dict[str, Any]]:
        """The versions waiting for this person's review (``engine.reviews.queue``)."""
        from tik_manager5.engine import reviews

        return reviews.queue(self)

    def review_summary(self, version_id: str) -> dict[str, Any] | None:
        """The version's review state and note counts; None when it was never sent."""
        from tik_manager5.engine import reviews

        self.authorize("read", version_id)
        return reviews.summary(self, version_id)

    def history(self, record_id: str) -> list[dict[str, Any]]:
        """Who changed what on this record, from which machine, in causal order (TM5-125)."""
        from tik_manager5.engine.history import history

        return history(self, record_id)

    def notes_of(self, record_id: str) -> list[dict[str, Any]]:
        return self.projects.notes_of(self.principal, record_id)

    def current_notes(self, record: Record) -> str:
        return self.projects.current_notes(record)

    def set_live_publish_version(self, publish_version_id: str, reason: str = "") -> Record:
        """Make this the live publish version of its publish, forward or back (TM4's Set
        Live), recording who did it and why first."""
        return self.publishing.set_live(publish_version_id, self.principal, reason)

    def subproject_type(self, subproject_id: str) -> str:
        """The current type: a ``subproject_type`` annotation, else the one it was made with."""
        self.authorize("read", subproject_id)
        record = self.ctx.get(subproject_id)
        return self.index.value(
            subproject_id, "subproject_type", record.body.get("subproject_type", "")
        )

    # Metadata (TM4's fps, resolution, frame range... inherited down the tree) -------------
    def metadata(self, record_id: str) -> ResolvedMetadata:
        """The metadata ``record_id`` sees: for each key, the value of the nearest record up
        the tree that sets it, and which record that is. A category, work or version sees
        its task's. ``.values`` is the plain ``{key: value}`` a DCC applies."""
        return self._metadata.resolve(self.principal, record_id)

    def preflight(
        self, record_id: str, scene: Mapping[str, Any], action: str = "save"
    ) -> list[Any]:
        """TM4's metadata pre-checks, before ``action`` (TM5-153): what in the open scene
        (``scene``: ``dcc``, ``dcc_version``, ``fps``, ``ranges``, ``single_range``)
        differs from the metadata ``record_id`` sees, as
        ``tik_manager5.engine.preflight.Finding``s. The project's ``checks`` settings say
        which warn, block or are off. A work (or work version) also says when it was
        last saved in a newer version of the DCC."""
        from tik_manager5.engine import launch
        from tik_manager5.engine.preflight import preflight

        values = dict(self.metadata(record_id).values)
        profile = None
        try:
            resolved = self.settings()
            policies = dict(resolved.section("checks"))
        except Exception:  # a broken settings read never stops a save
            resolved, policies = None, {}
        if resolved is not None and os.environ.get(launch.PROFILE_ENV):
            # The launch profile this DCC was started with (TM5-174) constrains its version
            # when the metadata pins none, as it did when the hub picked the executable.
            profiles = launch.profiles_from(resolved.section("launch"))
            profile = launch.find_profile(profiles, os.environ.get(launch.PROFILE_ENV))
        record = self.index.get(record_id)
        work = None
        if record.kind == "work":
            work = record
        elif record.kind == "work_version":
            work = self.index.find(record.parent_id or "")
        saved = ""
        if work is not None:
            found = self.index.work_versions(work.id)
            if found:
                saved = str(found[-1].body.get("dcc_version") or "")
        dcc = str(scene.get("dcc") or "")
        return preflight(
            values,
            scene,
            policies=policies,
            work_dcc_version=saved,
            action=action,
            profile_version=launch.version_constraint({}, dcc, profile) if profile else "",
        )

    def set_metadata(self, record_id: str, key: str, value: Any) -> Record:
        """Set (override) ``key`` on a project, subproject or task: a ``metadata.<key>``
        annotation. Keys TM4 defines must match their type; custom keys take any JSON value."""
        return self._metadata.set(self.principal, record_id, key, value)

    def set_metadata_text(self, record_id: str, key: str, text: str) -> Record:
        """``set_metadata`` from typed text (``25``, ``1920x1080``, ``true``...)."""
        return self._metadata.set_text(self.principal, record_id, key, text)

    def unset_metadata(self, record_id: str, key: str) -> Record:
        """Drop this record's own value of ``key`` so it inherits again."""
        return self._metadata.unset(self.principal, record_id, key)

    # Conflicts (concurrent edits; docs/decisions/0003) ------------------------------------
    def conflicts(
        self, record_id: str | None = None, *, subtree: bool = False
    ) -> list[FieldConflict]:
        """Fields edited at the same time by people who had not seen each other's change:
        every competing value, who wrote it and which one is shown. For ``record_id`` (with
        ``subtree``, also everything under it), or the whole project when it is None."""
        return self._conflicts.list(self.principal, record_id, subtree=subtree)

    def resolve_conflict(self, target_id: str, field: str, annotation_id: str) -> Record:
        """Keep one competing value (``annotation_id``, one of ``conflicts``' values): an
        ordinary annotation of that value, which supersedes all of them. Raises
        ``NotConflicted`` when it is no longer a competing value."""
        return self._conflicts.resolve(self.principal, target_id, field, annotation_id)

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

    # Work versions ---------------------------------------------------------
    def new_work_version(
        self,
        work_id: str,
        handler: SceneHandler,
        notes: str = "",
        derived_from: str | OpenContext | None = None,
        *,
        file_format: str | None = None,
        from_publish_version: str | None = None,
        selection: bool = False,
        ingested_from: Mapping[str, Any] | None = None,
        ingested: Iterable[str] = (),
    ) -> Record:
        """Save the open scene as the next work version (TM4's Increment Version).
        ``from_publish_version``: the scene is that publish version's source (TM5-115).
        ``selection``: save only what is selected (Export Selection as Work, TM5-150).
        ``ingested_from``: ``{path, sha256, host}`` of the scene Ingest Version took in
        (TM5-155). ``ingested``: what was brought in through Tik Manager while the scene
        was not a work version yet (TM5-175); the inputs carry ``derived_from``'s too.

        Pre hooks (TM5-170) run before the number is claimed and may veto it (``Veto``);
        post hooks get the record."""
        self._pre_hooks("work_version", "new_work_version", work_id, notes=notes)
        record = self.work_versions.new_work_version(
            work_id,
            self.principal,
            handler,
            notes,
            derived_from,
            file_format=file_format,
            from_publish_version=from_publish_version,
            selection=selection,
            ingested_from=ingested_from,
            ingested=ingested,
        )
        self._after_new_work_version(record)
        return record

    def _after_new_work_version(self, record: Record) -> None:
        """What follows every new work version, however it was made: the post hooks, then
        Auto-send latest."""
        self._post_hooks(record, "new_work_version")
        self._auto_send(record)

    def _auto_send(self, record: Record) -> None:
        """Auto-send latest (decision 0014): queue a send of a work version saved on this
        machine; a worker here sends it in the background. Never fails the save."""
        if record.body.get("storage") != "local":
            return
        try:
            if self.localization().auto_send_latest:
                self.queue_transfers("send", [record.id])
        except Exception as exc:  # noqa: BLE001 - the save is done; the send can wait
            _log.debug("could not queue the send of %s: %s", record.id, exc)

    def save(self, work_version_id: str, handler: SceneHandler) -> Record:
        """Save over a work version (its author's, published or not: decision 0018). The
        new scene hash goes in a ``scene_sha256`` annotation, so the work version stays
        sealed (TM5-106). Pre hooks may veto the save; post hooks get the work version
        (TM5-170)."""
        from tik_manager5.engine.publishing import current_scene_sha256

        self._pre_hooks("work_version", "save", work_version_id)
        record = self.work_versions.save(work_version_id, self.principal, handler)
        sha = current_scene_sha256(self.ctx, record)
        if sha:
            self.projects.annotate(
                self.principal, work_version_id, "scene_sha256", sha, reserved=True
            )
        self._post_hooks(record, "save")
        return record

    def record_checks(
        self,
        work_version_id: str,
        results: Iterable[Mapping[str, Any]],
        scene_sha256: str | None = None,
    ) -> Record:
        """Record what the fast validators found after a save (TM5-108, validate while you
        work): a ``checks`` annotation ``{scene_sha256, results, issues}``. Advisory: it
        never blocks anything; the hub shows "3 issues" on the work version while the
        scene is still the one checked."""
        results = [dict(r) for r in results]
        issues = sum(1 for r in results if r.get("state") in ("failed", "warning"))
        value = {"scene_sha256": scene_sha256, "results": results, "issues": issues}
        return self.projects.annotate(
            self.principal, work_version_id, "checks", value, reserved=True
        )

    # Hooks (TM5-170) ---------------------------------------------------------
    def _hook_event(
        self,
        record_kind: str,
        action: str,
        phase: str,
        target_id: str,
        dcc: str = "",
        **info: Any,
    ) -> HookEvent:
        """An event with what is cheap to know: the work, its category and DCC. ``dcc``
        is the DCC when the target is not under a work yet (a work about to be created)."""
        found = self.index.find(target_id) if target_id else None
        work = found
        if found is not None and found.kind in ("work_version", "publish_version"):
            info.setdefault("number", found.body.get("number"))
            if found.kind == "work_version":
                info.setdefault("work_version_id", found.id)
            else:
                info.setdefault("work_version_id", found.body.get("work_version_id"))
            parent = self.index.find(found.parent_id or "")
            if parent is not None and parent.kind == "publish":
                parent = self.index.find(str(parent.body.get("work_id") or parent.parent_id or ""))
            work = parent
        if work is not None and work.kind == "work":
            dcc = str(work.body.get("dcc") or "")
            info.setdefault("work_id", work.id)
            info.setdefault("work", self.index.label(work.id))
            category = self.index.find(work.parent_id or "")
            if category is not None:
                info.setdefault("category", self.index.label(category.id))
        return HookEvent(
            record_kind=record_kind,
            action=action,
            phase=phase,
            target_id=target_id,
            principal=self.principal.id,
            dcc=dcc,
            info=info,
            engine=self,
        )

    def _pin_post_hooks(
        self, workflow: Mapping[str, Any] | None, work_version_id: str
    ) -> Mapping[str, Any] | None:
        if workflow is None:
            return None
        dcc = self._hook_event("publish_version", "publish", "pre", work_version_id).dcc
        pins = self.hooks.pins("publish_version", "publish", "post", dcc or None)
        return {**workflow, "post_hooks": pins} if pins else workflow

    def _pre_hooks(
        self, record_kind: str, action: str, target_id: str, dcc: str = "", **info: Any
    ) -> None:
        """Run the pre hooks; a ``Veto`` propagates before anything is claimed."""
        if not self.hooks.subscribed(record_kind, action, "pre"):
            return
        self.hooks.pre(self._hook_event(record_kind, action, "pre", target_id, dcc, **info))

    def _post_hooks(self, record: Record, action: str) -> list[HookOutcome]:
        """Run the post hooks on a written record, record what they did on it (a ``hooks``
        annotation, pinned by version and hash) and keep their lines for the artist."""
        if record.kind == "work_version":
            self.hook_messages = []
        event = self._hook_event(record.kind, action, "post", record.id)
        event = dataclasses.replace(event, record=record)
        outcomes = self.hooks.post(event)
        if record.kind == "work_version":
            self.hook_messages = [o.line for o in outcomes if o.line]
        if outcomes:
            try:
                self.projects.annotate(
                    self.principal,
                    record.id,
                    "hooks",
                    {"action": action, "ran": [o.to_dict() for o in outcomes]},
                    reserved=True,
                )
            except Exception as exc:  # noqa: BLE001 - the record stands either way
                _log.warning("could not record the hooks of %s: %s", record.id, exc)
        return outcomes

    def scene_changed(self, work_version_id: str) -> bool:
        """True when the work version's scene file is not what was saved: publish from a
        new work version instead (``commit_publish`` refuses this one)."""
        return self.work_versions.scene_changed(work_version_id, self.principal)

    def open_work_version(self, work_version_id: str) -> OpenContext:
        """Where the scene is, for this machine. Raises ``FileUnreachable`` (with the
        reason) when it is on another machine, not here yet or lost (decision 0014)."""
        opened = self.work_versions.open_work_version(work_version_id, self.principal)
        found = self.local.locate(work_version_id)
        if found.where in ("elsewhere", "not_here_yet", "lost"):
            from tik_manager5.localization.storage import FileUnreachable

            raise FileUnreachable(found.reason)
        if found.where == "origin" and not found.local_copy and self._pull_on_open():
            # Pull on open (decision 0014): a remote artist never opens a scene over a VPN.
            try:
                self.make_available([work_version_id])
                opened = self.work_versions.open_work_version(work_version_id, self.principal)
            except Exception as exc:  # noqa: BLE001 - the studio's file still opens
                _log.info("could not make v%03d available here: %s", opened.number, exc)
        return opened

    def _pull_on_open(self) -> bool:
        found = self.localization()
        return bool(found.enabled and found.pull_on_open and found.cache_works)

    # Local files (decision 0014): Make Available Locally, Free Local Space ----------
    def make_available(
        self, ids: Iterable[str], progress=None, *, with_dependencies: bool = False
    ) -> list[Any]:
        """Make Available Locally: copy versions (or every work under a task...) from the
        studio into this machine's Local Cache Folder, verified by sha256.
        ``with_dependencies`` adds every version each work version or publish version named
        depends on (``dependency_closure``; deleted and purged ones are left out)."""
        from tik_manager5.localization.files import pull

        ids = list(ids)
        if with_dependencies:
            ids += self.dependency_ids(ids)
        return pull(self, list(dict.fromkeys(ids)), progress)

    def dependency_ids(self, ids: Iterable[str]) -> list[str]:
        """The versions the work versions and publish versions among ``ids`` depend on,
        each once (their dependency closures, deleted and purged ones left out)."""
        out: list[str] = []
        for record_id in ids:
            record = self.index.find(record_id)
            if record is None or record.kind not in ("work_version", "publish_version"):
                continue
            closure = self.dependency_closure(record_id, files=False)
            out += [n["id"] for n in closure["records"] if not (n["deleted"] or n["purged"])]
        return list(dict.fromkeys(out))

    def free_local_space(
        self,
        paths: Iterable[str] | None = None,
        *,
        dry_run: bool = True,
        limit_gb: float | None = None,
        include_deleted_unsent: bool = False,
    ) -> list[Any]:
        """Free Local Space: with ``dry_run`` the plan (every local copy, what would happen
        and why); else remove the planned copies (only ``paths`` when given)."""
        from tik_manager5.localization import files

        if dry_run:
            return files.clean_plan(
                self, limit_gb=limit_gb, include_deleted_unsent=include_deleted_unsent
            )
        return files.clean(
            self, paths, limit_gb=limit_gb, include_deleted_unsent=include_deleted_unsent
        )

    def verify_local(self) -> list[dict[str, Any]]:
        """Re-hash this machine's local copies; the problems found."""
        from tik_manager5.localization.files import verify

        return verify(self)

    def relink_local(self) -> int:
        """After moving the Local Cache Folder: find this project's local copies again."""
        from tik_manager5.localization.files import relink

        return relink(self)

    def unsent_report(self) -> list[dict[str, Any]]:
        """The Unsent Work report: per artist and machine, versions never sent."""
        from tik_manager5.localization.files import unsent_report

        return unsent_report(self)

    # The transfer queue (TM5-137) ---------------------------------------------------
    def queue_transfers(self, kind: str, record_ids: Iterable[str]) -> list[Any]:
        """Queue sends (``kind`` ``send``) or pulls (``pull``) on this machine's transfer
        queue; any worker here (the hub, a DCC, ``tik local run``) runs them. Each id is
        checked now: a send needs the version's owner, a pull needs ``read_files``."""
        from tik_manager5.localization.send import _authorize_send

        area = self.local_area()
        if area is None:
            raise ValueError("Localization is off for this project; nothing is queued.")
        ids = list(record_ids)
        for record_id in ids:
            if kind == "send":
                _authorize_send(self, self.ctx.get(record_id))
            else:
                self.authorize("read_files", record_id)
        return self.local.queue().enqueue(area.project_id, str(self.project_root), kind, ids)

    def transfer_jobs(self, states: Iterable[str] | None = None) -> list[Any]:
        """This project's transfer jobs on this machine, oldest first."""
        area = self.local_area()
        if area is None:
            return []
        return self.local.queue().jobs(area.project_id, states)

    def run_transfers(self, **options: Any) -> list[dict[str, Any]]:
        """Work this project's transfer queue here (``localization.queue.run_jobs``)."""
        from tik_manager5.localization.queue import run_jobs

        return run_jobs(self, **options)

    def queue_unsent(self, *, latest_only: bool = False) -> list[Any]:
        """Queue a send of this person's versions only on this machine: every one, or with
        ``latest_only`` the newest work version of each work (Auto-send latest)."""
        mine = [
            r
            for r in self.unsent_versions(self.ctx.host)
            if (r.body.get("author") or r.created_by) == self.principal.id
        ]
        if latest_only:
            newest: dict[str, Record] = {}
            for record in mine:
                if record.kind != "work_version":
                    continue
                held = newest.get(record.parent_id or "")
                if held is None or int(record.body.get("number", 0)) > int(
                    held.body.get("number", 0)
                ):
                    newest[record.parent_id or ""] = record
            mine = list(newest.values())
        if not mine:
            return []
        return self.queue_transfers("send", [r.id for r in mine])

    def unsent_summary(self) -> dict[str, Any]:
        """This person's versions only on this machine: count, size, oldest, level."""
        return self.local.unsent_summary()

    def context_for_path(
        self, abs_path: str | os.PathLike[str], *, refresh: bool = True
    ) -> OpenContext | None:
        """The work version whose scene file is ``abs_path``, or None. An indexed lookup.
        A path outside the project root as given is tried through links and the path
        roots (``root_map``), so a remounted or other-OS project is still recognised.

        The index catches up at most once, on a miss; ``refresh=False`` for a caller
        that just caught it up."""
        work_versions = self.work_versions
        rel = work_versions.rel_for_path(abs_path)
        if rel is not None:
            found = work_versions.context_for_rel(rel, self.principal, refresh=refresh)
            if found is not None:
                return found
        mapped = work_versions.rel_for_path(abs_path, self.root_map())
        if mapped is None:
            return None
        # The first lookup already caught the index up when it reached it.
        return work_versions.context_for_rel(
            mapped, self.principal, refresh=refresh and rel is None
        )

    def item_at(self, abs_path: str | os.PathLike[str]) -> dict[str, Any] | None:
        """What Tik Manager item the file ``abs_path`` belongs to: ``{kind, id, work_id,
        publish_id, number, frozen, published}``, ``kind`` ``work_version`` (its scene, or a
        file inside a work version saved as a folder) or ``publish_version`` (one of its
        elements, or a file inside one); ``{kind: "project"}`` for any other path inside the
        project; None outside it. For a tool that writes files by its own naming (an
        increment, a Save As), so it never leaves a file beside a work or inside a publish."""
        rel = self.work_versions.rel_for_path(abs_path)
        if rel is None:
            return None
        refreshed = False
        for candidate in [rel] + [p.as_posix() for p in PurePosixPath(rel).parents][:-1]:
            opened = self.work_versions.context_for_rel(
                candidate, self.principal, refresh=not refreshed
            )
            refreshed = True
            if opened is not None:
                return {
                    "kind": "work_version",
                    "id": opened.work_version_id,
                    "work_id": opened.work_id,
                    "publish_id": None,
                    "number": opened.number,
                    "frozen": self.is_frozen(opened.work_version_id),
                    "published": self.is_published(opened.work_version_id),
                }
        from tik_manager5.engine.publishing import inputs_from_paths

        published = inputs_from_paths(self.ctx, [str(abs_path)])
        if published:
            version = self.index.get(published[0])
            publish = self.index.get(version.parent_id or "")
            return {
                "kind": "publish_version",
                "id": version.id,
                "work_id": publish.parent_id,
                "publish_id": publish.id,
                "number": int(version.body.get("number", 0)),
                "frozen": True,
                "published": True,
            }
        return {"kind": "project"}

    def root_map(self) -> RootMap:
        """The projects root on each OS (the ``paths`` settings), for this machine."""
        try:
            return self.settings().root_map()
        except Exception:  # noqa: BLE001 - unreadable settings: no aliases, not a failure
            return RootMap()

    def is_frozen(self, work_version_id: str) -> bool:
        """True once a publish depends on the work version's file (it holds no copy of the
        scene): ``save`` over it is refused (decision 0018)."""
        return self.work_versions.is_frozen(work_version_id, self.principal)

    def increment_reason(self, work_version_id: str) -> str:
        """Why ``save`` over the work version would be refused; empty when it would not."""
        return self.work_versions.increment_reason(work_version_id, self.principal)

    def is_published(self, work_version_id: str) -> bool:
        """True when the work version, as it was last saved, is published."""
        return self.work_versions.is_published(work_version_id, self.principal)

    def publishes_as_saved(self, work_version_id: str) -> list[Record]:
        """The publish versions made from the work version as it was last saved."""
        return self.work_versions.publishes_as_saved(work_version_id, self.principal)

    def latest_work_version(self, work_id: str, *, reachable: bool = False) -> Record | None:
        """The newest work version; with ``reachable`` the newest this machine can open
        (decision 0014: a newer one may be on another machine, not sent yet)."""
        if reachable:
            self.authorize("read", work_id)
            return self.local.latest_reachable(work_id)[0]
        return self.work_versions.latest(work_id, self.principal)

    def abandoned_claims(
        self, work_id: str | None = None, *, stale_after: timedelta = timedelta(hours=1)
    ) -> list[Claim]:
        return self.work_versions.abandoned_claims(self.principal, work_id, stale_after=stale_after)

    # Publishing ------------------------------------------------------------
    def publish_of(self, work_id: str) -> Record | None:
        """The work's publish (created on its first publish), or None."""
        self.authorize("read", work_id)
        self.ctx.get(work_id, "work")
        return self.publishing.publish_of(work_id)

    def prepare_publish(self, work_version_id: str, *, hooks: bool = True) -> PublishTicket:
        """Claim the next publish version number. Pre-publish hooks run first and may veto
        it (TM5-170); ``hooks=False`` when a publish workflow already ran them as action
        steps."""
        if hooks:
            self._pre_hooks("publish_version", "publish", work_version_id)
        return self.publishing.prepare_publish(work_version_id, self.principal)

    def commit_publish(
        self,
        ticket: PublishTicket,
        elements,
        entry_role: str,
        inputs: Iterable[str] | None = None,
        notes: str = "",
        workflow: Mapping[str, Any] | None = None,
        submission: Mapping[str, Any] | None = None,
        validations: Iterable[Mapping[str, Any]] | None = None,
        thumbnail: str | os.PathLike[str] | None = None,
    ) -> Record:
        """Commit a prepared publish. ``thumbnail`` (an image) is kept in the package,
        else the work version's thumbnail is. ``workflow`` is the publish workflow's provenance
        (``tik_manager5.workflows.WorkflowRunResult.provenance()``), recorded on the publish
        version; ``submission`` the accepted submission it came from (``tik_manager5.inbox``);
        ``validations`` the validators' results, checked against the validators this
        publish must show (:meth:`required_validations`) and recorded. The post-publish hooks
        that will run are pinned in the workflow provenance (``post_hooks``, TM5-170)."""
        workflow = self._pin_post_hooks(workflow, ticket.work_version_id)
        record = self.publishing.commit_publish(
            ticket,
            self.principal,
            elements,
            entry_role,
            inputs,
            notes,
            workflow=workflow,
            submission=submission,
            validations=validations,
            **self._required(validations, ticket.work_version_id),
            thumbnail=thumbnail,
        )
        self._after_publish(record)
        return record

    def publish(
        self,
        work_version_id: str,
        elements: Any | Callable[[Path], Any],
        entry_role: str,
        inputs: Iterable[str] | None = None,
        notes: str = "",
        workflow: Mapping[str, Any] | None = None,
        submission: Mapping[str, Any] | None = None,
        validations: Iterable[Mapping[str, Any]] | None = None,
        thumbnail: str | os.PathLike[str] | None = None,
    ) -> Record:
        """Publish a work version into its work's publish; returns the publish version.
        ``validations`` and ``thumbnail`` as for :meth:`commit_publish`. Pre-publish hooks
        run before the number is claimed and may veto it (TM5-170)."""
        self._pre_hooks("publish_version", "publish", work_version_id)
        record = self.publishing.publish(
            work_version_id,
            self.principal,
            elements,
            entry_role,
            inputs,
            notes,
            workflow=workflow,
            submission=submission,
            validations=validations,
            **self._required(validations, work_version_id),
            thumbnail=thumbnail,
        )
        self._after_publish(record)
        return record

    def category_definition_of(self, category_id: str) -> dict[str, Any]:
        """The definition of a category (its type, ``validations`` and ``extracts``); {}
        for a category nobody defined."""
        category = self.ctx.get(category_id, "category")
        name = self.ctx.category_path_names(category)[2]
        found = self.settings().section("categories").get(name)
        return dict(found) if isinstance(found, Mapping) else {}

    def category_definition(self, work_version_id: str) -> dict[str, Any]:
        """The definition of the category a work version is published under (its type,
        ``validations`` and ``extracts``), from the project's, studio's or default
        categories; {} for a category nobody defined."""
        work_version = self.ctx.get(work_version_id, "work_version")
        work = self.ctx.get(work_version.parent_id or "", "work")
        category = self.ctx.work_path_names(work)[2]
        found = self.settings().section("categories").get(category)
        return dict(found) if isinstance(found, Mapping) else {}

    def expected_publish_number(self, work_version_id: str) -> int:
        """About which publish version number the next publish of this work version gets
        (never reserved; the number is claimed when the publish writes files)."""
        return self.publishing.expected_number(work_version_id)

    def _required(self, validations, work_version_id: str) -> dict[str, Any]:
        # A publish that ran no validation (a file published from the hub, the CLI, an
        # ingest) is not held to the required validators; one that did must show them.
        if validations is None:
            return {}
        names, source = self.required_of(self._category_id_of(work_version_id))
        return {"required": names, "required_source": source}

    def _category_id_of(self, work_version_id: str) -> str:
        work_version = self.ctx.get(work_version_id, "work_version")
        return self.ctx.get(work_version.parent_id or "", "work").parent_id or ""

    def required_validations(self, work_version_id: str) -> list[str]:
        """The validators a publish of this work version must show results for: the
        validator steps of the workflow file its category's publishes run, else the
        category's ``validations``. A workflow named for one run changes nothing here."""
        return self.required_of(self._category_id_of(work_version_id))[0]

    def required_source(self, work_version_id: str) -> str:
        """What asks for :meth:`required_validations`: ``"publish workflow"`` or
        ``"category"``."""
        return self.required_of(self._category_id_of(work_version_id))[1]

    def required_of(self, category_id: str) -> tuple[list[str], str]:
        """``(required validators, what asks for them)`` for a category's publishes. A
        step that does not say it is a validator (no ``kind``) is not required."""
        workflow = self.publish_workflow_of(category_id)
        if workflow is None:
            definition = self.category_definition_of(category_id)
            return list(definition.get("validations") or []), "category"
        names = dict.fromkeys(s.plugin for s in workflow.steps if s.kind == "validator")
        return list(names), "publish workflow"

    def publish_workflow_of(self, category_id: str) -> Any | None:
        """The workflow file the ``publish_workflow`` metadata selects for a category
        (``tik_manager5.workflows.Workflow``). None when it selects none, or one that is
        missing or cannot be used, or when the metadata cannot be read (the DCC bridge
        publishes with the category then)."""
        from tik_manager5.workflows import library_for

        try:
            metadata = self.metadata(category_id).values
            library = library_for(self)
            selection = library.select(metadata, self.index.label(category_id))
            return None if selection.builtin else library.load(selection.name)
        except Exception as exc:  # noqa: BLE001 - the category's list still holds the gate
            _log.warning("the category's validations are required instead: %s", exc)
            return None

    def _after_publish(self, record: Record) -> None:
        self.publish_messages = []
        self._send_source(record)
        if self.publishing.unsent(record):
            # A cached publish version (decision 0014): tracker posts and the other hooks
            # wait until its package is at the studio; the send runs them.
            number = int(record.body.get("number", 0))
            self.publish_messages.append(
                f"Publish v{number:03d} is on this machine; tracker posts and live wait "
                "until it is sent to the studio."
            )
            return
        # Studio and project post-publish hooks (TM5-170) first: they get the record.
        for outcome in self._post_hooks(record, "publish"):
            if outcome.line:
                self.publish_messages.append(outcome.line)
        for hook in list(self.publish_hooks):
            try:
                line = hook(self, record)
            except Exception as exc:  # noqa: BLE001 - the publish is committed; say so, go on
                _log.warning("publish hook %r failed: %s", hook, exc, exc_info=True)
                line = f"{getattr(hook, '__name__', 'a publish hook')} failed: {exc}"
            if line:
                self.publish_messages.append(str(line))

    def _send_source(self, record: Record) -> None:
        """With ``send_source_on_publish`` (decision 0014), send the publish's source work
        version when it is still only on this machine. Never fails the publish."""
        source_id = record.body.get("work_version_id")
        source = self.index.find(source_id) if source_id else None
        if source is None or source.body.get("storage") != "local":
            return
        try:
            if not self.localization().send_source_on_publish:
                return
            from tik_manager5.localization.send import is_local_unsent

            if not is_local_unsent(self, source) or not same_host(source.host, self.ctx.host):
                return
            (result,) = self.send([source.id])
        except Exception as exc:  # noqa: BLE001 - the publish is committed; say so, go on
            self.publish_messages.append(f"Could not send the source work version: {exc}")
            return
        number = int(source.body.get("number", 0))
        if result.ok:
            self.publish_messages.append(f"Sent the source v{number:03d} to the studio too.")
        else:
            self.publish_messages.append(
                f"The source v{number:03d} is still only on this machine: {result.message}"
            )

    def abandon_publish(self, ticket: PublishTicket, reason: str = "") -> Claim:
        """Release a prepared publish whose extraction failed. Its number is never reused."""
        return self.publishing.abandon_publish(ticket, self.principal, reason)

    def promote_publish_version(self, publish_version_id: str, reason: str = "") -> Record:
        """Make this the promoted publish version of its publish (TM4's Promote), recording
        who did it and why first."""
        return self.publishing.promote(publish_version_id, self.principal, reason)

    def repair_pointers(self, *, dry_run: bool = False) -> list[str]:
        """Rebuild every publish's live and promoted pointers from their annotations."""
        self.authorize("promote_publish_version", self.ctx.project_id())
        moved: list[str] = []
        for publish in self.index.records("publish"):
            moved.extend(self.publishing.repair_pointers(publish.id, dry_run=dry_run))
        return moved

    def resolve(
        self,
        publish_id: str,
        pinned_number: int | None = None,
        *,
        via: str = "live",
        refresh: bool = True,
    ) -> Record | None:
        """The publish version of ``publish_id`` consumers get (``via`` live or promoted).
        ``refresh=False``: the caller just refreshed, use the index as it is."""
        return self.publishing.resolve(
            publish_id, self.principal, pinned_number, via=via, refresh=refresh
        )

    def verify_publish_version(self, publish_version_id: str) -> list[str]:
        return self.publishing.verify(publish_version_id, self.principal)

    def consumers_of(self, publish_version_id: str) -> list[Record]:
        return self.publishing.consumers_of(publish_version_id, self.principal)

    def inputs_of(self, record_id: str) -> list[Record]:
        return self.publishing.inputs_of(record_id, self.principal)

    def out_of_date(
        self, record_id: str, *, live: dict[str, Record | None] | None = None
    ) -> list[OutOfDate]:
        """Inputs of ``record_id`` that are behind; ``live`` is shared by the calls of one
        listing (``Publishing.out_of_date``)."""
        return self.publishing.out_of_date(record_id, self.principal, live=live)

    def dependencies(self, record_id: str, direction: str = "up", depth: int = 6) -> dict:
        """What ``record_id`` used (``up``) or who uses its work's publish (``down``), as a
        tree (TM5-30, ``tik_manager5.engine.dependencies``)."""
        from tik_manager5.engine.dependencies import dependency_tree

        return dependency_tree(self, record_id, direction, depth)

    def dependency_closure(
        self, record_id: str, *, files: bool = True, verify: bool = False
    ) -> dict[str, Any]:
        """Every record a work version or publish version reaches through its inputs, and
        their files (TM5-175, ``tik_manager5.engine.dependencies.dependency_closure``):
        deduplicated, cycles marked, missing and deleted inputs reported, records you
        cannot read counted. Index lookups only; ``verify`` hashes the files too."""
        from tik_manager5.engine.dependencies import dependency_closure

        return dependency_closure(self, record_id, files=files, verify=verify)

    # Ingests (TM5-175) ---------------------------------------------------------------
    def record_ingest(
        self, into_id: str, input_id: str, *, route: str, mode: str = "", role: str = ""
    ) -> Record | None:
        """Record that ``input_id`` (a publish version, or a work version brought in
        unprotected) was brought into the scene of the work version ``into_id`` through
        Tik Manager: the one entry point every ingest route calls
        (``tik_manager5.engine.ingests``). Returns the annotation, or None when it was
        already recorded so."""
        return self.ingests.record(
            self.principal, into_id, input_id, route=route, mode=mode, role=role
        )

    def record_removal(
        self, into_id: str, input_id: str, *, route: str = "scene_inventory"
    ) -> Record | None:
        """Record that ``input_id`` was taken out of the scene of ``into_id`` (Scene
        Inventory > Remove): its next work version no longer carries it. None when the
        work version does not have it."""
        return self.ingests.record(self.principal, into_id, input_id, route=route, removed=True)

    def tracked_inputs(self, record_id: str) -> list[dict[str, Any]]:
        """The inputs a work version or publish version stands for now, one dict each:
        ``{id, kind, number, known, deleted, sources, in_scene}`` (``in_scene`` False: the
        DCC stamps and did not find it at the save; None: nothing to say)."""
        from tik_manager5.engine.ingests import in_scene, tracked_inputs

        self.authorize("read", record_id)
        record = self.get(record_id)
        if record.kind not in ("work_version", "publish_version"):
            raise WrongKind(f"{record.kind} records have no inputs")
        out = []
        for input_id, sources in tracked_inputs(self.index, record).items():
            found = self.index.find(input_id)
            out.append(
                {
                    "id": input_id,
                    "kind": found.kind if found is not None else "unknown",
                    "number": int(found.body.get("number", 0)) if found is not None else None,
                    "known": found is not None,
                    "deleted": found is not None and self.index.is_deleted(found.id),
                    "sources": list(sources),
                    "in_scene": in_scene(record, input_id),
                }
            )
        return out

    # Local work (decision 0014) -------------------------------------------------
    def localization(self, *, fresh: bool = False):
        """The localization in effect for this person in this project
        (``tik_manager5.localization.Effective``)."""
        return self.local.effective(fresh=fresh)

    def local_area(self):
        """This project's area in this machine's Local Cache Folder, or None."""
        return self.local.area()

    def locate(self, record_id: str, role: str | None = None):
        """Where a work version's scene, or a publish version's element (``role``, else its
        entry), is for this machine: a ``tik_manager5.localization.Location`` with
        ``where`` (origin, local, elsewhere, not_here_yet, lost, missing), the path to read
        (or None) and a sentence. Never raises for an unreachable file."""
        self.authorize("read", record_id)
        return self.local.locate(record_id, role)

    def storage_state(self, record_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        """Where each version's file is, from records alone (no file system calls): for
        lists of hundreds of versions on a share."""
        ids = list(record_ids)
        for record_id in ids:
            self.authorize("read", record_id)
        return self.local.storage_state(ids)

    def send(self, record_ids: Iterable[str], progress=None) -> list[Any]:
        """Send to Studio: copy each version's file from this machine to the project folder,
        verified by sha256 and placed atomically, never over a file this machine did not
        send; then record it (a ``storage`` annotation). Safe to repeat. Returns one
        ``tik_manager5.localization.send.SendResult`` per id; a refusal never stops the rest."""
        from tik_manager5.localization.send import send_versions

        return send_versions(self, list(record_ids), progress)

    def send_all(self, progress=None) -> list[Any]:
        """Send All: every version this person saved on this machine and never sent."""
        mine = [
            r.id
            for r in self.unsent_versions(self.ctx.host)
            if (r.body.get("author") or r.created_by) == self.principal.id
        ]
        return self.send(mine, progress)

    def mark_lost(self, record_id: str, reason: str = "") -> Record:
        """Declare a version's file unrecoverable (its owner, or a configure holder)."""
        from tik_manager5.localization.actions import mark_lost

        return mark_lost(self, record_id, reason)

    def mark_host_lost(self, host: str, reason: str = "") -> list[Record]:
        """Mark every unsent version saved on ``host`` as lost (a dead workstation)."""
        from tik_manager5.localization.actions import mark_host_lost

        return mark_host_lost(self, host, reason)

    def request_send(self, record_id: str, note: str = "") -> Record:
        """Ask to Send: ask the owner of a version saved on their machine to send it."""
        from tik_manager5.localization.actions import request_send

        return request_send(self, record_id, note)

    def sync_requests(self, owner: str | None = None) -> list[dict[str, Any]]:
        """Pending Ask to Send requests (on ``owner``'s versions; anyone's when None)."""
        from tik_manager5.localization.actions import sync_requests

        return sync_requests(self, owner)

    def unsent_versions(self, host: str | None = None) -> list[Record]:
        """Versions saved on a machine (``host``, else any) and never sent."""
        from tik_manager5.localization.actions import unsent_versions

        return unsent_versions(self, host)

    # Presence --------------------------------------------------------------
    def open_presence(self, work_id: str, work_version_id: str | None = None, **info: Any) -> None:
        """Say "I have this work open": write this actor's presence note, fresh.

        Advisory only; nothing is ever blocked by presence. ``info`` is kept on
        the note for display (the DCC, say). Call ``heartbeat`` every
        ``heartbeat_interval`` seconds while it stays open, ``close_presence``
        when it closes.
        """
        self.authorize("read", work_id)
        self.ctx.get(work_id, "work")
        note: dict[str, Any] = {
            "user": self.principal.id,
            "name": self.principal.display_name,
            "host": self.ctx.host,
            "pid": os.getpid(),
            "interval": self.heartbeat_interval,
            **info,
        }
        if work_version_id is not None:
            note["work_version_id"] = work_version_id
        self._presence_notes[work_id] = note
        self.store.clear_presence(work_id)  # a new open restarts "since"
        self.store.write_presence(work_id, note)

    def heartbeat(self, work_id: str | None = None, **info: Any) -> None:
        """Refresh this actor's note for ``work_id`` (every work this engine has open
        when None), keeping its ``since``. ``info`` updates the note's display fields
        (``work_version_id`` after a new work version, say). A work never opened here is opened."""
        if work_id is None:
            for wid, note in list(self._presence_notes.items()):
                note.update(info)
                self.store.write_presence(wid, note)
            return
        note = self._presence_notes.get(work_id)
        if note is None:
            self.open_presence(work_id, **info)
        else:
            note.update(info)
            self.store.write_presence(work_id, note)

    def close_presence(self, work_id: str | None = None) -> None:
        """Remove this actor's note for ``work_id`` (every work this engine has open
        when None)."""
        works = list(self._presence_notes) if work_id is None else [work_id]
        for wid in works:
            self._presence_notes.pop(wid, None)
            self.store.clear_presence(wid)

    def who_has_open(
        self, work_id: str, *, include_self: bool = False, include_stale: bool = False
    ) -> list[OpenBy]:
        """Who else has ``work_id`` open, judged by this engine's ``PresenceTracker``.

        Every call is one observation: liveness comes from watching each note's
        heartbeat counter change on this process's monotonic clock, with the
        writer's wall clock used only as a generous display fallback (see
        ``tik_manager5.engine.presence``). Stale notes are left out unless
        ``include_stale``, this actor's own note unless ``include_self``.
        Ordered by the writer's ``since``, then actor.
        """
        self.authorize("read", work_id)
        return self.judge_open(
            work_id,
            self.store.read_presence(work_id),
            include_self=include_self,
            include_stale=include_stale,
        )

    def judge_open(
        self,
        work_id: str,
        notes: Iterable[Presence],
        *,
        include_self: bool = False,
        include_stale: bool = False,
    ) -> list[OpenBy]:
        """``who_has_open`` for notes already read from the store (one observation), for a
        caller that read many works' notes at once. No authorize: the caller did."""
        seen = self.presence.observe(work_id, notes)
        mine = self.store.actor
        out = [
            o
            for o in seen
            if (include_stale or o.live) and (include_self or o.presence.actor != mine)
        ]
        return sorted(out, key=lambda o: (o.presence.since, o.presence.actor))


def _system() -> str:
    from tik_manager5.core.paths import current_system

    return current_system()
