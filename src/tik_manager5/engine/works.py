"""New Work from File (TM4's ``create_work_from_path``): a file or a folder on disk becomes
a work's next work version; Publish Snapshot and Direct Publish (TM5-107) publish it as is.

The hub has no DCC, so the scene is not saved by one: the chosen file is copied, as is,
to the path the engine generates in TM4's layout
(``<subprojects>/<task>/<category>/<dcc>/<work>/<work>_v<NNN>.<ext>``). The DCC comes from
the file's extension unless the person picks one; a file no DCC opens makes a
``standalone`` work. The copy goes through the normal save flow (claim, write, record,
``latest`` pointer, event), so everything that reads work versions sees it.

Better than TM4 (TM5-107): a folder becomes a real folder work version, not a zero-byte
placeholder; every copy is verified against its source by sha256 and the work version
records each file's hash and size, so ``tik verify`` can check it; where the file came
from (path, vendor, when it was received) is recorded as write-once delivery provenance;
an image is its own thumbnail. A snapshot publish is a normal publish (gates, inputs,
thumbnail, hooks) whose element is the work version's file or folder, hashed again and
compared with the work version before it is committed.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tik_manager5.core import dccs
from tik_manager5.core.records import Record
from tik_manager5.engine import naming
from tik_manager5.engine.auth import Principal
from tik_manager5.engine.context import EngineContext
from tik_manager5.engine.errors import (
    NameCollision,
    ParentDeleted,
    PublishError,
    SceneChanged,
    SourceFileError,
)
from tik_manager5.engine.publishing import (
    copy_and_hash_file,
    copy_and_hash_tree,
    current_scene_sha256,
    hash_file,
    hash_tree,
    inputs_from_paths,
    recorded_scene_sha256,
)
from tik_manager5.engine.required_notes import check_notes

__all__ = [
    "DCC_EXTENSIONS",
    "STANDALONE",
    "FileCopy",
    "FolderCopy",
    "SNAPSHOT_ROLE",
    "Works",
    "dcc_for_file",
]

#: The scene extensions each DCC opens (``tik_manager5.core.dccs``, the one table).
#: Anything else is a standalone file.
DCC_EXTENSIONS: dict[str, tuple[str, ...]] = dccs.extensions()

#: TM4's DCC name for a work that is just files (an image, a PDF, a reference video).
STANDALONE = "standalone"
#: The element a snapshot publish makes (TM4's standalone ``snapshot`` extract).
SNAPSHOT_ROLE = "snapshot"
#: Files that are their own thumbnail.
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")


def dcc_for_file(path: str | os.PathLike[str]) -> str:
    """The DCC that opens ``path``, from its extension; ``standalone`` when none does."""
    ext = Path(path).suffix.lower()
    for dcc, extensions in DCC_EXTENSIONS.items():
        if ext in extensions:
            return dcc
    return STANDALONE


class FileCopy:
    """A ``SceneHandler`` whose "scene" is a file already on disk: ``save_as`` copies it
    and checks the copy against the source by sha256 (``copied_sha256``)."""

    folder = False

    def __init__(self, source: Path, dcc: str):
        self.source = source
        self.name = dcc
        self.formats = [source.suffix]
        self.copied_sha256: str | None = None
        self.copied_files: dict[str, list] | None = None

    def version(self) -> str:
        return ""

    def save_as(self, path: str | os.PathLike[str]) -> str:
        expected = copy_and_hash_file(self.source, path)[0]  # the source is read once
        copied = hash_file(path)[0]
        if copied != expected:
            raise SourceFileError(
                f"the copy of {self.source.name} does not match it (sha256); "
                "the storage may be failing"
            )
        self.copied_sha256 = copied
        return str(path)

    def save(self, path: str | os.PathLike[str] | None = None) -> None:
        raise NotImplementedError("a copied file is never saved over")

    def thumbnail(self, path: str | os.PathLike[str], width: int, height: int) -> str | None:
        """An image is its own thumbnail; the hub scales it."""
        image = _first_image(self.source)
        if image is None:
            return None
        shutil.copyfile(image, path)
        return str(path)

    def read_input_stamps(self) -> list[str]:
        return []


class FolderCopy(FileCopy):
    """A folder already on disk becomes a folder work version: ``save_as`` copies the tree
    and checks every file against the source by sha256 (``copied_files``)."""

    folder = True

    def __init__(self, source: Path, dcc: str):
        super().__init__(source, dcc)
        self.formats = []

    def save_as(self, path: str | os.PathLike[str]) -> str:
        target = Path(path)
        if not any(p.is_file() for p in self.source.rglob("*")):
            raise SourceFileError(f"{self.source} has no files")
        expected_sha, _size, expected = copy_and_hash_tree(self.source, target)
        copied_sha, _size, copied = hash_tree(target)
        if copied_sha != expected_sha:
            bad = sorted(r for r in set(expected) | set(copied) if expected.get(r) != copied.get(r))
            raise SourceFileError(
                f"the copy of {self.source.name} does not match it (sha256): " + ", ".join(bad[:5])
            )
        self.copied_sha256, self.copied_files = copied_sha, copied
        return str(target)


class Works:
    def __init__(self, ctx: EngineContext, projects, work_versions):
        self.ctx = ctx
        self.projects = projects
        self.work_versions = work_versions

    def create_from_file(
        self,
        principal: Principal,
        category_id: str,
        name: str,
        file_path: str | os.PathLike[str],
        dcc: str | None = None,
        notes: str = "",
        vendor: str = "",
        template: Mapping[str, Any] | None = None,
        *,
        before_claim: Callable[[str, str], None] | None = None,
    ) -> tuple[Record, Record, bool]:
        """Copy ``file_path`` (a file, or a folder: TM5-107) in as the next work version of
        the work ``name`` in a category. ``template`` (``{id, scope, label}``) says it was a
        scene template (TM5-149).

        As in TM4, a live work of that name and DCC gets a new work version; otherwise a
        work is created first. Returns ``(work, work_version, created)``. ``dcc`` defaults
        to the one the extension names (``standalone`` for other files and folders). A
        file must have an extension; a folder must hold files. Nothing is written when
        the source is not usable. The work version records where it came from
        (``delivery``: source path, ``vendor`` when given, when it was received).
        ``before_claim(target_id, dcc)`` runs once the source is checked and before anything
        is written (the live work's id, or the category's when a work is to be created);
        it may raise to stop the copy (the pre hooks' ``Veto``).
        """
        self.ctx.authorize(principal, "create_work", category_id)
        category = self.ctx.get(category_id, "category")
        source = _source(file_path)
        if not isinstance(name, str):
            raise SourceFileError("work name must be a string")
        name = name.strip()
        if name:
            naming.check_name(name, "work name")
        dcc = (dcc or "").strip() or (STANDALONE if source.is_dir() else dcc_for_file(source))
        naming.sanitize_component(dcc)
        index = self.ctx.index
        for record_id in index.lineage(category.id):
            if index.is_deleted(record_id):
                raise ParentDeleted(
                    f"the {index.get(record_id).kind} {index.label(record_id)!r} is deleted: "
                    "restore it first"
                )

        subprojects, task_name, category_name = self.ctx.category_path_names(category)
        full_name = naming.construct_work_name(task_name, category_name, name)
        work = self._existing(category_id, full_name, dcc)
        # new_work_version's refusals before a number is claimed (TM5-158 notes, the file
        # name, a Local Cache Folder that cannot take it), run here too: a new work record
        # is written below and records are write-once, so a refusal after it would leave
        # an empty work holding the name.
        check_notes(self.ctx, notes, "work_version")
        ext = None if source.is_dir() else naming.normalize_extension(source.suffix)
        naming.work_file_path(subprojects, task_name, category_name, dcc, full_name, 1, ext)
        local = getattr(self.work_versions, "local", None)
        if local is not None:
            local.save_area(work if work is not None else category)
        if before_claim is not None:
            before_claim(work.id if work is not None else category_id, dcc)
        created = work is None
        if work is None:
            try:
                work = self.projects.create_work(principal, category_id, name, dcc)
            except NameCollision as exc:
                raise NameCollision(
                    exc.name,
                    exc.existing,
                    exc.existing_id,
                    f"the deleted work {exc.existing!r} still owns that folder: restore it "
                    "(Show deleted), delete it permanently to free the name, or pick another "
                    "name",
                ) from None
        delivery = {
            "source_path": str(source),
            # When it came in, as data to read; never used to order anything.
            "received": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        if isinstance(vendor, str) and vendor.strip():
            delivery["vendor"] = vendor.strip()
        if template:
            delivery["template"] = {k: str(template.get(k) or "") for k in ("id", "scope", "label")}
        if source.is_dir():
            handler: FileCopy = FolderCopy(source, dcc)
            file_format = None
        else:
            handler, file_format = FileCopy(source, dcc), source.suffix
        # A file copied in from a publish version's package is an ingest through Tik
        # Manager (TM5-175): the new work version lists that publish version.
        try:
            ingested = inputs_from_paths(self.ctx, [str(source)])
        except Exception:  # noqa: BLE001 - provenance never blocks the copy
            ingested = []
        work_version = self.work_versions.new_work_version(
            work.id,
            principal,
            handler,
            notes,
            file_format=file_format,
            delivery=delivery,
            ingested=ingested,
        )
        return work, work_version, created

    def continue_from(self, principal: Principal, work_version_id: str, notes: str = "") -> Record:
        """TM4's "save as new version" from an old one (TM5-160): copy a work version's file
        or folder, verified by sha256, as the next work version of its work, which records
        ``derived_from`` it. The old version is not touched."""
        old = self.ctx.get(work_version_id, "work_version")
        self.ctx.authorize(principal, "read", work_version_id)
        work = self.ctx.get(old.parent_id or "", "work")
        if self.ctx.index.is_deleted(work_version_id):
            raise SourceFileError("this work version is deleted: restore it first")
        # Its local copy when this machine holds one (decision 0014), else the studio's.
        source = self.ctx.file_path(old)
        if not source.exists():
            if old.body.get("storage") == "local":
                raise SourceFileError(
                    f"the file of this work version is not on this machine ({old.host} has "
                    f"it and has not sent it yet): {source}"
                )
            raise SourceFileError(f"the file of this work version is missing: {source}")
        dcc = str(work.body.get("dcc", ""))
        if source.is_dir():
            handler: FileCopy = FolderCopy(source, dcc)
            file_format = None
        else:
            handler, file_format = FileCopy(source, dcc), source.suffix
        return self.work_versions.new_work_version(
            work.id, principal, handler, notes, work_version_id, file_format=file_format
        )

    def publish_snapshot(
        self,
        principal: Principal,
        publishing: Any,
        work_version_id: str,
        notes: str,
        validations: Iterable[Mapping[str, Any]] | None = None,
        required: Iterable[str] = (),
        required_source: str = "category",
        role: str = SNAPSHOT_ROLE,
    ):
        """TM4's Publish Snapshot: publish a work version's file or folder as it is. The
        element (role ``role``, ``snapshot`` unless a caller names its data, such as
        Trigger's ``weights``) is a copy, hashed and compared with the work version's
        recorded hash before the commit; a folder records its sequences and pieces like
        any bundle. Notes are required. Returns the publish version record."""
        if not isinstance(notes, str) or not notes.strip():
            raise ValueError("say what this snapshot is: a snapshot publish needs notes")
        self.ctx.authorize(principal, "publish", work_version_id)
        work_version = self.ctx.get(work_version_id, "work_version")
        source = self.ctx.file_path(work_version)
        if not source.exists():
            raise SourceFileError(f"the file of this work version is missing: {source}")
        # The work version must still be what was saved (TM5-106): check before a number
        # is claimed, then check the copy against it.
        recorded = recorded_scene_sha256(self.ctx, work_version)
        if recorded and current_scene_sha256(self.ctx, work_version) != recorded:
            number = int(work_version.body.get("number", 0))
            raise SceneChanged(
                f"the file of work version v{number:03d} changed after it was saved; "
                "copy it in again as a new work version to publish it"
            )

        def extract(directory: Path):
            target = Path(directory) / source.name
            if source.is_dir():
                shutil.copytree(source, target)
            else:
                shutil.copyfile(source, target)
            copied = hash_file(target)[0]
            if recorded and copied != recorded:
                raise PublishError(
                    f"the copy of {source.name} does not match its work version (sha256)"
                )
            return [(role, target)]

        snapshot = {"source": work_version.body["scene_path"]}
        if work_version.body.get("delivery"):
            snapshot["delivery"] = dict(work_version.body["delivery"])
        return publishing.publish(
            work_version_id,
            principal,
            extract,
            role,
            notes=notes.strip(),
            validations=validations,
            required=list(required),
            required_source=required_source,
            snapshot=snapshot,
        )

    def _existing(self, category_id: str, full_name: str, dcc: str) -> Record | None:
        """The live work with this constructed name and DCC (case-insensitive), if any."""
        key, dcc_key = naming.collision_key(full_name), naming.collision_key(dcc)
        for work in self.ctx.index.children(category_id, "work"):
            if naming.collision_key(work.body.get("dcc", "") or "_") != dcc_key:
                continue
            if naming.collision_key(work.body.get("name", "") or "_") == key:
                return work
        return None


def _first_image(source: Path) -> Path | None:
    """The file itself when it is an image; a folder's first image (by name)."""
    if source.is_file():
        return source if source.suffix.lower() in IMAGE_EXTENSIONS else None
    for path in sorted(source.rglob("*")):
        if path.suffix.lower() in IMAGE_EXTENSIONS and path.is_file():  # stat images only
            return path
    return None


def _source(file_path: str | os.PathLike[str]) -> Path:
    if not isinstance(file_path, (str, os.PathLike)) or not str(file_path).strip():
        raise SourceFileError("choose a file or a folder")
    source = Path(os.path.abspath(file_path))
    if source.is_dir():
        if not os.access(source, os.R_OK | os.X_OK):
            raise SourceFileError(f"{source} cannot be read")
        if not any(p.is_file() for p in source.rglob("*")):
            raise SourceFileError(f"{source} has no files")
        return source
    if not source.is_file():
        raise SourceFileError(f"there is no file at {source}")
    if not source.suffix or source.suffix == ".":
        raise SourceFileError(f"{source.name} has no extension, so no application can open it")
    if not os.access(source, os.R_OK):
        raise SourceFileError(f"{source} cannot be read")
    return source
