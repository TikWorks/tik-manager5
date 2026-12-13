"""What a version picker offers for one work (TM5-168): its work versions and its publish
versions' elements, each with the path this machine reads it from (its local copy
when it holds one, decision 0014).

A DCC or a tool asks for a path to put in a field (Trigger's file fields, TM4's picker);
nothing is loaded. Every choice names its work (``work_id``) and, once the work is
published, its publish (``publish_id``), so a caller can keep a reference that follows
the publish (Trigger's ``tik:<publish_id>?via=live``) rather than a path. The publish's
**LIVE** and **PROMOTED** pointers come first (``kind`` ``publish``, ``via``), as the
version each resolves to now; ``published_only`` leaves the work versions out (a field
that only reads). ``extensions`` keeps what a field takes: a file with one of them, or a
bundle folder holding one (the path is then that file inside it, as TM4's picker did).
Newest first; deleted and omitted versions are left out.
"""

from __future__ import annotations

import errno
import stat
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from tik_manager5.engine.omit import omitted_info

__all__ = ["pick_candidates"]


def _normalised(extensions: Iterable[str]) -> tuple[str, ...]:
    return tuple(
        (e if e.startswith(".") else "." + e).lower() for e in extensions if e and e.strip()
    )


# What every Python's Path.is_dir()/exists() read as "not there" rather than raise.
_MISSING_ERRNOS = (errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP)
_MISSING_WINERRORS = (21, 123, 1921)  # not ready, invalid name, cannot resolve


def _resolve(path: Path, extensions: tuple[str, ...]) -> Path | None:
    """``path`` when it fits ``extensions``; for a folder, the first file inside that does."""
    try:
        found = path.stat()  # one stat answers both is_dir and exists
    except OSError as exc:
        if exc.errno not in _MISSING_ERRNOS and (
            getattr(exc, "winerror", None) not in _MISSING_WINERRORS
        ):
            return _resolve_slow(path, extensions)  # as this Python's pathlib reads it
        found = None
    except ValueError:  # an unrepresentable path (a NUL in it), as is_dir/exists read it
        found = None
    if found is not None and stat.S_ISDIR(found.st_mode):
        return _in_folder(path, extensions)
    if extensions and path.suffix.lower() not in extensions:
        return None
    return path if found is not None else None


def _resolve_slow(path: Path, extensions: tuple[str, ...]) -> Path | None:
    if path.is_dir():
        return _in_folder(path, extensions)
    if extensions and path.suffix.lower() not in extensions:
        return None
    return path if path.exists() else None


def _in_folder(path: Path, extensions: tuple[str, ...]) -> Path | None:
    if not extensions:
        return path
    # Suffix first, then stat in sorted order only until the first real file: a bundled
    # element (an image sequence) is not stat'd file by file.
    for p in sorted(p for p in path.rglob("*") if p.suffix.lower() in extensions):
        if p.is_file():
            return p
    return None


def role_fits(role: str, roles: tuple[str, ...]) -> bool:
    """``role`` is one of ``roles`` (or ``<role>_<more>`` of one: ``joints_head``); any
    role when ``roles`` is empty."""
    return not roles or any(role == want or role.startswith(f"{want}_") for want in roles)


def _elements(engine: Any, version: Any, wanted: tuple[str, ...], roles: tuple[str, ...] = ()):
    """``(role, path)`` of each of a publish version's elements that fits ``wanted`` (and
    ``roles``)."""
    for element in version.body.get("elements") or ():
        if not role_fits(str(element.get("role") or ""), roles):
            continue
        rel = str(element.get("path") or "")
        found = _resolve(engine.ctx.file_path(version, rel), wanted) if rel else None
        if found is not None:
            yield str(element.get("role") or ""), found


def _about(version: Any) -> dict[str, Any]:
    """Who saved ``version``, when, and its notes, for a picker's columns and details."""
    body = version.body
    return {
        "created_by": str(body.get("author") or version.created_by or ""),
        "created_at": version.created_at,
        "notes": str(body.get("notes") or ""),
    }


def pick_candidates(
    engine: Any,
    work_id: str,
    extensions: Iterable[str] = (),
    published_only: bool = False,
    roles: Iterable[str] = (),
) -> list[dict[str, Any]]:
    """``[{id, kind, number, role, label, path, work_id, publish_id, via, created_by,
    created_at, notes}]`` for the work's
    versions whose file (or element) fits ``extensions``: the LIVE and PROMOTED pointers
    (``kind`` ``publish``, ``id`` the publish version each resolves to), then the publish
    versions, then the work versions (none with ``published_only``), newest first in
    each. ``roles`` keeps the publishes' elements of those roles only (Shape Author's
    ``joints`` of a rig), and then no work version: a work version has no role."""
    engine.authorize("read", work_id)
    roles = tuple(str(role) for role in roles if role)
    index = engine.index
    wanted = _normalised(extensions)
    work_label = index.label(work_id)
    out: list[dict[str, Any]] = []
    publish = engine.publish_of(work_id)
    if publish is not None:
        for via in ("live", "promoted"):
            pointed = engine.resolve(publish.id, via=via, refresh=False)
            if pointed is None:
                continue
            number = int(pointed.body.get("number", 0))
            for role, found in _elements(engine, pointed, wanted, roles):
                out.append(
                    {
                        "id": pointed.id,
                        "kind": "publish",
                        "via": via,
                        "number": number,
                        "role": role,
                        "label": f"{work_label} {via.upper()} (v{number:03d}) {role}",
                        "path": found.as_posix(),
                        "work_id": work_id,
                        "publish_id": publish.id,
                        **_about(pointed),
                    }
                )
        versions = index.publish_versions(publish.id)
        for version in sorted(versions, key=lambda v: -int(v.body.get("number", 0))):
            if index.is_deleted(version.id) or omitted_info(index, version.id):
                continue
            number = int(version.body.get("number", 0))
            for role, found in _elements(engine, version, wanted, roles):
                out.append(
                    {
                        "id": version.id,
                        "kind": "publish_version",
                        "number": number,
                        "role": role,
                        "label": f"{work_label} publish v{number:03d} {role}",
                        "path": found.as_posix(),
                        "work_id": work_id,
                        "publish_id": publish.id,
                        **_about(version),
                    }
                )
    if published_only or roles:
        return out
    for version in sorted(
        index.work_versions(work_id), key=lambda v: -int(v.body.get("number", 0))
    ):
        if omitted_info(index, version.id):
            continue
        rel = str(version.body.get("scene_path") or "")
        found = _resolve(engine.ctx.file_path(version, rel), wanted) if rel else None
        if found is None:
            continue
        number = int(version.body.get("number", 0))
        out.append(
            {
                "id": version.id,
                "kind": "work_version",
                "number": number,
                "role": "",
                "label": f"{work_label} v{number:03d}",
                "path": found.as_posix(),
                "work_id": work_id,
                "publish_id": publish.id if publish is not None else None,
                **_about(version),
            }
        )
    return out
