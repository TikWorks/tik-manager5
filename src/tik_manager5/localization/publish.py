"""Publishes from local work (decision 0014, item 6).

TM4's localized publishes synced one element at a time after an existence pre-check, so a
failure left some elements at origin while the ``.tpub`` still said localized. Two modes
here, both keeping element paths project-relative:

- **Staged** (``publish_staging: local_then_send``, the default while localization is on):
  the package is extracted into ``<area>/.staging/<publish id>/v<NNN>/``, hashed there, copied
  beside its place at the studio as a hidden ``.v<NNN>.<token>.tiksend/`` folder, every
  element checked against its sha256, and renamed into place in one step. Only then are the
  manifest and the publish version record written, the claim promoted and ``live`` moved.
  Nobody ever sees a half-copied publish; a sender killed midway leaves an abandoned
  number and no record.
- **Cached** (TM4's Cache Publish Files, when the policy allows it and the artist turns it
  on): the record is written at once with ``storage: local`` and the package stays in
  ``<area>/<package folder>``. ``live`` does not advance, Set Live and Promote refuse it,
  other machines' ``resolve`` skips it and tracker posts wait. Sending it later moves the
  whole package the same verified way, then ``live`` advances (only forward) and the held
  hooks run.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tik_manager5.localization.send import (
    SendRefused,
    SendResult,
    _authorize_send,
    _remove,
    _temp_beside,
    note_temp,
)
from tik_manager5.localization.storage import storage_annotation

if TYPE_CHECKING:
    from tik_manager5.core.records import Record
    from tik_manager5.engine import Engine

_log = logging.getLogger(__name__)

__all__ = [
    "PUBLISH_MODES",
    "deliver_package",
    "send_publish_version",
]

#: How a publish is made: ``direct`` into the project folder, ``staged`` (extracted here,
#: recorded once at the studio) or ``cached`` (recorded now, sent later).
PUBLISH_MODES = ("direct", "staged", "cached")


def _copy_tree(src: Path, dst: Path, progress=None) -> None:
    from tik_manager5.localization.send import _copy_file

    dst.mkdir(parents=True)
    for child in sorted(p for p in src.rglob("*") if p.is_file()):
        out = dst.joinpath(*child.relative_to(src).parts)
        out.parent.mkdir(parents=True, exist_ok=True)
        _copy_file(child, out, progress)


def _inside(rel_dir: str, path: str) -> str:
    """An element's path inside its package folder (``""``: the folder itself)."""
    prefix = rel_dir.rstrip("/") + "/"
    return path[len(prefix) :] if path.startswith(prefix) else ""


def _in_folder(folder: Path, inside: str) -> Path:
    return folder.joinpath(*inside.split("/")) if inside else folder


def _with_local_hashes(
    source: Path, rel_dir: str, elements: Iterable[Mapping[str, Any]]
) -> list[Mapping[str, Any]]:
    """The elements, each one inside the package without a recorded hash (a TM4 element
    that was not on disk at import) given the ``sha256`` and ``size`` of its copy in
    ``source``, so the copy that reaches the studio is checked against this machine's
    package. The record is never changed."""
    from tik_manager5.engine.publishing import hash_file

    out: list[Mapping[str, Any]] = []
    for element in elements:
        inside = _inside(rel_dir, str(element.get("path") or ""))
        if inside and element.get("sha256") is None and element.get("size") is None:
            local = _in_folder(source, inside)
            if local.exists():
                sha, size = hash_file(local)
                element = {**element, "sha256": sha, "size": size}
        out.append(element)
    return out


def _check_elements(folder: Path, rel_dir: str, elements: Iterable[Mapping[str, Any]]) -> list[str]:
    """Problems with a package copy at ``folder`` against the elements' hashes."""
    from tik_manager5.engine.publishing import hash_file

    problems = []
    for element in elements:
        path = str(element.get("path") or "")
        inside = _inside(rel_dir, path)
        target = _in_folder(folder, inside)
        if not target.exists():
            problems.append(f"{element.get('role')}: {inside or path} did not arrive")
            continue
        expected_sha, expected_size = element.get("sha256"), element.get("size")
        if expected_sha is None and expected_size is None:
            continue  # a TM4 element that was not on disk at import: nothing to check
        sha, size = hash_file(target)
        if (expected_sha is not None and sha != expected_sha) or (
            expected_size is not None and size != expected_size
        ):
            problems.append(f"{element.get('role')}: {inside or path} does not match its hash")
    return problems


def deliver_package(
    engine: Engine,
    source: Path,
    rel_dir: str,
    elements: Iterable[Mapping[str, Any]],
    *,
    progress=None,
    presence_on: str | None = None,
    label: str = "",
) -> Path:
    """Copy a whole package folder to its place at the studio, verified, in one rename.
    Raises ``SendRefused`` (nothing at the studio changes) when it cannot. While it copies,
    a presence note on ``presence_on`` (the publish id) says so, so a long upload is not
    shown as an abandoned claim."""
    target = engine.ctx.abs_path(rel_dir)
    elements = list(elements)
    if target.exists():
        if not _check_elements(target, rel_dir, elements):
            return target  # already there, intact: a resumed send
        raise SendRefused(
            f"the studio already has a different {target.name} for this publish; it was "
            "not replaced."
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = note_temp(_temp_beside(target))
    total = sum(int(e.get("size") or 0) for e in elements) or 1
    done = [0]

    def step(count: int) -> None:
        done[0] += count
        if progress is not None:
            progress(count)

    if presence_on is not None:
        _presence(engine, presence_on, label, 0)
    try:
        _copy_tree(source, temp, step)
        problems = _check_elements(temp, rel_dir, elements)
        if problems:
            raise SendRefused(
                "the package did not arrive intact at the studio; nothing was recorded: "
                + "; ".join(problems)
            )
        if presence_on is not None:
            _presence(engine, presence_on, label, int(100 * done[0] / total))
        try:
            os.rename(temp, target)
        except OSError as exc:
            if target.exists():
                raise SendRefused(
                    f"another {target.name} reached the studio first; it was not replaced."
                ) from None
            raise SendRefused(f"could not put {target.name} in place: {exc}") from None
    except BaseException:
        _remove(temp)
        raise
    finally:
        if presence_on is not None:
            try:
                engine.store.clear_presence(presence_on)
            except Exception:  # noqa: BLE001 - presence is advisory
                pass
    from tik_manager5.store.fs import atomic

    atomic.fsync_dir(target.parent)
    return target


def _presence(engine: Engine, publish_id: str, label: str, percent: int) -> None:
    try:
        engine.store.write_presence(
            publish_id,
            {
                "user": engine.principal.id,
                "name": engine.principal.display_name,
                "host": engine.ctx.host,
                "pid": os.getpid(),
                "interval": engine.heartbeat_interval,
                "sending": label,
                "percent": percent,
            },
        )
    except Exception:  # noqa: BLE001 - presence is advisory
        pass


def send_publish_version(engine: Engine, record: Record, progress=None) -> SendResult:
    """Send a cached publish version's whole package to the studio, then move ``live``
    forward (never back) and run the publish hooks that waited for it."""
    from tik_manager5.engine import naming, streams
    from tik_manager5.engine.protect import protect_tree
    from tik_manager5.engine.publishing import live_pointer
    from tik_manager5.localization.actions import write_storage

    _authorize_send(engine, record)
    number = int(record.body.get("number", 0))
    what = f"publish v{number:03d}"
    annotation = storage_annotation(engine.index, record.id)
    state = annotation.get("state") if annotation else None
    if state in ("lost", "purged"):
        raise SendRefused(f"{what} was marked {state}; it cannot be sent.")
    if state == "origin":
        return SendResult(record.id, True, f"{what} is at the studio.", "already")
    publish = engine.ctx.get(record.parent_id or "", "publish")
    work = engine.ctx.get(publish.parent_id or "", "work")
    rel_dir = naming.publish_version_dir(*engine.ctx.work_path_names(work), number)
    area = engine.local.area(record)
    local = area.path(rel_dir) if area is not None else None
    elements = [e for e in record.body.get("elements") or () if isinstance(e, Mapping)]
    if local is None or not local.is_dir():
        found = engine.local.locate(record.id)
        if not found.at_origin:
            raise SendRefused(f"{what} is not on this machine: {found.reason}")
    else:
        # Unhashed elements are checked against this machine's copy, and recorded with it.
        elements = _with_local_hashes(local, rel_dir, elements)
        deliver_package(
            engine,
            local,
            rel_dir,
            elements,
            progress=progress,
            presence_on=publish.id,
            label=f"sending {what}",
        )
    if engine.publishing._write_protect():
        # As commit_publish: the studio's package is read-only (publish.write_protect).
        try:
            for problem in protect_tree(engine.ctx.abs_path(rel_dir)):
                _log.warning("could not make a published file read-only: %s", problem)
        except OSError as exc:  # a share gone away must not fail a send that arrived
            _log.warning("could not make %s read-only: %s", rel_dir, exc)
    hashes = _studio_hashes(engine, elements)
    size = sum(element_size for _sha, element_size in hashes.values())
    value: dict[str, Any] = {"state": "origin", "size": size, "machine": engine.ctx.host}
    shas = {role: sha for role, (sha, _size) in hashes.items() if sha}
    if shas:
        value["elements"] = shas
    written = write_storage(engine, record.id, value, "send_version")
    streams.advance_pointer(
        engine.store,
        live_pointer(publish.id),
        record.id,
        number,
        engine.publishing._number_of,
    )
    engine.publishing.refresh_stable_paths(publish.id)
    engine._after_publish(record)  # the tracker post and other hooks that waited
    return SendResult(record.id, True, f"Sent {what} to the studio.", "sent", size, "", written.id)


def _studio_hashes(
    engine: Engine, elements: Iterable[Mapping[str, Any]]
) -> dict[str, tuple[str | None, int]]:
    """Each element's ``(sha256, size)``: as recorded, else (a TM4 element that was not on
    disk at import) hashed from its copy now at the studio; ``None`` when even that is
    missing. The record is never changed: these go in the storage annotation only."""
    from tik_manager5.engine.publishing import hash_file

    out: dict[str, tuple[str | None, int]] = {}
    for element in elements:
        role = str(element.get("role"))
        sha, size = element.get("sha256"), element.get("size")
        if not sha:
            path = str(element.get("path") or "")
            target = engine.ctx.abs_path(path) if path.strip() else None
            sha, size = hash_file(target) if target is not None and target.exists() else (None, 0)
        out[role] = (str(sha) if sha else None, int(size or 0))
    return out
