"""``Engine.locate``: the one resolver every reader uses (decision 0014, item 2).

TM4 checked a localized version's absolute ``localized_path`` on the viewer's own disk, so
every teammate saw a red sync warning for a healthy local version. Here a reader asks
where the file is and gets a :class:`~tik_manager5.localization.storage.Location`: at the
studio, on this machine, on another machine (with host and owner), not here yet, lost or
missing, with a sentence instead of an exception. Lists answer from records alone
(:func:`~tik_manager5.localization.storage.storage_state`).
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterable, Mapping
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tik_manager5.core import sqlite
from tik_manager5.core.machine import same_host
from tik_manager5.localization.area import LocalArea
from tik_manager5.localization.db import LocalDB
from tik_manager5.localization.policy import Effective, effective
from tik_manager5.localization.storage import (
    Location,
    body_storage,
    owner_of,
    storage_annotation,
    storage_state,
)

if TYPE_CHECKING:
    from tik_manager5.core.records import Record
    from tik_manager5.engine import Engine

__all__ = ["Localizer", "version_rel_path"]

#: How long the effective settings are reused before they are read again (seconds).
SETTINGS_MAX_AGE = 2.0


def version_rel_path(record: Record, role: str | None = None) -> tuple[str, str | None, bool]:
    """``(project-relative path, role, is a folder)`` of a version's file: a work version's
    scene, a publish version's element (``role``, else its entry element)."""
    if record.kind == "work_version":
        return str(record.body.get("scene_path") or ""), None, bool(record.body.get("folder"))
    if record.kind != "publish_version":
        raise ValueError(f"only versions have files to locate: {record.kind}")
    elements = [e for e in record.body.get("elements") or () if isinstance(e, Mapping)]
    wanted = role or record.body.get("entry")
    for element in elements:
        if element.get("role") == wanted:
            return str(element.get("path") or ""), str(wanted), bool(element.get("bundled"))
    if role is not None:
        raise ValueError(f"publish version v{int(record.body.get('number', 0)):03d} has no {role}")
    first = elements[0] if elements else {}
    return str(first.get("path") or ""), first.get("role"), bool(first.get("bundled"))


def role_of(record: Record, rel: str) -> str:
    """The element role of a publish version that ``rel`` is (or is inside); "" for a
    work version's scene."""
    if record.kind != "publish_version":
        return ""
    for element in record.body.get("elements") or ():
        path = str(element.get("path") or "") if isinstance(element, Mapping) else ""
        if path and (rel == path or rel.startswith(path.rstrip("/") + "/")):
            return str(element.get("role") or "")
    return ""


def _exists(path: Path | None, folder: bool) -> bool:
    if path is None:
        return False
    try:
        return path.is_dir() if folder else path.is_file()
    except OSError:
        return False


#: Why localization is off in a DCC such as Krita's AppImage for Linux.
NO_SQLITE = (
    "Localization is off in this application: its Python comes without SQLite, which keeps "
    "track of local files. Every file is saved at the studio."
)


class Localizer:
    """Local work for one engine: the effective settings, this machine's area, the local
    files DB, and ``locate``. ``folder`` fixes the Local Cache Folder (tests, tools)."""

    def __init__(self, engine: Engine, folder: str | os.PathLike[str] | None = None):
        self.engine = engine
        self.folder_override = Path(folder) if folder is not None else None
        self._effective: Effective | None = None
        self._read_at = 0.0
        self._lock = threading.Lock()
        self._dbs: dict[str, LocalDB] = {}
        self._project: Record | None = None
        #: This machine's clock for the transfer queue's leases and backoff (tests move it).
        self.queue_clock = time.time

    # Settings ---------------------------------------------------------------------
    def effective(self, *, fresh: bool = False) -> Effective:
        """The localization in effect for this person in this project (cached briefly).
        Off where Python has no SQLite: nothing could keep track of what is still to be
        sent, so every file goes straight to the studio."""
        with self._lock:
            now = time.monotonic()
            if fresh or self._effective is None or now - self._read_at > SETTINGS_MAX_AGE:
                try:
                    settings = self.engine.settings()
                    project = self.project()
                    self._effective = effective(settings, project.id if project else None)
                    if self._effective.enabled and not sqlite.AVAILABLE:
                        self._effective = replace(
                            self._effective,
                            enabled=False,
                            locked=True,
                            cache_works=False,
                            cache_publishes=False,
                            publish_staging="direct",
                            source="policy",
                            reason=NO_SQLITE,
                        )
                except Exception:  # noqa: BLE001 - unreadable settings: localization off
                    self._effective = Effective(reason="The settings could not be read.")
                self._read_at = now
            return self._effective

    def forget_settings(self) -> None:
        with self._lock:
            self._effective = None

    @property
    def folder(self) -> Path:
        """This machine's Local Cache Folder: the user's ``local_cache.cache_folder``, else
        the default. Only the user's own settings file is read (cheap, no project scan)."""
        if self.folder_override is not None:
            return self.folder_override
        from tik_manager5.engine.settings import UserSettings
        from tik_manager5.localization.area import default_cache_folder

        chosen = str(UserSettings.load().get("local_cache", "cache_folder", "") or "").strip()
        return Path(chosen) if chosen else default_cache_folder()

    def project(self, record: Record | None = None) -> Record | None:
        """The project record (found once: it never changes). From ``record``'s lineage
        when given, which needs no scan of the index."""
        if self._project is None:
            if record is not None:
                lineage = self.engine.index.lineage(record.id)
                root = self.engine.index.find(lineage[-1]) if lineage else None
                if root is not None and root.kind == "project":
                    self._project = root
                    return root
            projects = self.engine.index.records("project")
            self._project = projects[0] if projects else None
        return self._project

    def area(self, record: Record | None = None) -> LocalArea | None:
        """This project's area in this machine's Local Cache Folder (None with no project)."""
        project = self.project(record)
        if project is None:
            return None
        return LocalArea(self.folder, project.id, str(project.body.get("name") or ""))

    def save_area(self, record: Record | None = None) -> LocalArea | None:
        """The area a new work version is saved into when Cache Work Files is in effect, its
        marker written on first use; None when work files go to the studio. Raises
        ``LocalCacheProblem`` (a sentence) when the folder cannot take it: checked before a
        number is claimed and before the DCC saves."""
        found = self.effective()
        if not (found.enabled and found.cache_works):
            return None
        return self._ready_area(record)

    def _ready_area(self, record: Record | None = None) -> LocalArea:
        from tik_manager5.localization.area import check_cache_folder
        from tik_manager5.localization.storage import LocalCacheProblem

        area = self.area(record)
        if area is None:
            raise LocalCacheProblem("this store has no project record; nothing can be local")
        problems = check_cache_folder(
            self.folder, project_roots=[self.engine.project_root], min_free=0
        )
        if problems:
            raise LocalCacheProblem(
                "Localization is on but the Local Cache Folder cannot be used: "
                + " ".join(problems)
                + " Change it in Settings > Localization."
            )
        area.ensure(self.engine.project_root, self.engine.ctx.host)
        return area

    def publish_mode(self, record: Record | None = None) -> tuple[str, LocalArea | None]:
        """How a publish is made on this machine (``PUBLISH_MODES``) and the area it uses:
        ``cached`` with Cache Publish Files in effect, ``staged`` while localization is on
        and ``publish_staging`` is ``local_then_send``, else ``direct``. Raises
        ``LocalCacheProblem`` before anything is claimed when the folder cannot take it."""
        found = self.effective()
        if not found.enabled:
            return "direct", None
        if found.cache_publishes:
            return "cached", self._ready_area(record)
        if found.publish_staging == "local_then_send":
            return "staged", self._ready_area(record)
        return "direct", None

    def deliver_staged(self, ticket: Any, elements: Iterable[Mapping[str, Any]]) -> Path:
        """Put a staged publish's whole package at the studio, verified, before its record
        is written (``tik_manager5.localization.publish.deliver_package``)."""
        from tik_manager5.localization.publish import deliver_package

        return deliver_package(
            self.engine,
            Path(ticket.directory),
            ticket.rel_dir,
            elements,
            presence_on=ticket.publish_id,
            label=f"sending publish v{int(ticket.number):03d}",
        )

    def remember(self, record: Record, path: Path, role: str = "") -> None:
        """Note a local copy in the local files DB (never fails the caller)."""
        try:
            area = self.area(record)
            rel = version_rel_path(record, role or None)[0]
            self.db().record_file(area.project_id, record.id, rel, path, role=role)
        except Exception:  # noqa: BLE001 - the DB is a cache of facts about local files
            pass

    def queue(self):
        """This machine's transfer queue (``tik_manager5.localization.queue``)."""
        from tik_manager5.localization.queue import TransferQueue

        return TransferQueue(self.db(), self.queue_clock)

    def db(self) -> LocalDB:
        key = str(self.folder)
        found = self._dbs.get(key)
        if found is None:
            found = self._dbs[key] = LocalDB(self.folder)
        return found

    # Locating ---------------------------------------------------------------------
    def readable_path(self, record: Record, rel_path: str | None = None) -> Path:
        """The path this machine reads a version's file from: its local copy when this
        machine holds one, else the studio's (whether or not it exists). Never raises."""
        rel = rel_path if rel_path is not None else self._rel(record)
        origin = self.engine.ctx.abs_path(rel)
        if record.kind not in ("work_version", "publish_version"):
            return origin
        area = self._area_if_any(record)
        if area is not None:
            local = area.path(rel)
            if local.exists() and self._fresh_pull(area, record, rel, origin):
                return local
        return origin

    def _fresh_pull(self, area: LocalArea, record: Record, rel: str, origin: Path) -> bool:
        """False for a copy made available from the studio that the studio has replaced
        since (its file's size or mtime changed); True for any other local copy."""
        try:
            pulled = self.db().pulled_from(area.project_id, record.id, role_of(record, rel))
        except Exception:  # noqa: BLE001 - an unreadable DB never stops a read
            return True
        if pulled is None:
            return True
        try:
            stat = os.stat(origin)
        except OSError:
            return True  # the studio is out of reach (offline): the copy is what there is
        from tik_manager5.localization.db import _size_of

        return (_size_of(origin, stat), stat.st_mtime_ns) == tuple(pulled)

    def _rel(self, record: Record) -> str:
        try:
            return version_rel_path(record)[0]
        except ValueError:
            return ""

    def _area_if_any(self, record: Record | None = None) -> LocalArea | None:
        try:
            area = self.area(record)
        except Exception:  # noqa: BLE001 - no project record: no area
            return None
        return area if area is not None and area.root.is_dir() else None

    def locate(self, record_id: str, role: str | None = None) -> Location:
        """Where a work version's scene, or a publish version's element, is for this
        machine (see the module docstring). Runs a few stat calls; no hashing."""
        ctx = self.engine.ctx
        record = ctx.get(record_id)
        rel, role, folder = version_rel_path(record, role)
        storage = body_storage(record)
        annotation = storage_annotation(ctx.index, record.id)
        state = annotation.get("state") if annotation else None
        host = str(record.host or "")
        owner = owner_of(record)
        name = owner
        number = int(record.body.get("number", 0))
        what = f"v{number:03d}"
        origin = ctx.abs_path(rel) if rel else None
        area = self._area_if_any(record)
        local = area.path(rel) if area is not None and rel else None
        at_origin = _exists(origin, folder)
        local_copy = _exists(local, folder)
        dirty = False
        if local_copy and state == "origin" and area is not None:
            try:
                dirty = self.db().changed_since_sent(area.project_id, record.id, local, role or "")
            except Exception:  # noqa: BLE001 - an unreadable DB never stops a read
                dirty = False
        common = {
            "record_id": record.id,
            "role": role,
            "rel_path": rel,
            "origin_path": origin,
            "local_path": local if local_copy else None,
            "host": host,
            "owner": owner,
            "at_origin": at_origin,
            "local_copy": local_copy,
            "dirty": dirty,
            "storage": storage,
            "state": state,
        }
        here = host == ctx.host
        if at_origin:
            # Facts beat claims: a file at the studio is there, whatever was declared.
            path = local if local_copy else origin
            if local_copy and storage == "local" and state is None:
                reason = f"{what} is on this machine and at the studio (not recorded as sent)."
            elif dirty:
                reason = f"{what} was saved again on this machine after it was sent."
            else:
                reason = f"{what} is at the studio."
            return Location(where="origin", path=path, reason=reason, **common)
        if local_copy:
            if state == "origin":
                reason = f"{what} was sent, but only this machine's copy is here now."
            else:
                reason = f"{what} is saved on this machine; not sent to the studio yet."
            return Location(where="local", path=local, reason=reason, **common)
        if state == "lost":
            why = annotation.get("reason") if annotation else ""
            reason = f"{what} was saved on {host} by {name} and is lost" + (
                f": {why}." if why else "."
            )
            return Location(where="lost", path=None, reason=reason, **common)
        if state == "purged":
            reason = f"{what} was purged from the studio; its file is gone."
            return Location(where="missing", path=None, reason=reason, **common)
        if state == "origin":
            reason = (
                f"{what} was sent to the studio by {name} but is not here yet; if the "
                "project is in a synced folder it may still be copying."
            )
            return Location(where="not_here_yet", path=None, reason=reason, **common)
        if storage == "local":
            if here and area is not None:
                reason = (
                    f"{what} was saved on this machine ({host}) but its local copy is gone "
                    f"from {area.root}."
                )
                return Location(where="missing", path=None, reason=reason, **common)
            reason = f"{what} was saved on {host} by {name}; not sent to the studio yet."
            return Location(where="elsewhere", path=None, reason=reason, **common)
        shown = rel or "its file"
        reason = f"{what} is missing: {shown} is not in the project folder."
        return Location(where="missing", path=None, reason=reason, **common)

    def expected_path(self, record: Record, rel_path: str) -> Path:
        """Where this machine would read ``rel_path`` of ``record`` judging by records
        alone (no file system call): its Local Cache Folder for a version saved here and
        not sent, else the project folder."""
        origin = self.engine.ctx.abs_path(rel_path)
        if body_storage(record) != "local" or not same_host(record.host, self.engine.ctx.host):
            return origin
        annotation = storage_annotation(self.engine.index, record.id)
        if annotation and annotation.get("state") == "origin":
            return origin
        area = self.area(record)
        return area.path(rel_path) if area is not None else origin

    def storage_state(self, record_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        """Where each version's file is from records alone (no file system calls), with
        ``hub_open`` when its owner's hub is open on the machine that holds it now."""
        out: dict[str, dict[str, Any]] = {}
        index = self.engine.index
        hubs: dict[str, list[str]] | None = None
        for record_id in record_ids:
            record = index.find(record_id)
            if record is None or record.kind not in ("work_version", "publish_version"):
                continue
            state = storage_state(index, record, self.engine.ctx.host)
            state["hub_open"] = False
            if state["where"] == "elsewhere":
                hubs = self.hubs_open() if hubs is None else hubs
                if state["owner"] in hubs.get(state["host"], []):
                    state["hub_open"] = True
                    state["tooltip"] += (
                        f" {state['owner']}'s hub is open on {state['host']} now: Ask to Send "
                        "reaches them."
                    )
            out[record_id] = state
        return out

    # The hub's presence: "Adam's hub is open now" ------------------------------------

    def hub_heartbeat(self, open_: bool = True) -> None:
        """Say "my hub has this project open" (a presence note on the project record,
        refreshed every ``heartbeat_interval``), or clear it."""
        project = self.project()
        if project is None:
            return
        engine = self.engine
        if not open_:
            engine.store.clear_presence(project.id)
            return
        engine.store.write_presence(
            project.id,
            {
                "user": engine.principal.id,
                "name": engine.principal.display_name,
                "host": engine.ctx.host,
                "pid": os.getpid(),
                "interval": engine.heartbeat_interval,
                "hub": True,
            },
        )

    def hubs_open(self) -> dict[str, list[str]]:
        """``{host: [user ids]}`` whose hub has this project open now, judged by this
        engine's presence tracker (heartbeats seen to change, never a wall clock)."""
        project = self.project()
        if project is None:
            return {}
        engine = self.engine
        try:
            seen = engine.presence.observe(project.id, engine.store.read_presence(project.id))
        except Exception:  # noqa: BLE001 - presence is advisory
            return {}
        out: dict[str, list[str]] = {}
        for item in seen:
            note = item.presence
            if item.live and note.info.get("hub"):
                out.setdefault(str(note.host or ""), []).append(str(note.user or ""))
        return out

    def latest_reachable(self, work_id: str) -> tuple[Record | None, list[Record]]:
        """The newest work version of ``work_id`` this machine can open, and the newer ones
        it cannot (saved on another machine and not sent, lost...), newest first."""
        record, skipped = self.latest_reachable_located(work_id)
        return record, [r for r, _ in skipped]

    def latest_reachable_located(
        self, work_id: str
    ) -> tuple[Record | None, list[tuple[Record, Location]]]:
        """``latest_reachable`` with the Location of each newer version it could not
        reach, so a caller need not locate them again."""
        versions = sorted(
            self.engine.index.work_versions(work_id),
            key=lambda r: int(r.body.get("number", 0)),
            reverse=True,
        )
        skipped: list[tuple[Record, Location]] = []
        for record in versions:
            location = self.locate(record.id)
            if location.reachable:
                return record, skipped
            skipped.append((record, location))
        return None, skipped

    def overview(self) -> dict[str, Any]:
        """For the hub: unsent versions counted on every node and work above them,
        this person's unsent versions on this machine, the Ask to Send requests waiting
        for them, and whose hub is open where."""
        from tik_manager5.localization.actions import sync_requests, unsent_versions

        engine = self.engine
        engine.refresh()  # once for both lists below: each refresh reads the share
        index = engine.index
        counts: dict[str, int] = {}
        mine_here = []
        for record in unsent_versions(engine, refresh=False):
            for ancestor in index.lineage(record.id)[1:]:
                counts[ancestor] = counts.get(ancestor, 0) + 1
            if same_host(record.host, engine.ctx.host) and owner_of(record) == engine.principal.id:
                mine_here.append(record.id)
        return {
            "counts": counts,
            "mine_here": mine_here,
            "summary": self.unsent_summary([index.find(i) for i in mine_here]),
            "jobs": self.jobs_summary(),
            "requests": sync_requests(engine, engine.principal.id, refresh=False),
            "hubs": self.hubs_open(),
            "effective": self.effective().to_dict(),
        }

    def unsent_summary(self, records: list[Record | None] | None = None) -> dict[str, Any]:
        """The hub's status bar: this person's versions only on this machine, their size
        and the age of the oldest ("This machine only: 7 versions, 2.1 GB, oldest 4
        days"), and ``level``: ``none``, ``ok``, ``approaching`` (a day before
        ``max_unsent_days``) or ``over``. The age compares a record this machine wrote with
        this machine's clock, never another machine's."""
        from tik_manager5.localization.actions import unsent_versions

        engine = self.engine
        if records is None:
            records = [
                r
                for r in unsent_versions(engine, engine.ctx.host)
                if owner_of(r) == engine.principal.id
            ]
        found = [r for r in records if r is not None]
        ids = {r.id for r in found}
        size = 0
        try:
            area = self.area()
            if area is not None and ids:
                size = sum(
                    int(row.size or 0)
                    for row in self.db().files(area.project_id)
                    if row.record_id in ids
                )
        except Exception:  # noqa: BLE001 - the DB is a cache; the count still holds
            size = 0
        oldest_days = 0.0
        now = datetime.now(timezone.utc)
        for record in found:
            try:
                made = datetime.fromisoformat(str(record.created_at).replace("Z", "+00:00"))
            except ValueError:
                continue
            if made.tzinfo is None:
                made = made.replace(tzinfo=timezone.utc)
            oldest_days = max(oldest_days, (now - made).total_seconds() / 86400.0)
        limit = int(self.effective().max_unsent_days or 0)
        if not found:
            level = "none"
        elif limit and oldest_days >= limit:
            level = "over"
        elif limit and oldest_days >= max(0, limit - 1):
            level = "approaching"
        else:
            level = "ok"
        return {
            "count": len(found),
            "size": size,
            "oldest_days": round(oldest_days, 2),
            "max_unsent_days": limit,
            "level": level,
        }

    def jobs_summary(self) -> dict[str, Any]:
        """This project's transfers waiting or running on this machine, for progress."""
        from tik_manager5.localization.queue import ACTIVE

        try:
            area = self.area()
            if area is None:
                return {"pending": 0, "running": [], "failed": 0}
            queue = self.queue()
            jobs = queue.jobs(area.project_id, (*ACTIVE, "failed"))
        except Exception:  # noqa: BLE001 - progress is display only
            return {"pending": 0, "running": [], "failed": 0}
        return {
            "pending": sum(1 for j in jobs if j.state in ACTIVE),
            "running": [j.to_dict() for j in jobs if j.state == "running"],
            "failed": sum(1 for j in jobs if j.state == "failed"),
        }
