"""Work versions: new work version (TM4's Increment Version), plain save, open.

The save flow:

1. claim the next number in the work's stream (exclusive create, loop on collision);
2. the DCC saves the scene to the path the engine generated;
3. the work version record is written, then the claim is promoted;
4. ``latest/<work_id>`` moves forward (never backward, never failing the save);
5. a ``record.created`` event is appended.

If the DCC save fails, the claim stays ``claiming`` and becomes abandoned; its
number is never reused.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from tik_manager5.core.dcc import SceneHandler
from tik_manager5.core.errors import IncrementVersionRequired, TikError
from tik_manager5.core.ids import new_id
from tik_manager5.core.machine import host_name
from tik_manager5.core.paths import RootMap
from tik_manager5.core.records import Record
from tik_manager5.engine import naming, streams
from tik_manager5.engine.auth import Principal
from tik_manager5.engine.context import EngineContext
from tik_manager5.engine.errors import DccMismatch
from tik_manager5.engine.index import find_known
from tik_manager5.engine.ingests import INPUT_KINDS, save_inputs
from tik_manager5.engine.publishing import (
    current_scene_sha256,
    hash_file,
    hash_tree,
    inputs_from_paths,
)
from tik_manager5.engine.required_notes import check_notes
from tik_manager5.store.port import Claim

__all__ = [
    "SceneHandler",
    "OpenContext",
    "WorkVersions",
    "DEFAULT_THUMBNAIL_SIZE",
    "latest_pointer",
]

LOG = logging.getLogger(__name__)

DEFAULT_THUMBNAIL_SIZE = (960, 540)


def holds_scene(published: Record) -> bool:
    """Whether a publish version holds its own copy of the scene it was made from: a
    ``source`` element, a snapshot (the work version's file as it was), or an element that
    is that file byte for byte. Saving over the work version then loses nothing that was
    published (decision 0018)."""
    body = published.body
    if body.get("snapshot"):
        return True
    sha = body.get("work_version_sha256")
    return any(
        element.get("role") == "source" or (sha and element.get("sha256") == sha)
        for element in body.get("elements") or ()
    )


def latest_pointer(work_id: str) -> str:
    return f"latest/{work_id}"


@dataclass(frozen=True)
class OpenContext:
    """What ``open_work_version`` returns. Pass it as ``derived_from`` to the next one."""

    work_version_id: str
    work_id: str
    number: int
    scene_path: str
    abs_path: Path


class WorkVersions:
    def __init__(self, ctx: EngineContext, thumbnail_size: tuple[int, int] | None = None):
        self.ctx = ctx
        #: Fixed by the caller, else the project's (or studio's) preview settings decide.
        self.thumbnail_size = thumbnail_size
        #: Local work (``tik_manager5.localization.Localizer``), set by the engine; None:
        #: every file goes to the project folder.
        self.local = None

    def thumbnail_resolution(self) -> tuple[int, int]:
        """The size thumbnails are saved at: ``preview.thumbnail_resolution`` (TM4's
        ``ThumbnailResolution``) unless the engine was given one."""
        if self.thumbnail_size is not None:
            return tuple(self.thumbnail_size)  # type: ignore[return-value]
        value = self.ctx.shared_setting("preview", "thumbnail_resolution")
        try:
            width, height = (int(v) for v in value)
        except (TypeError, ValueError):
            return DEFAULT_THUMBNAIL_SIZE
        return (width, height) if width > 0 and height > 0 else DEFAULT_THUMBNAIL_SIZE

    def _number_of(self, record_id: str) -> int | None:
        # SchemaTooNew (a newer TM5's version) propagates: advance_pointer then leaves
        # the pointer alone instead of reading "number unknown" and moving it back.
        record = find_known(self.ctx.index, record_id)
        if record is None:
            return None
        try:
            return int(record.body["number"])
        except (KeyError, TypeError, ValueError):
            return None

    def new_work_version(
        self,
        work_id: str,
        principal: Principal,
        handler: SceneHandler,
        notes: str = "",
        derived_from: str | OpenContext | None = None,
        *,
        file_format: str | None = None,
        from_publish_version: str | None = None,
        delivery: Mapping[str, Any] | None = None,
        selection: bool = False,
        ingested_from: Mapping[str, Any] | None = None,
        ingested: Iterable[str] = (),
    ) -> Record:
        """Save the open scene as the next work version of ``work_id`` and return its record.

        A handler with ``folder = True`` saves a folder (a folder work, TM5-107): the work
        version is ``<work>_v<NNN>/`` and records each file's sha256 and size. ``delivery``
        (``{source_path, vendor, received}``) records where a copied-in file came from.

        ``from_publish_version`` (work from publish, TM5-115): the open scene is that
        publish version's source. The record says so, lists it among its inputs, and
        derives from the work version it was published from unless ``derived_from`` says
        otherwise.

        ``selection`` (Export Selection as Work, TM5-150): the handler saves only what is
        selected (``handler.save_selection``) and the open scene keeps its own name. The
        record says ``scope: selection``, and ``derived_from`` is the scene it came from.

        ``ingested_from`` (Ingest Version, TM5-155): ``{path, sha256, host}`` of the scene
        that was open, kept on the record as write-once provenance.

        ``inputs`` combine what ``derived_from`` stands for, the ingests recorded on it,
        ``ingested`` (what a session brought into a scene that was not a work version
        yet), the handler's stamps and the publish versions its file paths are
        (``tik_manager5.engine.ingests``, TM5-175); ``input_sources`` says which named each."""
        self.ctx.authorize(principal, "new_work_version", work_id)
        work = self.ctx.get(work_id, "work")
        if isinstance(derived_from, OpenContext):
            derived_from = derived_from.work_version_id
        source = None
        if from_publish_version is not None:
            self.ctx.authorize(principal, "read", from_publish_version)
            source = self.ctx.get(from_publish_version, "publish_version")
            if derived_from is None:
                origin = source.body.get("work_version_id")
                derived_from = origin if origin and self.ctx.index.find(origin) else None
        if derived_from is not None:
            self.ctx.get(derived_from, "work_version")
        work_dcc = work.body.get("dcc", "")
        if naming.collision_key(handler.name) != naming.collision_key(work_dcc):
            raise DccMismatch(f"work {work.body.get('name')!r} is {work_dcc}, not {handler.name}")
        folder = bool(getattr(handler, "folder", False))
        save = handler.save_as
        if selection:
            save = _selection_saver(handler)
        formats = list(handler.formats)
        ext: str | None = None
        if not folder:
            ext = naming.normalize_extension(file_format or (formats[0] if formats else ""))
            if formats and ext not in {naming.normalize_extension(f) for f in formats}:
                raise ValueError(f"{handler.name} cannot save {ext}; it saves {formats}")

        subprojects, task_name, category_name, dcc, work_name = self.ctx.work_path_names(work)
        names = (subprojects, task_name, category_name, dcc, work_name)

        check_notes(self.ctx, notes, "work_version")  # TM5-158, before a number is claimed
        # Validate names before claiming so a bad name does not burn a number.
        naming.work_file_path(*names, 1, ext)
        # Local work (decision 0014): with Cache Work Files in effect the scene goes into
        # this machine's area; a folder that cannot take it refuses before the claim. The
        # number is still claimed centrally and the record still goes to the studio.
        area = self.local.save_area(work) if self.local is not None else None

        token = new_id()
        claim = self.ctx.claim_next(work_id, token, principal.id)
        number = claim.number

        rel = naming.work_file_path(*names, number, ext)
        target = area.path(rel) if area is not None else self.ctx.abs_path(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        # A failure here leaves the claim as is: it becomes abandoned, never reused.
        written = save(str(target))
        try:
            if area is not None:
                scene_path = area.rel_path(written or target)
            else:
                scene_path = self.ctx.rel_path(written or target)
        except ValueError:
            where = area.root if area is not None else self.ctx.project_root
            raise TikError(
                f"{handler.name} wrote {written}, outside the project root "
                f"{where}; v{number:03d} is left abandoned"
            ) from None
        actual_format = "" if folder else (Path(scene_path).suffix or ext)
        scene_file = area.path(scene_path) if area is not None else self.ctx.abs_path(scene_path)
        scene_sha, scene_files = _scene_hashes(scene_file, handler)

        thumbnail = self._thumbnail(handler, names, number)
        try:
            stamps = list(handler.read_input_stamps() or ())
        except Exception as exc:  # inputs are provenance; they never block a save
            LOG.warning("could not read the scene's input stamps: %s", exc)
            stamps = []
        # Files the scene reads with no stamp (referenced by hand) still count, found by
        # their path among the publish versions' elements.
        read_paths = getattr(handler, "read_input_paths", None)
        found: list[str] = []
        if read_paths is not None:
            try:
                found = inputs_from_paths(self.ctx, read_paths() or ())
            except Exception as exc:  # inputs are provenance; they never block a save
                LOG.warning("could not read the scene's input files: %s", exc)
        # What the scene stands for (TM5-175): carried from the work version it derives
        # from, plus ingests recorded through Tik Manager, with stamps and paths as more
        # evidence. Nothing carried is dropped because a stamp went missing.
        carried_from = self.ctx.index.find(derived_from) if derived_from else None
        known = [self.ctx.index.find(i) for i in ingested if isinstance(i, str)]
        ingested = [r.id for r in known if r is not None and r.kind in INPUT_KINDS]
        sources = save_inputs(
            self.ctx.index,
            carried_from=carried_from,
            source=source,
            ingested=ingested,
            stamps=stamps,
            paths=found,
        )
        inputs = list(sources)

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
            "workstation": host_name(),
        }
        if inputs:
            body["input_sources"] = sources
        if getattr(handler, "stamps_inputs", False):
            body["stamps"] = True  # the DCC stamps what it brings in: unstamped is "not found"
        if scene_sha:
            body["scene_sha256"] = scene_sha  # what this work version is (TM5-106)
        if folder:
            body["folder"] = True
            body["scene_files"] = scene_files or {}  # {relative path: [sha256, size]}
        if delivery:
            body["delivery"] = dict(delivery)
        if source is not None:
            body["from_publish_version"] = source.id
        if selection:
            body["scope"] = "selection"
        if ingested_from:
            body["ingested_from"] = {
                k: ingested_from[k] for k in ("path", "sha256", "host") if ingested_from.get(k)
            }
        if area is not None:
            body["storage"] = "local"  # write-once: where the file was saved
        record = self.ctx.write(Record.new("work_version", work_id, principal.id, body))
        if area is not None:
            self.local.remember(record, scene_file)
        self.ctx.store.promote_claim(work_id, number, token, record.id)
        streams.advance_pointer(
            self.ctx.store, latest_pointer(work_id), record.id, number, self._number_of
        )
        return record

    def _thumbnail(self, handler, names, number) -> str | None:
        rel = naming.thumbnail_path(*names, number)
        path = self.ctx.abs_path(rel)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            ok = handler.thumbnail(str(path), *self.thumbnail_resolution())
        except Exception as exc:  # a thumbnail never fails a save
            LOG.warning("thumbnail capture failed: %s", exc)
            return None
        return rel if ok and path.is_file() else None

    def save(self, work_version_id: str, principal: Principal, handler: SceneHandler) -> Record:
        """Overwrite the scene of an existing work version. Never creates one.

        Allowed only for the work version's author, and only while no publish version
        depends on its file (:meth:`is_frozen`, decision 0018). Otherwise raises
        ``IncrementVersionRequired``.
        """
        work_version, path = self._save_target(work_version_id, principal)
        handler.save(str(path))
        return work_version

    def increment_reason(self, work_version_id: str, principal: Principal) -> str:
        """Why :meth:`save` would refuse to save over the work version (someone else's, its
        file is all that holds a publish, it is on another machine); empty when it would."""
        try:
            self._save_target(work_version_id, principal)
        except IncrementVersionRequired as exc:
            return str(exc)
        return ""

    def _save_target(self, work_version_id: str, principal: Principal) -> tuple[Record, Path]:
        """The work version and the file :meth:`save` writes; raises when it may not."""
        self.ctx.authorize(principal, "save", work_version_id)
        work_version = self.ctx.get(work_version_id, "work_version")
        self.ctx.index.refresh()  # another machine may have published it meanwhile
        number = int(work_version.body.get("number", 0))
        author = work_version.body.get("author")
        if not principal.is_me(author):
            raise IncrementVersionRequired(
                f"v{number:03d} was saved by {author}; increment the version to keep your changes"
            )
        if self._depending_publishes(work_version_id):
            raise IncrementVersionRequired(
                f"v{number:03d} is published without a copy of its scene (no Source), so its "
                "file is the only record of what was published; increment the version to "
                "keep your changes"
            )
        if work_version.body.get("storage") == "local":
            path = self.ctx.file_path(work_version)
        else:
            # Saved at the studio: a save goes there, never into a copy made available on
            # this machine (that copy is then stale and is no longer read).
            path = self.ctx.abs_path(work_version.body["scene_path"])
        if work_version.body.get("storage") == "local" and not path.exists():
            # Its file is on another machine, or gone: saving here would write a stray file
            # at the studio (decision 0014).
            raise IncrementVersionRequired(
                f"v{number:03d} is not on this machine ({work_version.host} has it); "
                "increment the version to keep your changes"
            )
        return work_version, path

    def scene_changed(self, work_version_id: str, principal: Principal) -> bool:
        """True when the work version's scene file is not what was last saved through Tik
        Manager (the DCC saved over it on its own, or someone replaced it). A publish from
        it is refused until a new work version is saved. False when no hash was recorded."""
        from tik_manager5.engine.publishing import recorded_scene_sha256

        self.ctx.authorize(principal, "read", work_version_id)
        work_version = self.ctx.get(work_version_id, "work_version")
        recorded = recorded_scene_sha256(self.ctx, work_version)
        return bool(recorded) and current_scene_sha256(self.ctx, work_version) != recorded

    def is_frozen(self, work_version_id: str, principal: Principal | None = None) -> bool:
        """True once a publish version (deleted ones too) depends on the work version's
        file: it was made from it and holds no copy of the scene (decision 0018). Such a
        work version never changes; any other one is saved over."""
        if principal is not None:
            self.ctx.authorize(principal, "read", work_version_id)
        return bool(self._depending_publishes(work_version_id))

    def is_published(self, work_version_id: str, principal: Principal | None = None) -> bool:
        """True when the work version as it was last saved is published: False again once
        it was saved over with changes."""
        return bool(self.publishes_as_saved(work_version_id, principal))

    def publishes_as_saved(
        self, work_version_id: str, principal: Principal | None = None
    ) -> list[Record]:
        """The publish versions made from the work version as it was last saved."""
        from tik_manager5.engine.publishing import recorded_scene_sha256

        if principal is not None:
            self.ctx.authorize(principal, "read", work_version_id)
        recorded = recorded_scene_sha256(self.ctx, self.ctx.get(work_version_id, "work_version"))
        return [
            published
            for published in self.ctx.index.publish_versions_of_work_version(work_version_id)
            if not recorded or published.body.get("work_version_sha256") in (None, "", recorded)
        ]

    def _depending_publishes(self, work_version_id: str) -> list[Record]:
        return [
            published
            for published in self.ctx.index.publish_versions_of_work_version(work_version_id)
            if not holds_scene(published)
        ]

    def open_work_version(self, work_version_id: str, principal: Principal) -> OpenContext:
        """Where the scene is. Claims nothing; the DCC opens the file itself."""
        self.ctx.authorize(principal, "open_work_version", work_version_id)
        return self.open_context(self.ctx.get(work_version_id, "work_version"))

    def open_context(self, work_version: Record) -> OpenContext:
        scene_path = work_version.body["scene_path"]
        return OpenContext(
            work_version_id=work_version.id,
            work_id=work_version.parent_id or "",
            number=int(work_version.body.get("number", 0)),
            scene_path=scene_path,
            abs_path=self.ctx.file_path(work_version, scene_path),
        )

    def context_for_path(
        self,
        abs_path: str | os.PathLike[str],
        principal: Principal,
        root_map: RootMap | None = None,
        *,
        refresh: bool = True,
    ) -> OpenContext | None:
        """The work version whose scene is ``abs_path``, or None (outside the project,
        unknown, or deleted). An indexed lookup; the index catches up once on a miss
        (``refresh=False``: never, for a caller that just caught it up).

        With ``root_map`` the path is found under the project root wherever either is
        mounted (links resolved, aliases matched) instead of only as given."""
        rel = self.rel_for_path(abs_path, root_map)
        if rel is None:
            return None
        return self.context_for_rel(rel, principal, refresh=refresh)

    def rel_for_path(
        self, abs_path: str | os.PathLike[str], root_map: RootMap | None = None
    ) -> str | None:
        """``abs_path`` relative to the project root (or to this project's area of a Local
        Cache Folder), or None when outside; with ``root_map`` as ``context_for_path``."""
        if root_map is not None:
            return root_map.relative(abs_path, self.ctx.project_root)
        try:
            return self.ctx.rel_path(abs_path)
        except ValueError:
            return _area_rel_path(self.ctx, abs_path)

    def context_for_rel(
        self, rel: str, principal: Principal, *, refresh: bool = True
    ) -> OpenContext | None:
        """``context_for_path`` for a project-relative scene path."""
        work_version = self.ctx.index.work_version_by_scene_path(rel)
        if work_version is None and refresh:
            self.ctx.index.refresh()  # another machine may have just saved it
            work_version = self.ctx.index.work_version_by_scene_path(rel)
        if work_version is None:
            return None
        self.ctx.authorize(principal, "read", work_version.id)
        return self.open_context(work_version)

    def latest(self, work_id: str, principal: Principal) -> Record | None:
        """The latest work version: the pointer if it is sound, otherwise recomputed."""
        self.ctx.authorize(principal, "read", work_id)
        self.ctx.index.refresh()
        from_records = self.ctx.index.latest_work_version(work_id)
        pointer = self.ctx.store.read_pointer(latest_pointer(work_id))
        if pointer is not None:
            record = self.ctx.index.find(pointer.value)
            if (
                record is not None
                and record.kind == "work_version"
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
        """Claims that never became work versions, for the hub. All works when ``work_id``
        is None."""
        self.ctx.authorize(principal, "read", work_id)
        self.ctx.index.refresh()
        works = [work_id] if work_id else [w.id for w in self.ctx.index.records("work")]
        out: list[Claim] = []
        for wid in works:
            recorded = {
                int(v.body.get("number", 0))
                for v in self.ctx.index.work_versions(wid, include_deleted=True)
            }
            out.extend(
                streams.abandoned_claims(self.ctx.store, wid, recorded, stale_after=stale_after)
            )
        return out


def _area_rel_path(ctx: EngineContext, abs_path: str | os.PathLike[str]) -> str | None:
    """The project-relative path of a file in this project's area of a Local Cache Folder
    (decision 0014): its ``.tik-local.json`` marker names the project. None otherwise."""
    from tik_manager5.localization.area import find_area_root

    found = find_area_root(abs_path)
    if found is None or found[1].get("project_id") != ctx.project_id():
        return None
    root = Path(os.path.abspath(found[0]))
    try:
        return Path(os.path.abspath(abs_path)).relative_to(root).as_posix()
    except ValueError:
        return None


def _scene_hashes(path: Path, handler: Any) -> tuple[str | None, dict[str, list] | None]:
    """``(sha256, per-file hashes of a folder)`` of the saved scene. A handler that
    verified its copy (``copied_sha256``) saves reading the files again. A hash never
    fails a save: unreadable is ``(None, None)``."""
    known = getattr(handler, "copied_sha256", None)
    if known:
        return str(known), getattr(handler, "copied_files", None)
    try:
        if path.is_dir():
            sha, _size, files = hash_tree(path)
            return sha, files
        return (hash_file(path)[0], None) if path.is_file() else (None, None)
    except OSError as exc:
        LOG.warning("could not hash %s: %s", path, exc)
        return None, None


def _selection_saver(handler):
    """``handler.save_selection``, checked before a number is claimed: a DCC that cannot
    export its selection, or has nothing selected, burns no number."""
    save = getattr(handler, "save_selection", None)
    if save is None or not getattr(handler, "can_save_selection", True):
        raise ValueError(f"{handler.name} cannot export the selection as a work")
    if getattr(handler, "folder", False):
        raise ValueError(f"{handler.name} saves folders; it cannot export the selection")
    count = getattr(handler, "selection_count", None)
    if count is not None and count() == 0:
        raise ValueError("Nothing is selected. Select what to export first.")
    return save
