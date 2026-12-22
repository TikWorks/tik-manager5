"""The Local Files page's engine: Make Available Locally, Free Local Space, Verify, Relink
and the Unsent Work report (decision 0014, item 8).

TM4's Purge Local Purgatory deleted local files without listing them. Here nothing is
removed without a plan the artist sees first, and a copy is removed only when the studio
holds the very same bytes (both hashed), it is not changed since its send, and it is not
open on this machine. A never-sent version is removed only when it is deleted and the
artist ticks it, and the loss is recorded (a ``storage`` annotation ``lost``).

Make Available Locally copies a version's files from the studio into the area, verified
by sha256, so a remote artist never opens a scene over a VPN; a copy the studio replaces
later is no longer read (``Localizer.readable_path``).
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tik_manager5.core.errors import TikError
from tik_manager5.core.machine import same_host
from tik_manager5.engine.presence import DEFAULT_EXPIRE_AFTER, parse_time
from tik_manager5.localization.locate import version_rel_path
from tik_manager5.localization.send import (
    SendRefused,
    _hash,
    _remove,
    _temp_beside,
    copy_checked,
    copy_verified,
)
from tik_manager5.localization.storage import body_storage, owner_of, storage_annotation

if TYPE_CHECKING:
    from tik_manager5.core.records import Record
    from tik_manager5.engine import Engine
    from tik_manager5.store.port import Presence

__all__ = [
    "CleanItem",
    "PullResult",
    "clean",
    "clean_plan",
    "expand",
    "local_files",
    "pull",
    "relink",
    "unsent_report",
    "verify",
]

VERSION_KINDS = ("work_version", "publish_version")


@dataclass
class PullResult:
    record_id: str
    role: str
    ok: bool
    outcome: str  # pulled, already, skipped, refused
    message: str
    size: int = 0

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class CleanItem:
    record_id: str
    role: str
    rel_path: str
    path: str
    size: int
    #: ``remove`` (verified at the studio), ``remove_lost`` (deleted and never sent:
    #: only when ticked; the loss is recorded) or ``keep``.
    action: str
    reason: str
    number: int = 0
    kind: str = ""
    last_used: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


# Make Available Locally --------------------------------------------------------------


def expand(engine: Engine, ids: Iterable[str]) -> list[Record]:
    """The versions a Make Available Locally of ``ids`` copies: a version itself; a work
    its newest work version and its publish's live publish version; a publish its live
    one; a category, task, subproject or the project every work below it."""
    index = engine.index
    out: dict[str, Record] = {}
    refreshed = False

    def live_of(publish_id: str) -> Record | None:
        # The index was caught up once, below: resolving each publish of a task's works
        # must not read every event log on the share again.
        return engine.publishing.resolve(publish_id, engine.principal, refresh=False)

    def work(work_id: str) -> None:
        latest = index.latest_work_version(work_id)
        if latest is not None:
            out[latest.id] = latest
        publish = engine.publishing.publish_of(work_id)
        if publish is not None:
            live = live_of(publish.id)
            if live is not None:
                out[live.id] = live

    for record_id in ids:
        record = engine.ctx.get(record_id)
        if record.kind in VERSION_KINDS:
            out[record.id] = record
            continue
        if not refreshed:
            index.refresh()
            refreshed = True
        if record.kind == "work":
            work(record.id)
        elif record.kind == "publish":
            live = live_of(record.id)
            if live is not None:
                out[live.id] = live
        else:
            for candidate in index.records("work"):
                if record.id in index.lineage(candidate.id)[1:] and not index.is_deleted(
                    candidate.id
                ):
                    work(candidate.id)
    return list(out.values())


def _roles(record: Record) -> list[str | None]:
    if record.kind == "work_version":
        return [None]
    return [str(e.get("role")) for e in record.body.get("elements") or () if isinstance(e, Mapping)]


def _expected(engine: Engine, record: Record, role: str | None) -> tuple[str | None, int | None]:
    """The sha256 and size the studio's file must have."""
    if record.kind == "publish_version":
        for element in record.body.get("elements") or ():
            if isinstance(element, Mapping) and element.get("role") == role:
                return element.get("sha256"), element.get("size")
        return None, None
    annotation = storage_annotation(engine.index, record.id)
    if annotation and annotation.get("state") == "origin" and annotation.get("sha256"):
        return annotation["sha256"], annotation.get("size")
    from tik_manager5.engine.publishing import recorded_scene_sha256

    return recorded_scene_sha256(engine.ctx, record), None


def pull(engine: Engine, ids: Iterable[str], progress=None) -> list[PullResult]:
    """Make Available Locally: copy each version's files from the studio into this
    machine's area, verified by sha256. Never over a copy that is the only one or was
    changed since its send."""
    area = engine.local._ready_area()
    db = engine.local.db()
    results: list[PullResult] = []
    for record in expand(engine, ids):
        engine.authorize("read_files", record.id)
        what = f"v{int(record.body.get('number', 0)):03d}"
        for role in _roles(record):
            label = f"{what} {role}" if role else what
            try:
                rel, role_name, _folder = version_rel_path(record, role)
            except ValueError as exc:
                results.append(PullResult(record.id, role or "", False, "refused", str(exc)))
                continue
            role_key = role_name or ""
            if not rel.strip():
                # No file recorded (a TM4 version without a scene path): never copy the
                # project root over the area root.
                results.append(
                    PullResult(
                        record.id,
                        role_key,
                        False,
                        "refused",
                        f"{label} has no file recorded; nothing to copy.",
                    )
                )
                continue
            origin = engine.ctx.abs_path(rel)
            local = area.path(rel)
            if not origin.exists():
                found = engine.local.locate(record.id, role)
                results.append(PullResult(record.id, role_key, False, "refused", found.reason))
                continue
            unsent = (
                body_storage(record) == "local"
                and storage_annotation(engine.index, record.id) is None
            )
            if local.exists():
                if unsent:
                    results.append(
                        PullResult(
                            record.id,
                            role_key,
                            True,
                            "skipped",
                            f"{label} is saved on this machine; its copy here is the one.",
                        )
                    )
                    continue
                if body_storage(record) == "local" and db.changed_since_sent(
                    area.project_id, record.id, local, role_key
                ):
                    results.append(
                        PullResult(
                            record.id,
                            role_key,
                            False,
                            "skipped",
                            f"{label} was saved again on this machine after it was sent; "
                            "send it first.",
                        )
                    )
                    continue
            expected, _expected_size = _expected(engine, record, role)
            here = _hash(local) if expected and local.exists() else None
            if here is not None and here[0] == expected:
                if _pulled_and_unchanged(db, area, record, role_key, origin):
                    # Pulled before and the studio's file is as it was then: read only the
                    # local copy, never the studio's (over a VPN, that is the whole file).
                    sha, size = here
                    db.record_file(
                        area.project_id,
                        record.id,
                        rel,
                        local,
                        role=role_key,
                        sha256=sha,
                        sent_sha256=sha,
                        state="pulled" if body_storage(record) != "local" else "sent",
                    )
                    db.record_pull(area.project_id, record.id, role_key, origin)
                    results.append(
                        PullResult(record.id, role_key, True, "already", f"{label} is here.", size)
                    )
                    continue
            elif expected:
                # Nothing matching here and the record has the sha256: the copy is checked
                # against it, so the studio's file is read once (to copy), not twice (to
                # hash, then copy).
                missing = _first_missing(local.parent)
                try:
                    temp, size = copy_checked(origin, local, expected, None, progress)
                except SendRefused as exc:
                    _remove_empty(local.parent, missing)
                    if _studio_differs(origin, expected):
                        message = (
                            f"the studio's {label} does not match its record (sha256); not copied."
                        )
                    else:
                        message = str(exc)
                    results.append(PullResult(record.id, role_key, False, "refused", message))
                    continue
                except (OSError, TikError) as exc:
                    results.append(PullResult(record.id, role_key, False, "refused", str(exc)))
                    continue
                try:
                    _place(temp, local)
                except OSError as exc:
                    _remove(temp)
                    _remove_empty(local.parent, missing)
                    results.append(PullResult(record.id, role_key, False, "refused", str(exc)))
                    continue
                db.record_file(
                    area.project_id,
                    record.id,
                    rel,
                    local,
                    role=role_key,
                    sha256=expected,
                    sent_sha256=expected,
                    state="pulled",
                )
                db.record_pull(area.project_id, record.id, role_key, origin)
                results.append(
                    PullResult(record.id, role_key, True, "pulled", f"{label} is now here.", size)
                )
                continue
            sha, size = _hash(origin)
            if expected and sha != expected:
                results.append(
                    PullResult(
                        record.id,
                        role_key,
                        False,
                        "refused",
                        f"the studio's {label} does not match its record (sha256); not copied.",
                    )
                )
                continue
            # `here` was read above (and matched the record): the local copy is not read twice.
            local_sha = (
                here[0] if here is not None else (_hash(local)[0] if local.exists() else None)
            )
            if local_sha == sha:
                db.record_file(
                    area.project_id,
                    record.id,
                    rel,
                    local,
                    role=role_key,
                    sha256=sha,
                    sent_sha256=sha,
                    state="pulled" if body_storage(record) != "local" else "sent",
                )
                db.record_pull(area.project_id, record.id, role_key, origin)
                results.append(
                    PullResult(record.id, role_key, True, "already", f"{label} is here.", size)
                )
                continue
            try:
                temp = copy_verified(origin, local, sha, size, progress)
            except (OSError, TikError) as exc:
                results.append(PullResult(record.id, role_key, False, "refused", str(exc)))
                continue
            try:
                _place(temp, local)
            except OSError as exc:
                _remove(temp)  # a full-size hidden copy nothing else would reclaim
                results.append(PullResult(record.id, role_key, False, "refused", str(exc)))
                continue
            db.record_file(
                area.project_id,
                record.id,
                rel,
                local,
                role=role_key,
                sha256=sha,
                sent_sha256=sha,
                state="pulled",
            )
            db.record_pull(area.project_id, record.id, role_key, origin)
            results.append(
                PullResult(record.id, role_key, True, "pulled", f"{label} is now here.", size)
            )
    return results


def _place(temp: Path, local: Path) -> None:
    """Put a verified temp copy at ``local``, over what is there. A folder that cannot be
    put in place leaves the copy that was there where it was."""
    if local.is_dir():
        old = _temp_beside(local)
        os.rename(local, old)
        try:
            os.rename(temp, local)
        except OSError:
            os.rename(old, local)
            raise
        _remove(old)
    elif temp.is_dir():
        os.rename(temp, local)
    else:
        os.replace(temp, local)


def _pulled_and_unchanged(db, area, record: Record, role: str, origin: Path) -> bool:
    """A file this machine pulled before whose studio file still has the size and mtime
    it had then (the check ``readable_path`` trusts too)."""
    if not origin.is_file():
        return False  # a folder's mtime does not change when a file inside it does
    pulled = db.pulled_from(area.project_id, record.id, role)
    if pulled is None:
        return False
    try:
        stat = os.stat(origin)
    except OSError:
        return False
    return (stat.st_size, stat.st_mtime_ns) == tuple(pulled)


def _studio_differs(origin: Path, expected: str) -> bool:
    """The studio's file does not match its record (not just a copy that went wrong)."""
    try:
        return _hash(origin)[0] != expected
    except OSError:
        return False


def _first_missing(folder: Path) -> Path | None:
    """The outermost folder of ``folder`` and its parents that does not exist yet."""
    missing = None
    while not folder.exists() and folder.parent != folder:
        missing, folder = folder, folder.parent
    return missing


def _remove_empty(folder: Path, upto: Path | None) -> None:
    """Remove the empty folders a refused copy made, from ``folder`` up to ``upto``."""
    if upto is None:
        return
    while True:
        try:
            folder.rmdir()
        except OSError:
            return
        if folder == upto:
            return
        folder = folder.parent


# The local files ---------------------------------------------------------------------


def local_files(engine: Engine) -> list[dict[str, Any]]:
    """Every local copy of this project's area the DB knows, with where it stands."""
    area = engine.local.area()
    if area is None or not area.root.is_dir():
        return []
    out = []
    for row in engine.local.db().files(area.project_id):
        record = engine.index.find(row.record_id)
        path = area.path(row.rel_path)
        state = engine.local.storage_state([row.record_id]).get(row.record_id, {})
        work_id = _work_of(engine, record) if record else ""
        work = engine.index.find(work_id) if work_id else None
        out.append(
            {
                **row.to_dict(),
                "path": str(path),
                "exists": path.exists(),
                "number": int(record.body.get("number", 0)) if record else 0,
                "kind": record.kind if record else "",
                "work_id": work_id,
                # Named here: a dependency copied with a version may be in a category the
                # hub is not showing.
                "work_name": str(work.body.get("name") or "") if work is not None else "",
                "where": state.get("where"),
                "badge": state.get("badge"),
                "unsent": bool(state.get("unsent")),
            }
        )
    return out


def _work_of(engine: Engine, record: Record) -> str:
    if record.kind == "work_version":
        return record.parent_id or ""
    publish = engine.index.find(record.parent_id or "")
    return (publish.parent_id or "") if publish is not None else ""


def _open_here(engine: Engine, record: Record, presence: dict[str, list] | None = None) -> bool:
    """A DCC on this machine has this version open (its presence note says so).
    ``presence`` caches the notes by work id for one plan. A note counts whatever its age
    (ZBrush never refreshes its own) unless a crash left it behind (``_left_behind``)."""
    work_id = _work_of(engine, record)
    if not work_id:
        return False
    notes = presence.get(work_id) if presence is not None else None
    if notes is None:
        try:
            notes = engine.store.read_presence(work_id)
        except Exception:  # noqa: BLE001 - presence is advisory: assume it may be open
            return True
        if presence is not None:
            presence[work_id] = notes
    for note in notes:
        if not same_host(note.host, engine.ctx.host):
            continue
        opened = note.info.get("work_version_id")
        if (opened is None or opened == record.id) and not _left_behind(note):
            return True
    return False


def _left_behind(note: Presence) -> bool:
    """A note of this machine whose writer is certainly gone: its process no longer runs
    and it was not written for ``DEFAULT_EXPIRE_AFTER`` (by this machine's own clock). Both,
    because each alone can be wrong: a DCC with no hub does not refresh its note, and one in
    a container has a process id this process cannot see. Any doubt keeps the note."""
    from tik_manager5.sidecar.discovery import pid_alive

    written = parse_time(note.heartbeat_at)
    if note.pid <= 0 or written is None:
        return False
    if datetime.now(timezone.utc) - written <= DEFAULT_EXPIRE_AFTER:
        return False
    try:
        return not pid_alive(note.pid)
    except (OSError, OverflowError):
        return False


def clean_plan(
    engine: Engine,
    *,
    limit_gb: float | None = None,
    include_deleted_unsent: bool = False,
    only: set[str] | None = None,
) -> list[CleanItem]:
    """Free Local Space, planned: every local copy with what would happen to it and why.
    ``remove``: the studio holds the same bytes (both hashed), it is not changed since its
    send and not open here. With ``limit_gb`` only the least recently used are removed,
    until the area fits. A deleted, never-sent version is ``remove_lost`` only with
    ``include_deleted_unsent``. With ``only`` (paths), the other copies are left out of the
    plan (a copy gone from disk is still forgotten). Nothing is removed here."""
    area = engine.local.area()
    if area is None or not area.root.is_dir():
        return []
    db = engine.local.db()
    engine.refresh()
    items: list[CleanItem] = []
    presence: dict[str, list] = {}
    for row in db.files(area.project_id):
        path = area.path(row.rel_path)
        if not path.exists():
            db.forget(area.project_id, row.record_id, row.role)
            db.forget_pull(area.project_id, row.record_id, row.role)
            continue
        if only is not None and str(path) not in only:
            continue
        record = engine.index.find(row.record_id)
        size = _size(path)
        item = CleanItem(
            row.record_id,
            row.role,
            row.rel_path,
            str(path),
            size,
            "keep",
            "",
            number=int(record.body.get("number", 0)) if record else 0,
            kind=record.kind if record else "",
            last_used=row.last_used,
        )
        items.append(item)
        if record is None:
            item.reason = "its record is not known here yet"
            continue
        unsent = (
            body_storage(record) == "local" and storage_annotation(engine.index, record.id) is None
        )
        if unsent:
            if engine.index.is_deleted(record.id) and include_deleted_unsent:
                item.action, item.reason = (
                    "remove_lost",
                    "deleted and never sent: removing it records it as lost",
                )
            elif engine.index.is_deleted(record.id):
                item.reason = "deleted but never sent: tick it to remove it and record the loss"
            else:
                item.reason = "only on this machine: send it first"
            continue
        if body_storage(record) == "local" and db.changed_since_sent(
            area.project_id, record.id, path, row.role
        ):
            item.reason = "saved again after it was sent: send it first"
            continue
        if _open_here(engine, record, presence):
            item.reason = "open in an application on this machine"
            continue
        origin = engine.ctx.abs_path(row.rel_path)
        if not origin.exists():
            item.reason = "not at the studio (or the studio is out of reach)"
            continue
        if _hash(origin)[0] != _hash(path)[0]:
            item.reason = "the studio's copy is different: kept"
            continue
        item.action, item.reason = "remove", "the studio has the same file (verified)"
    if limit_gb is not None:
        limit = int(float(limit_gb) * 1024**3)
        total = sum(i.size for i in items)
        # Least recently used first: last_used is this machine's own clock, never compared
        # with another machine's.
        for item in sorted(
            (i for i in items if i.action == "remove"), key=lambda i: (i.last_used or 0, i.path)
        ):
            if total <= limit:
                item.action, item.reason = "keep", "recently used; within the cache limit"
                continue
            total -= item.size
    return items


def clean(
    engine: Engine,
    paths: Iterable[str] | None = None,
    *,
    limit_gb: float | None = None,
    include_deleted_unsent: bool = False,
) -> list[CleanItem]:
    """Free Local Space: remove the planned copies (only ``paths`` of the plan when given),
    checking each again first. Returns what was removed."""
    chosen = {str(p) for p in paths} if paths is not None else None
    area = engine.local.area()
    db = engine.local.db()
    removed = []
    # Without a limit the copies not chosen do not matter: they are not hashed or checked.
    for item in clean_plan(
        engine,
        limit_gb=limit_gb,
        include_deleted_unsent=include_deleted_unsent,
        only=chosen if limit_gb is None else None,
    ):
        if item.action == "keep" or (chosen is not None and item.path not in chosen):
            continue
        path = Path(item.path)
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        db.forget(area.project_id, item.record_id, item.role)
        db.forget_pull(area.project_id, item.record_id, item.role)
        if item.action == "remove_lost":
            from tik_manager5.localization.actions import mark_lost

            mark_lost(engine, item.record_id, "removed by Free Local Space before it was sent")
        removed.append(item)
    return removed


def verify(engine: Engine) -> list[dict[str, Any]]:
    """Re-hash every local copy against what it should be: ``[{record_id, role, path,
    problem}]``, empty when all are intact."""
    area = engine.local.area()
    if area is None or not area.root.is_dir():
        return []
    db = engine.local.db()
    problems = []
    for row in db.files(area.project_id):
        path = area.path(row.rel_path)
        record = engine.index.find(row.record_id)
        what = f"v{int(record.body.get('number', 0)):03d}" if record else row.record_id
        if not path.exists():
            if (
                record is not None
                and body_storage(record) == "local"
                and storage_annotation(engine.index, record.id) is None
            ):
                problems.append(
                    {
                        "record_id": row.record_id,
                        "role": row.role,
                        "path": str(path),
                        "problem": f"{what} is gone from this machine and was never sent.",
                    }
                )
            continue
        owned = record is not None and body_storage(record) == "local"
        if owned and db.changed_since_sent(area.project_id, row.record_id, path, row.role):
            continue  # saved again on purpose; the next send checks it
        expected = row.sha256
        if record is not None and row.state == "local":
            expected = _expected(engine, record, row.role or None)[0] or expected
        if expected and _hash(path)[0] != expected:
            problems.append(
                {
                    "record_id": row.record_id,
                    "role": row.role,
                    "path": str(path),
                    "problem": f"{what}'s local copy does not match its sha256.",
                }
            )
        else:
            db.touch(area.project_id, row.record_id, row.role)
    return problems


def relink(engine: Engine) -> int:
    """After the Local Cache Folder moved: find this project's local copies in the area at
    the current folder and remember them again. Returns how many."""
    area = engine.local._ready_area()
    db = engine.local.db()
    engine.refresh()
    count = 0
    for kind in VERSION_KINDS:
        for record in engine.index.records(kind):
            for role in _roles(record):
                try:
                    rel, role_name, _folder = version_rel_path(record, role)
                except ValueError:
                    continue
                if not rel.strip():
                    continue
                local = area.path(rel)
                if not local.exists():
                    continue
                annotation = storage_annotation(engine.index, record.id)
                sent = annotation.get("sha256") if annotation else None
                if body_storage(record) == "local" and annotation is None:
                    state = "local"
                elif body_storage(record) == "local":
                    state = "sent"
                else:
                    state = "pulled"
                db.record_file(
                    area.project_id,
                    record.id,
                    rel,
                    local,
                    role=role_name or "",
                    sha256=_hash(local)[0],
                    sent_sha256=sent if state == "sent" else None,
                    state=state,
                )
                count += 1
    return count


def unsent_report(engine: Engine) -> list[dict[str, Any]]:
    """The Unsent Work report for leads: per artist and machine, the versions saved there
    and never sent. ``oldest`` is the writer's own time, for display only."""
    from tik_manager5.localization.actions import unsent_versions

    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for record in unsent_versions(engine):
        key = (owner_of(record), str(record.host or ""))
        group = groups.setdefault(
            key, {"owner": key[0], "host": key[1], "versions": [], "oldest": record.created_at}
        )
        group["versions"].append(
            {
                "record_id": record.id,
                "kind": record.kind,
                "number": int(record.body.get("number", 0)),
                "work_id": _work_of(engine, record),
                "requests": len(engine.index.annotations(record.id, "sync_request")),
            }
        )
        group["oldest"] = min(group["oldest"], record.created_at)
    return [groups[k] for k in sorted(groups)]


def _size(path: Path) -> int:
    if path.is_dir():
        return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return path.stat().st_size
