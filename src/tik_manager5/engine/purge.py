"""Purging deleted files from disk (TM5-148).

A delete in TM5 is an annotation: nothing on disk moves, so a delete can always be undone,
and nothing is reclaimed. TM4 had Purge Project Purgatory for that. Here an owner
(``configure``) lists what is deleted, oldest first, with the files and their sizes from the
records' own manifests (``plan``), then removes the chosen ones (``purge``). Each work
version and publish version whose files went gets a ``purged`` annotation listing every
file with its sha256 and size, and the deleted record at the top gets one too, so the
records explain the missing files and a restore is refused instead of bringing back
versions without files. Purging the local cache of localized work comes with TM5-136.

**Delete Permanently** (``preview``, ``delete_permanently``) is the same purge started
from one work, work version or publish version, deleted or not: it shows the files and
their sizes, deletes what is not deleted yet (with the reason), then purges it at once.
For a big accidental save or publish nobody has to wait for an owner's purge.

**Who may purge** follows who may delete (``purge_action``): an artist purges their own
work version, or their own work, while nothing was published from it (TM4 let the author
delete those too); anything else is an owner's (``purge``: ``delete_nonempty``).

**Safety.** Every item says who still uses its versions (``used_by``: work versions and
publish versions that list them as inputs, or recorded an ingest of them, TM5-175, and are
not deleted themselves) and, for a publish version, whether it is LIVE now (``live``).
A purge refuses an item that is still used unless ``allow_used`` is given, so the scenes
that load it are never broken without a person seeing which ones first.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from tik_manager5.core.annotations import input_field
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.records import utc_now
from tik_manager5.engine.deletion import delete_action, deleted_info
from tik_manager5.engine.errors import WrongKind
from tik_manager5.engine.protect import remove_tree, unprotect

__all__ = [
    "PurgeFile",
    "PurgeItem",
    "PurgeResult",
    "StillUsed",
    "delete_permanently",
    "plan",
    "preview",
    "purge",
    "purge_action",
]

#: What a purge starts from: a record deleted on its own (nothing above it deleted).
PURGE_KINDS = (
    "subproject",
    "task",
    "category",
    "work",
    "publish",
    "work_version",
    "publish_version",
)
VERSION_KINDS = ("work_version", "publish_version")


@dataclass(frozen=True)
class PurgeFile:
    path: str  # relative to the project root, POSIX
    size: int | None  # from the record's manifest when it has one
    sha256: str | None
    folder: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "size": self.size, "sha256": self.sha256, "folder": self.folder}


@dataclass
class PurgeItem:
    record_id: str
    kind: str
    path: str  # the labels from the top, as the hub shows them
    deleted_by: str
    deleted_at: str
    reason: str
    #: work version / publish version id -> its files.
    versions: dict[str, list[PurgeFile]] = field(default_factory=dict)
    #: The action purging it needs (``purge_own`` or ``purge``).
    action: str = "purge"
    #: Who still uses its versions: ``{id, kind, number, path, uses, current}``.
    used_by: list[dict[str, Any]] = field(default_factory=list)
    #: Its publish versions that are LIVE now: ``{number, others}`` (others: publish
    #: versions the publish keeps).
    live: list[dict[str, Any]] = field(default_factory=list)
    #: False until the delete (``preview`` of a record that is not deleted yet).
    deleted: bool = True

    @property
    def files(self) -> list[PurgeFile]:
        return [f for files in self.versions.values() for f in files]

    @property
    def size(self) -> int:
        return sum(f.size or 0 for f in self.files)

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "kind": self.kind,
            "path": self.path,
            "deleted_by": self.deleted_by,
            "deleted_at": self.deleted_at,
            "reason": self.reason,
            "versions": len(self.versions),
            "files": [f.to_dict() for f in self.files],
            "size": self.size,
            "action": self.action,
            "used_by": [dict(u) for u in self.used_by],
            "live": [dict(v) for v in self.live],
            "deleted": self.deleted,
        }


@dataclass
class PurgeResult:
    purged: list[str] = field(default_factory=list)  # record ids purged
    removed: list[PurgeFile] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)  # files already gone
    #: Files that could not be removed (in use, read-only, outside the project): path, error.
    failed: list[dict[str, str]] = field(default_factory=list)
    freed: int = 0
    #: Items left alone because something still uses them (no ``allow_used``).
    blocked: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "purged": list(self.purged),
            "removed": [f.to_dict() for f in self.removed],
            "missing": list(self.missing),
            "failed": [dict(f) for f in self.failed],
            "freed": self.freed,
            "blocked": [dict(b) for b in self.blocked],
        }


class StillUsed(ValueError):
    """Purging would remove files that other work versions or publish versions use."""

    def __init__(self, items: list[PurgeItem]):
        self.items = items
        users = [u for item in items for u in item.used_by]
        names = ", ".join(f"{u['path']}" for u in users[:5])
        more = f" and {len(users) - 5} more" if len(users) > 5 else ""
        super().__init__(
            f"{len(users)} version{'s' if len(users) != 1 else ''} still use it: {names}{more}"
        )


def _label_path(index, record_id: str) -> str:
    out = []
    for ancestor_id in reversed(index.lineage(record_id)):
        record = index.find(ancestor_id)
        if record is None or record.kind == "project":
            continue
        if record.kind in VERSION_KINDS:
            out.append(f"v{int(record.body.get('number') or 0):03d}")
        elif record.kind == "publish":
            out.append("publish")
        else:
            out.append(index.label(ancestor_id))
    return "/".join(out)


def _stat_size(engine, rel: str) -> int | None:
    try:
        return engine.ctx.abs_path(rel).stat().st_size
    except OSError:
        return None


def _version_files(engine, record) -> list[PurgeFile]:
    index = engine.index
    body = record.body
    files: list[PurgeFile] = []
    if record.kind == "work_version":
        scene = body.get("scene_path")
        if scene:
            if body.get("folder"):
                pieces = body.get("scene_files") or {}
                size = sum(int(v[1]) for v in pieces.values() if isinstance(v, list) and len(v) > 1)
                files.append(PurgeFile(scene, size, None, folder=True))
            else:
                sha = index.value(record.id, "scene_sha256") or body.get("scene_sha256")
                files.append(PurgeFile(scene, _stat_size(engine, scene), sha))
        if body.get("thumbnail"):
            files.append(PurgeFile(body["thumbnail"], _stat_size(engine, body["thumbnail"]), None))
        files += _replaced_thumbnails(engine, record)
        files += _previews(engine, record)
        files += _review_pictures(engine, record)
    else:
        for element in body.get("elements") or []:
            if element.get("path"):
                files.append(
                    PurgeFile(
                        element["path"],
                        element.get("size"),
                        element.get("sha256"),
                        folder=bool(element.get("bundled") or element.get("files")),
                    )
                )
        from tik_manager5.engine.publishing import MANIFEST_NAME

        manifest = engine.ctx.rel_path(engine.publishing.package_dir(record) / MANIFEST_NAME)
        files.append(PurgeFile(manifest, _stat_size(engine, manifest), None))
        if body.get("thumbnail"):
            files.append(
                PurgeFile(
                    body["thumbnail"],
                    _stat_size(engine, body["thumbnail"]),
                    body.get("thumbnail_sha256"),
                )
            )
        files += _replaced_thumbnails(engine, record)
        files += _previews(engine, record)
        files += _review_pictures(engine, record)
    # A path written more than once (a kept conflict re-writes its value) is one file.
    seen: set[str] = set()
    unique: list[PurgeFile] = []
    for entry in files:
        if entry.path not in seen:
            seen.add(entry.path)
            unique.append(entry)
    return unique


def _replaced_thumbnails(engine, record) -> list[PurgeFile]:
    """Thumbnails that replaced the version's own (TM5-151) go with it."""
    from tik_manager5.engine.thumbnails import thumbnail_files

    return [
        PurgeFile(f["path"], f.get("size"), f.get("sha256"))
        for f in thumbnail_files(engine.index, record)
    ]


def _previews(engine, record) -> list[PurgeFile]:
    """The version's previews (TM5-152) go with it."""
    from tik_manager5.engine.previews import preview_files

    return [
        PurgeFile(f["path"], f.get("size"), f.get("sha256"))
        for f in preview_files(engine.index, record)
    ]


def _review_pictures(engine, record) -> list[PurgeFile]:
    """The pictures of the notes on the version (TM5-200) go with it."""
    from tik_manager5.engine.reviews import review_files

    return [
        PurgeFile(f["path"], f.get("size"), f.get("sha256"))
        for f in review_files(engine.index, record)
    ]


def _purged(index, record_id: str) -> dict[str, Any] | None:
    value = index.value(record_id, "purged")
    return value if isinstance(value, dict) else None


def _versions_under(index, record) -> list:
    if record.kind in VERSION_KINDS:
        return [record]
    out, stack = [], [record.id]
    while stack:
        parent = stack.pop()
        for child in index.children(parent, include_deleted=True):
            if child.kind in VERSION_KINDS:
                out.append(child)
            elif child.kind != "annotation":
                stack.append(child.id)
    return sorted(out, key=lambda r: r.id)


def purge_action(index, principal, record) -> str:
    """``purge_own`` where deleting ``record`` is the author's own (``delete_own``: their
    work version, or their work, with nothing published from it), else ``purge``."""
    return "purge_own" if delete_action(index, principal, record) == "delete_own" else "purge"


def _allowed(engine, action: str, target_id: str | None) -> bool:
    try:
        engine.authorize(action, target_id)
    except PermissionDenied:
        return False
    return True


def _item(engine, record, info: dict[str, Any] | None) -> PurgeItem:
    """``record``'s item: the files of every version under it not purged yet (or what an
    earlier purge left behind)."""
    index = engine.index
    info = info or {}
    item = PurgeItem(
        record.id,
        record.kind,
        _label_path(index, record.id),
        info.get("by") or "",
        info.get("at") or "",
        info.get("reason") or "",
        deleted=bool(info),
    )
    for version in _versions_under(index, record):
        files = _version_files(engine, version)
        done = _purged(index, version.id)
        if done is not None:  # purged already: only what it could not remove then
            left = {f.get("path") for f in done.get("failed") or []}
            files = [f for f in files if f.path in left]
        if files:
            item.versions[version.id] = files
    return item


def _consumers(index, version_id: str) -> list:
    """Work versions and publish versions that use ``version_id``: listed in their
    ``inputs``, or an ingest of it recorded on a work version and not removed (TM5-175)."""
    out = {r.id: r for r in index.consumers_of(version_id, include_deleted=True)}
    field_name = input_field(version_id)
    for target_id in index.annotation_targets(field_name):
        value = index.value(target_id, field_name)
        if isinstance(value, dict) and value.get("state") == "in":
            record = index.find(target_id)
            if record is not None:
                out.setdefault(record.id, record)
    return [out[k] for k in sorted(out)]


def _number_text(record) -> str:
    return f"v{int(record.body.get('number') or 0):03d}"


def _mark_use(engine, items: list[PurgeItem]) -> None:
    """Fill each item's ``used_by`` (users outside everything being purged, not deleted)
    and ``live`` (its publish versions that are LIVE now)."""
    index = engine.index
    purging = {i.record_id for i in items}
    for item in items:
        seen: set[str] = set()
        for version in _versions_under(index, index.get(item.record_id)):
            for user in _consumers(index, version.id):
                if user.id in seen:
                    continue
                lineage = index.lineage(user.id)
                if purging & set(lineage):
                    continue  # it goes too
                if any(index.is_deleted(a) for a in lineage):
                    continue
                seen.add(user.id)
                if user.kind == "work_version":
                    latest = index.latest_work_version(user.parent_id)
                    current = latest is not None and latest.id == user.id
                else:
                    live = engine.publishing._resolve_current(user.parent_id)
                    current = live is not None and live.id == user.id
                item.used_by.append(
                    {
                        "id": user.id,
                        "kind": user.kind,
                        "number": int(user.body.get("number") or 0),
                        "path": _label_path(index, user.id),
                        "uses": f"{_label_path(index, version.id)}",
                        "current": current,
                    }
                )
        if item.kind == "publish_version" and not item.deleted:
            record = index.get(item.record_id)
            live = engine.publishing._resolve_current(record.parent_id)
            if live is not None and live.id == record.id:
                others = [
                    v
                    for v in index.publish_versions(record.parent_id)
                    if v.id not in purging and v.id != record.id
                ]
                item.live.append({"number": _number_text(record), "others": len(others)})
        item.used_by.sort(key=lambda u: (u["path"], u["id"]))


def plan(
    engine,
    under_id: str | None = None,
    older_than_days: float | None = None,
    *,
    now: datetime | None = None,
    only: set[str] | None = None,
) -> list[PurgeItem]:
    """What a purge would remove: each record deleted on its own (nothing above it
    deleted, not purged yet), deleted more than ``older_than_days`` ago, under
    ``under_id`` when given, with the files of every work version and publish version
    under it. Oldest delete first. An owner (``purge``) sees every item; anyone else only
    what they may purge themselves (``purge_own``). Reads no file but a ``stat`` for
    sizes the records do not hold. ``only`` limits the plan to these record ids (used by
    ``purge``); a record named there is planned even under a deleted parent."""
    index = engine.index
    index.refresh()
    projects = index.records("project")
    owner = _allowed(engine, "purge", projects[0].id if projects else None)
    cutoff = None
    if older_than_days is not None:
        cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=float(older_than_days))
    items: list[PurgeItem] = []
    for kind in PURGE_KINDS:
        for record in index.records(kind):
            if only is not None and record.id not in only:
                continue
            info = deleted_info(index, record.id)
            if info is None:
                continue
            done = _purged(index, record.id)
            if done is not None and not done.get("failed"):
                continue  # purged already, nothing left over
            lineage = index.lineage(record.id)
            if under_id is not None and under_id not in lineage:
                continue
            if only is None and any(index.is_deleted(a) for a in lineage[1:]):
                continue  # purged with the record above it
            if cutoff is not None and _parse(info["at"]) > cutoff:
                continue
            action = purge_action(index, engine.principal, record)
            if not owner and (action != "purge_own" or not _allowed(engine, action, record.id)):
                continue
            item = _item(engine, record, info)
            item.action = action
            # Named on purpose (Delete Permanently), a record with no files left (an empty
            # work, or one whose versions were purged one by one) is planned too: its
            # purge frees its name.
            if item.versions or (only is not None and done is None):
                items.append(item)
    items.sort(key=lambda i: (i.deleted_at, i.record_id))
    _mark_use(engine, items)
    return items


def _top_only(index, record_ids: list[str]) -> list[str]:
    """``record_ids`` without the ones under another of them, in order, each once."""
    wanted = list(dict.fromkeys(record_ids))
    chosen = set(wanted)
    return [r for r in wanted if not (chosen & set(index.lineage(r)[1:]))]


def preview(engine, record_ids: list[str]) -> list[PurgeItem]:
    """What Delete Permanently would remove for these works, work versions, publish
    versions (or structure), deleted or not: their files and sizes, who uses them, which
    is LIVE. Raises ``PermissionDenied`` when the person may not purge one of them."""
    index = engine.index
    index.refresh()
    items = []
    for record_id in _top_only(index, record_ids):
        record = engine.ctx.get(record_id)
        if record.kind not in PURGE_KINDS:
            raise WrongKind(f"{record_id} is a {record.kind}; it cannot be purged")
        action = purge_action(index, engine.principal, record)
        engine.authorize(action, record.id)
        item = _item(engine, record, deleted_info(index, record.id))
        item.action = action
        items.append(item)
    _mark_use(engine, items)
    return items


def delete_permanently(
    engine, record_ids: list[str], reason: str = "", *, allow_used: bool = False
) -> PurgeResult:
    """Delete (when not deleted yet, keeping ``reason``) and purge these records in one go:
    their files leave the disk and they can no longer be restored. Refused with
    ``StillUsed`` while other versions use them, unless ``allow_used``."""
    items = preview(engine, record_ids)
    used = [i for i in items if i.used_by]
    if used and not allow_used:
        raise StillUsed(used)
    for item in items:
        if item.deleted:
            continue
        if item.kind in VERSION_KINDS:
            engine.delete_version(item.record_id, reason)
        else:
            engine.projects.delete(engine.principal, item.record_id, reason)
    return purge(engine, [i.record_id for i in items], allow_used=allow_used)


def _parse(stamp: str) -> datetime:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return datetime.max.replace(tzinfo=timezone.utc)


def _strictly_inside(root_resolved: Path, path: Path) -> bool:
    """``path`` resolves to somewhere under ``root_resolved`` (already resolved), not to it."""
    resolved = path.resolve()
    return resolved != root_resolved and resolved.is_relative_to(root_resolved)


def _remove(engine, entry: PurgeFile, root_resolved: Path) -> tuple[PurgeFile | None, int]:
    """Remove one file or folder; returns what was removed (with its hash) and its size."""
    from tik_manager5.engine.publishing import hash_file

    target = engine.ctx.abs_path(entry.path)
    if not _strictly_inside(root_resolved, target):
        raise ValueError(f"refusing to purge {entry.path!r}: it is not inside the project")
    if target.is_dir() and not target.is_symlink():
        size = sum(p.stat().st_size for p in target.rglob("*") if p.is_file())
        remove_tree(target)
        return PurgeFile(entry.path, size, entry.sha256, folder=True), size
    if not target.exists() and not target.is_symlink():
        return None, 0
    sha, size = entry.sha256, entry.size
    if target.is_file() and (sha is None or size is None):
        sha, size = hash_file(target)
    if target.is_file() and not os.access(target, os.W_OK):
        unprotect(target)  # a read-only published file (publish.write_protect)
    target.unlink()
    return PurgeFile(entry.path, size, sha), size or 0


def _prune_empty(root_resolved: Path, start: Path) -> None:
    current = start
    while _strictly_inside(root_resolved, current):
        try:
            current.rmdir()  # only when empty
        except OSError:
            return
        current = current.parent


def purge(
    engine,
    record_ids: list[str],
    *,
    older_than_days: float | None = None,
    now: datetime | None = None,
    allow_used: bool = False,
) -> PurgeResult:
    """Remove the files of the deleted records ``record_ids`` (as ``plan`` lists them)
    and write their ``purged`` annotations. A record no longer deleted, or one the person
    may not purge, is skipped. One still used by other versions is left alone and reported
    in ``blocked`` unless ``allow_used``. Files already gone are reported in ``missing``;
    files that could not be removed (open in a DCC, locked) in ``failed``. A version of
    which anything went gets its ``purged`` annotation all the same, so what went keeps its
    hash and blocks a restore, and its ``failed`` files are planned again for a later
    purge. A version of which nothing went gets none and stays restorable; so does the top
    record when no version under it was purged."""
    index = engine.index
    wanted = set(_top_only(index, list(record_ids)))
    items = plan(engine, None, older_than_days, now=now, only=wanted)
    root_resolved = engine.project_root.resolve()
    result = PurgeResult()
    by = engine.principal.id
    for item in items:
        if item.used_by and not allow_used:
            result.blocked.append(
                {"record_id": item.record_id, "path": item.path, "used_by": item.used_by}
            )
            continue
        if not item.versions:  # nothing on disk: only the name to free
            engine.projects.annotate(
                engine.principal,
                item.record_id,
                "purged",
                {"at": utc_now(), "by": by, "files": [], "versions": [], "failed": []},
                reserved=True,
                action=item.action,
            )
            result.purged.append(item.record_id)
            continue
        purged_versions, item_failed = [], []
        for version_id, files in item.versions.items():
            removed, missing, failed = [], [], []
            for entry in files:
                try:
                    done, size = _remove(engine, entry, root_resolved)
                except (OSError, ValueError) as exc:
                    failed.append({"path": entry.path, "error": str(exc)})
                    continue
                if done is None:
                    missing.append(entry.path)
                    continue
                removed.append(done)
                result.freed += size
                _prune_empty(root_resolved, engine.ctx.abs_path(entry.path).parent)
            result.removed.extend(removed)
            result.missing.extend(missing)
            result.failed.extend(failed)
            item_failed.extend(failed)
            if not (removed or missing):
                continue  # nothing went: the version is untouched and stays restorable
            before = _purged(index, version_id) or {}  # an earlier purge that left files
            engine.projects.annotate(
                engine.principal,
                version_id,
                "purged",
                {
                    "at": utc_now(),
                    "by": by,
                    "files": list(before.get("files") or []) + [f.to_dict() for f in removed],
                    "missing": list(before.get("missing") or []) + missing,
                    "failed": failed,
                },
                reserved=True,
                action=item.action,
            )
            purged_versions.append(version_id)
        if not purged_versions:
            continue
        if item.record_id not in item.versions:
            before = _purged(index, item.record_id) or {}
            engine.projects.annotate(
                engine.principal,
                item.record_id,
                "purged",
                {
                    "at": utc_now(),
                    "by": by,
                    "files": [],
                    "versions": sorted(set(before.get("versions") or []) | set(purged_versions)),
                    "failed": item_failed,
                },
                reserved=True,
                action=item.action,
            )
        result.purged.append(item.record_id)
    return result


def human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"
