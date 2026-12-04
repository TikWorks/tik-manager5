"""Ask to Send and Mark as Lost (decision 0014, item 7).

TM4 had no lost state and no way to ask the owner for a file: a teammate saw a red
warning and nothing to do about it. Here a teammate asks (a ``sync_request`` log
annotation, kept like notes; a send satisfies it, so nothing needs clearing) and the owner
sees who asked. When a disk dies, the owner or a configure holder marks the version lost,
per version or every unsent version of one machine at once; numbers are never reused.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tik_manager5.core.machine import same_host
from tik_manager5.core.records import Record
from tik_manager5.localization.storage import (
    STORAGE,
    SYNC_REQUEST,
    body_storage,
    owner_of,
    storage_annotation,
)

if TYPE_CHECKING:
    from tik_manager5.engine import Engine

__all__ = [
    "mark_host_lost",
    "mark_lost",
    "request_send",
    "sync_requests",
    "unsent_versions",
    "write_storage",
]

VERSION_KINDS = ("work_version", "publish_version")


def write_storage(engine: Engine, record_id: str, value: dict[str, Any], action: str) -> Record:
    """Write the reserved ``storage`` annotation (only this package does)."""
    return engine.projects.annotate(
        engine.principal, record_id, STORAGE, value, reserved=True, action=action
    )


def _version(engine: Engine, record_id: str) -> Record:
    record = engine.ctx.get(record_id)
    if record.kind not in VERSION_KINDS:
        raise ValueError(f"only work versions and publish versions have files: {record.kind}")
    return record


def _what(record: Record) -> str:
    return f"v{int(record.body.get('number', 0)):03d}"


def unsent(engine: Engine, record: Record) -> bool:
    """Saved on one machine and not sent, lost or purged since (from records alone)."""
    return body_storage(record) == "local" and storage_annotation(engine.index, record.id) is None


def mark_lost(engine: Engine, record_id: str, reason: str = "") -> Record:
    """Declare a version's file unrecoverable: ``storage {state: lost, reason}``. Its owner
    (``write_work_versions``) or a configure holder. Refused while the file is at the studio
    or on this machine: facts beat claims."""
    record = _version(engine, record_id)
    owner = owner_of(record)
    engine.authorize("mark_lost" if owner == engine.principal.id else "configure", record_id)
    found = engine.local.locate(record_id)
    if found.at_origin or found.local_copy:
        raise ValueError(f"{_what(record)} is not lost: {found.reason}")
    value = {"state": "lost", "reason": str(reason or "").strip()}
    return write_storage(engine, record_id, value, "mark_lost")


def unsent_versions(
    engine: Engine, host: str | None = None, *, refresh: bool = True
) -> list[Record]:
    """Every version saved on a machine (``host``, else any) and never sent, oldest number
    first per work: for the Unsent Work report and Mark every unsent version as lost.
    ``refresh=False`` for a caller that just caught the engine up."""
    if refresh:
        engine.refresh()
    out = []
    for kind in VERSION_KINDS:
        for record in engine.index.records(kind):
            # The in-memory checks first: most versions are at the studio, and is_deleted
            # is a query per version on the cache index.
            if not unsent(engine, record) or (
                host is not None and not same_host(record.host, host)
            ):
                continue
            if not engine.index.is_deleted(record.id):
                out.append(record)
    return sorted(out, key=lambda r: (r.parent_id or "", int(r.body.get("number", 0))))


def mark_host_lost(engine: Engine, host: str, reason: str = "") -> list[Record]:
    """Mark every unsent version saved on ``host`` as lost (a dead workstation). A
    configure holder, or the owner of every one of them. Versions whose file is still
    reachable here are left alone. Returns the annotations written."""
    reason = str(reason or "").strip() or f"{host} is gone"
    written = []
    for record in unsent_versions(engine, host):
        found = engine.local.locate(record.id)
        if found.at_origin or found.local_copy:
            continue
        owner = owner_of(record)
        engine.authorize("mark_lost" if owner == engine.principal.id else "configure", record.id)
        written.append(
            write_storage(engine, record.id, {"state": "lost", "reason": reason}, "mark_lost")
        )
    return written


def request_send(engine: Engine, record_id: str, note: str = "") -> Record:
    """Ask the owner to send a version saved on their machine (Ask to Send): a
    ``sync_request`` annotation. Anyone who may read its files."""
    record = _version(engine, record_id)
    engine.authorize("request_send", record_id)
    if not unsent(engine, record):
        found = engine.local.locate(record_id)
        raise ValueError(f"{_what(record)} needs no send: {found.reason}")
    return engine.projects.annotate(
        engine.principal, record_id, SYNC_REQUEST, {"note": str(note or "")}
    )


def sync_requests(
    engine: Engine, owner: str | None = None, *, refresh: bool = True
) -> list[dict[str, Any]]:
    """Pending Ask to Send requests: on versions still unsent, of ``owner`` (else anyone),
    ``{record_id, kind, number, work_id, host,
    owner, by, at, note}``, by work and number (never by clock). ``refresh=False`` for a
    caller that just caught the engine up."""
    if refresh:
        engine.refresh()
    out = []
    for kind in VERSION_KINDS:
        for record in engine.index.records(kind):
            if not unsent(engine, record) or engine.index.is_deleted(record.id):
                continue
            if owner is not None and owner_of(record) != owner:
                continue
            for ann in engine.index.annotations(record.id, SYNC_REQUEST):
                value = ann.body.get("value") if isinstance(ann.body.get("value"), dict) else {}
                work_id = record.parent_id or ""
                if kind == "publish_version":
                    publish = engine.index.find(work_id)
                    work_id = publish.parent_id if publish is not None else ""
                out.append(
                    {
                        "record_id": record.id,
                        "kind": kind,
                        "number": int(record.body.get("number", 0)),
                        "work_id": work_id,
                        "host": record.host,
                        "owner": owner_of(record),
                        "by": ann.created_by,
                        "at": ann.created_at,
                        "note": str(value.get("note") or ""),
                        "request_id": ann.id,
                    }
                )
    out.sort(key=lambda r: (r["work_id"], r["kind"], r["number"], r["by"], r["request_id"]))
    return out
