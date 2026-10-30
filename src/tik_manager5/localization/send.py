"""Send to Studio: a verified copy that lands at origin atomically (decision 0014, item 5).

TM4's sync was ``utils.move(local, origin)``: a share that dropped mid-copy left a partial
file at origin, every later sync was refused, and the move had deleted the artist's only
safety copy. Here a send

1. hashes the local copy;
2. copies it, 1 MiB at a time, to a hidden temp beside the target
   (``.<name>.<token>.tiksend``; a folder to ``.<name>.<token>.tiksend/``), and fsyncs it;
3. checks the copy's size and sha256;
4. links it into place with an exclusive create (``os.link`` refuses an existing file;
   without hard links: a lock file, an exists check and a rename; a folder: one rename),
   so it never overwrites and never moves;
5. only then writes the ``storage`` annotation ``{state: origin, sha256, size}``.

A send is safe to repeat: when origin already holds the same sha256 only the annotation is
written, which is also how a send resumes after a crash. A version saved again after its
send replaces origin only while origin still holds exactly what this machine sent and the
version is not frozen (published); otherwise it is refused and the artist saves a new
work version. The local copy stays as the working file.
"""

from __future__ import annotations

import contextvars
import os
import secrets
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tik_manager5.core.errors import IncrementVersionRequired, TikError
from tik_manager5.localization.storage import body_storage, owner_of, storage_annotation

if TYPE_CHECKING:
    from tik_manager5.core.records import Record
    from tik_manager5.engine import Engine

__all__ = [
    "SendRefused",
    "SendResult",
    "copy_verified",
    "place_exclusive",
    "send_version",
    "send_versions",
]

_CHUNK = 1024 * 1024
TEMP_SUFFIX = ".tiksend"

#: Called with every temp a copy starts (``tik_manager5.localization.queue`` remembers
#: them on the job, so whoever resumes a job a dead worker held removes its partial temp).
ON_TEMP: contextvars.ContextVar = contextvars.ContextVar("tik_send_on_temp", default=None)


class SendRefused(TikError):
    """The send cannot be done; the message says why in a sentence."""


@dataclass
class SendResult:
    record_id: str
    ok: bool
    message: str
    #: ``sent`` (copied now), ``already`` (origin had it; only recorded), ``replaced``
    #: (a newer save replaced what this machine had sent) or ``refused``.
    outcome: str = "sent"
    size: int = 0
    sha256: str = ""
    annotation_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "ok": self.ok,
            "message": self.message,
            "outcome": self.outcome,
            "size": self.size,
            "sha256": self.sha256,
            "annotation_id": self.annotation_id,
        }


def _hash(path: Path) -> tuple[str, int]:
    from tik_manager5.engine.publishing import hash_file

    return hash_file(path)


def _temp_beside(target: Path) -> Path:
    return target.parent / f".{target.name}.{secrets.token_hex(6)}{TEMP_SUFFIX}"


def note_temp(temp: Path) -> Path:
    """Tell the transfer queue (``ON_TEMP``) about a temp a copy is about to fill."""
    hook = ON_TEMP.get()
    if hook is not None:
        hook(temp)
    return temp


def _copy_file(src: Path, dst: Path, progress=None) -> None:
    with open(src, "rb") as reader, open(dst, "xb") as writer:
        while True:
            chunk = reader.read(_CHUNK)
            if not chunk:
                break
            writer.write(chunk)
            if progress is not None:
                progress(len(chunk))
        writer.flush()
        os.fsync(writer.fileno())


def copy_verified(src: Path, target: Path, sha256: str, size: int, progress=None) -> Path:
    """Copy ``src`` (a file or a folder) to a hidden temp beside ``target`` and check its
    size and sha256. Returns the temp path; raises ``SendRefused`` (and removes the temp)
    when the copy does not match."""
    return copy_checked(src, target, sha256, size, progress)[0]


def copy_checked(
    src: Path, target: Path, sha256: str, size: int | None = None, progress=None
) -> tuple[Path, int]:
    """``copy_verified`` that also returns the copy's size; ``size=None`` checks the
    sha256 only (a caller with no size of its own reads ``src`` once, not twice)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = note_temp(_temp_beside(target))
    try:
        if src.is_dir():
            temp.mkdir()
            for child in sorted(p for p in src.rglob("*") if p.is_file()):
                rel = child.relative_to(src)
                out = temp.joinpath(*rel.parts)
                out.parent.mkdir(parents=True, exist_ok=True)
                _copy_file(child, out, progress)
        else:
            _copy_file(src, temp, progress)
        copied_sha, copied_size = _hash(temp)
    except BaseException:
        _remove(temp)
        raise
    if copied_sha != sha256 or (size is not None and copied_size != size):
        _remove(temp)
        raise SendRefused(
            f"the copy of {src.name} at the studio does not match it (size or sha256); "
            "nothing was replaced. Try again."
        )
    return temp, copied_size


def _remove(path: Path) -> None:
    try:
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()
    except OSError:
        pass


def place_exclusive(temp: Path, target: Path) -> None:
    """Put the verified temp at ``target``, never over an existing file: a hard link
    (refuses an existing name), else a lock, an exists check and a rename. A folder is
    renamed into place (refused when the target exists). ``FileExistsError`` when the
    target appeared meanwhile."""
    from tik_manager5.store.fs import atomic
    from tik_manager5.store.fs.lock import FileLock

    if temp.is_dir():
        if target.exists():
            raise FileExistsError(str(target))
        os.rename(temp, target)
        atomic.fsync_dir(target.parent)
        return
    try:
        os.link(temp, target)
    except FileExistsError:
        raise
    except (OSError, NotImplementedError, AttributeError):
        lock = FileLock(target.parent / f".{target.name}.tiksend-lock")
        lock.acquire()
        try:
            if target.exists():
                raise FileExistsError(str(target)) from None
            os.replace(temp, target)
        finally:
            lock.release()
    else:
        _remove(temp)
    atomic.fsync_dir(target.parent)


def _authorize_send(engine: Engine, record: Record) -> None:
    owner = owner_of(record)
    if record.kind == "publish_version":
        engine.authorize("publish", record.id)
    else:
        engine.authorize("send_version", record.id)
    if owner != engine.principal.id:
        engine.authorize("configure", record.id)


def _place_over(temp: Path, target: Path) -> None:
    """Put a verified temp copy over the studio's ``target``. A placement that fails puts
    the studio's folder back where it was and removes the temp, so a failed send leaves
    neither a missing scene nor a full-size hidden copy at the studio."""
    from tik_manager5.store.fs import atomic

    try:
        if temp.is_dir():
            old = _temp_beside(target)
            os.rename(target, old)
            try:
                os.rename(temp, target)
            except OSError:
                os.rename(old, target)
                raise
            _remove(old)
        else:
            atomic.replace(temp, target)
    except (OSError, TikError):
        _remove(temp)
        raise


def send_version(engine: Engine, record_id: str, progress=None) -> SendResult:
    """Send one work version's file (a publish version's package, see
    ``tik_manager5.localization.publish``) from this machine to the studio."""
    record = engine.ctx.get(record_id)
    if record.kind == "publish_version":
        from tik_manager5.localization.publish import send_publish_version

        return send_publish_version(engine, record, progress)
    if record.kind != "work_version":
        raise ValueError(f"only work versions and publish versions are sent: {record.kind}")
    _authorize_send(engine, record)
    what = f"v{int(record.body.get('number', 0)):03d}"
    annotation = storage_annotation(engine.index, record.id)
    state = annotation.get("state") if annotation else None
    if state in ("lost", "purged"):
        raise SendRefused(f"{what} was marked {state}; it cannot be sent.")
    area = engine.local.area(record)
    rel = str(record.body.get("scene_path") or "")
    if not rel.strip():
        raise SendRefused(f"{what} has no file recorded; there is nothing to send.")
    local = area.path(rel) if area is not None else None
    if local is None or not local.exists():
        found = engine.local.locate(record.id)
        if found.at_origin:
            return SendResult(record.id, True, f"{what} is already at the studio.", "already")
        raise SendRefused(f"{what} is not on this machine: {found.reason}")
    sha, size = _hash(local)
    target = engine.ctx.abs_path(rel)
    outcome = "sent"
    if target.exists():
        origin_sha, _origin_size = _hash(target)
        if origin_sha == sha:
            outcome = "already"
        elif state == "origin" and annotation.get("sha256") == origin_sha:
            # Saved again here after the send: replace origin only while it still holds
            # exactly what this machine sent, and only while the version is not frozen.
            if engine.is_frozen(record.id):
                raise IncrementVersionRequired(
                    f"{what} is published and frozen; save a new work version to keep the "
                    "changes made on this machine"
                )
            temp = copy_verified(local, target, sha, size, progress)
            _place_over(temp, target)
            outcome = "replaced"
        else:
            raise SendRefused(
                f"the studio already has a different file for {what} at {rel}; it was not "
                "replaced. Save a new work version to keep this machine's copy."
            )
    else:
        temp = copy_verified(local, target, sha, size, progress)
        try:
            place_exclusive(temp, target)
        except FileExistsError:
            _remove(temp)
            if _hash(target)[0] != sha:
                raise SendRefused(
                    f"another file for {what} reached the studio first; it was not replaced."
                ) from None
            outcome = "already"
    written = None
    if not (state == "origin" and annotation.get("sha256") == sha):
        from tik_manager5.localization.actions import write_storage

        value = {"state": "origin", "sha256": sha, "size": size, "machine": engine.ctx.host}
        written = write_storage(engine, record.id, value, "send_version")
    try:
        engine.local.db().record_file(
            area.project_id, record.id, rel, local, sha256=sha, sent_sha256=sha, state="sent"
        )
    except Exception:  # noqa: BLE001 - the DB is a cache; the send is done
        pass
    text = {
        "sent": f"Sent {what} to the studio.",
        "already": f"{what} is at the studio.",
        "replaced": f"Sent {what} again: the studio has this machine's newer save.",
    }[outcome]
    return SendResult(
        record.id,
        True,
        text,
        outcome,
        size,
        sha,
        written.id if written is not None else None,
    )


def send_versions(engine: Engine, record_ids, progress=None) -> list[SendResult]:
    """Send several versions; one refusal never stops the others."""
    out = []
    for record_id in record_ids:
        try:
            out.append(send_version(engine, record_id, progress))
        except (TikError, ValueError, OSError) as exc:
            out.append(SendResult(record_id, False, str(exc), "refused"))
    return out


def is_local_unsent(engine: Engine, record: Record) -> bool:
    return body_storage(record) == "local" and storage_annotation(engine.index, record.id) is None
