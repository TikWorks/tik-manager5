"""Work versions: version up, plain save, open.

The save flow:

1. claim the next number in the work's stream (exclusive create, loop on collision);
2. the DCC saves the scene to the path the engine generated;
3. the version record is written, then the claim is promoted;
4. ``latest/<work_id>`` moves forward (never backward, never failing the save);
5. a ``record.created`` event is appended.

If the DCC save fails, the claim stays ``claiming`` and becomes abandoned; its
number is never reused.
"""

from __future__ import annotations

import logging
import os
import socket
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from tik.core.dcc import SceneHandler
from tik.core.errors import TikError, VersionUpRequired
from tik.core.ids import new_id
from tik.core.records import Record
from tik.engine import naming, streams
from tik.engine.auth import Principal
from tik.engine.context import EngineContext
from tik.engine.errors import DccMismatch
from tik.store.port import Claim

__all__ = [
    "SceneHandler",
    "OpenContext",
    "Versions",
    "DEFAULT_THUMBNAIL_SIZE",
    "latest_pointer",
]

LOG = logging.getLogger(__name__)

DEFAULT_THUMBNAIL_SIZE = (220, 124)


def latest_pointer(work_id: str) -> str:
    return f"latest/{work_id}"


@dataclass(frozen=True)
class OpenContext:
    """What ``open_version`` returns. Pass it as ``derived_from`` to the next version up."""

    version_id: str
    work_id: str
    number: int
    scene_path: str
    abs_path: Path


class Versions:
    def __init__(
        self, ctx: EngineContext, thumbnail_size: tuple[int, int] = DEFAULT_THUMBNAIL_SIZE
    ):
        self.ctx = ctx
        self.thumbnail_size = thumbnail_size

    def _number_of(self, record_id: str) -> int | None:
        record = self.ctx.index.find(record_id)
        if record is None:
            return None
        try:
            return int(record.body["number"])
        except (KeyError, TypeError, ValueError):
            return None

    def version_up(
        self,
        work_id: str,
        principal: Principal,
        handler: SceneHandler,
        notes: str = "",
        derived_from: str | OpenContext | None = None,
        *,
        file_format: str | None = None,
    ) -> Record:
        """Save the open scene as the next version of ``work_id`` and return its record."""
        self.ctx.authorize(principal, "version_up", work_id)
        work = self.ctx.get(work_id, "work")
        if isinstance(derived_from, OpenContext):
            derived_from = derived_from.version_id
        if derived_from is not None:
            self.ctx.get(derived_from, "version")
        work_dcc = work.body.get("dcc", "")
        if naming.collision_key(handler.name) != naming.collision_key(work_dcc):
            raise DccMismatch(f"work {work.body.get('name')!r} is {work_dcc}, not {handler.name}")
        formats = list(handler.formats)
        ext = naming.normalize_extension(file_format or (formats[0] if formats else ""))
        if formats and ext not in {naming.normalize_extension(f) for f in formats}:
            raise ValueError(f"{handler.name} cannot save {ext}; it saves {formats}")

        task = self.ctx.get(work.parent_id or "", "task")
        folders, task_name, step = self.ctx.task_path_names(task)
        work_name = work.body.get("name", "")

        # Validate names before claiming so a bad name does not burn a number.
        naming.work_file_path(folders, task_name, step, work_dcc, work_name, 1, ext)

        token = new_id()
        claim = streams.claim_next(self.ctx.store, work_id, token, principal.id, host=self.ctx.host)
        number = claim.number

        rel = naming.work_file_path(folders, task_name, step, work_dcc, work_name, number, ext)
        target = self.ctx.abs_path(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        # A failure here leaves the claim as is: it becomes abandoned, never reused.
        written = handler.save_as(str(target))
        try:
            scene_path = self.ctx.rel_path(written or target)
        except ValueError:
            raise TikError(
                f"{handler.name} wrote {written}, outside the project root "
                f"{self.ctx.project_root}; v{number:03d} is left abandoned"
            ) from None
        actual_format = Path(scene_path).suffix or ext

        thumbnail = self._thumbnail(handler, folders, task_name, step, work_dcc, work_name, number)
        inputs = list(dict.fromkeys(handler.read_input_stamps() or ()))

        body = {
            "number": number,
            "author": principal.id,
            "derived_from": derived_from,
            "scene_path": scene_path,
            "file_format": actual_format,
            "dcc_version": str(handler.version() or ""),
            "thumbnail": thumbnail,
            "notes": notes,
            "inputs": inputs,
            "workstation": socket.gethostname(),
        }
        record = self.ctx.write(Record.new("version", work_id, principal.id, body))
        self.ctx.store.promote_claim(work_id, number, token, record.id)
        streams.advance_pointer(
            self.ctx.store, latest_pointer(work_id), record.id, number, self._number_of
        )
        return record

    def _thumbnail(self, handler, folders, task_name, step, dcc, work_name, number) -> str | None:
        rel = naming.thumbnail_path(folders, task_name, step, dcc, work_name, number)
        path = self.ctx.abs_path(rel)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            ok = handler.thumbnail(str(path), *self.thumbnail_size)
        except Exception as exc:  # a thumbnail never fails a save
            LOG.warning("thumbnail capture failed: %s", exc)
            return None
        return rel if ok and path.is_file() else None

    def save(self, version_id: str, principal: Principal, handler: SceneHandler) -> Record:
        """Overwrite the scene of an existing version. Never creates a version.

        Allowed only for the version's author and only while no publish
        references it. Otherwise raises ``VersionUpRequired``.
        """
        self.ctx.authorize(principal, "save", version_id)
        version = self.ctx.get(version_id, "version")
        self.ctx.index.refresh()  # another machine may have published it meanwhile
        number = int(version.body.get("number", 0))
        author = version.body.get("author")
        if author != principal.id:
            raise VersionUpRequired(
                f"v{number:03d} was saved by {author}; version up to keep your changes"
            )
        publishes = self.ctx.index.publishes_of_version(version_id)
        if publishes:
            raise VersionUpRequired(
                f"v{number:03d} is published ({len(publishes)} publish(es) reference it) "
                "and is frozen; version up to keep your changes"
            )
        handler.save(str(self.ctx.abs_path(version.body["scene_path"])))
        return version

    def is_frozen(self, version_id: str, principal: Principal | None = None) -> bool:
        """True once any publish (deleted ones too) was made from the version."""
        if principal is not None:
            self.ctx.authorize(principal, "read", version_id)
        return bool(self.ctx.index.publishes_of_version(version_id))

    def open_version(self, version_id: str, principal: Principal) -> OpenContext:
        """Where the scene is. Claims nothing; the DCC opens the file itself."""
        self.ctx.authorize(principal, "open_version", version_id)
        return self.open_context(self.ctx.get(version_id, "version"))

    def open_context(self, version: Record) -> OpenContext:
        scene_path = version.body["scene_path"]
        return OpenContext(
            version_id=version.id,
            work_id=version.parent_id or "",
            number=int(version.body.get("number", 0)),
            scene_path=scene_path,
            abs_path=self.ctx.abs_path(scene_path),
        )

    def context_for_path(
        self, abs_path: str | os.PathLike[str], principal: Principal
    ) -> OpenContext | None:
        """The version whose scene is ``abs_path``, or None (outside the project, unknown,
        or deleted). An indexed lookup; the index catches up once on a miss."""
        try:
            rel = self.ctx.rel_path(abs_path)
        except ValueError:
            return None
        version = self.ctx.index.version_by_scene_path(rel)
        if version is None:
            self.ctx.index.refresh()  # another machine may have just saved it
            version = self.ctx.index.version_by_scene_path(rel)
        if version is None:
            return None
        self.ctx.authorize(principal, "read", version.id)
        return self.open_context(version)

    def latest(self, work_id: str, principal: Principal) -> Record | None:
        """The latest version: the pointer if it is sound, otherwise recomputed from records."""
        self.ctx.authorize(principal, "read", work_id)
        self.ctx.index.refresh()
        from_records = self.ctx.index.latest_version(work_id)
        pointer = self.ctx.store.read_pointer(latest_pointer(work_id))
        if pointer is not None:
            record = self.ctx.index.find(pointer.value)
            if (
                record is not None
                and record.kind == "version"
                and record.parent_id == work_id
                and not self.ctx.index.is_deleted(record.id)
                and (from_records is None or record.body["number"] >= from_records.body["number"])
            ):
                return record
        return from_records

    def abandoned_claims(
        self,
        principal: Principal,
        work_id: str | None = None,
        *,
        stale_after: timedelta = timedelta(hours=1),
    ) -> list[Claim]:
        """Claims that never became versions, for the hub. All works when ``work_id`` is None."""
        self.ctx.authorize(principal, "read", work_id)
        self.ctx.index.refresh()
        works = [work_id] if work_id else [w.id for w in self.ctx.index.records("work")]
        out: list[Claim] = []
        for wid in works:
            recorded = {
                int(v.body.get("number", 0))
                for v in self.ctx.index.versions(wid, include_deleted=True)
            }
            out.extend(
                streams.abandoned_claims(self.ctx.store, wid, recorded, stale_after=stale_after)
            )
        return out
