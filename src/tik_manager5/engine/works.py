"""New Work from File (TM4's ``create_work_from_path``): a file on disk becomes a work's
next work version.

The hub has no DCC, so the scene is not saved by one: the chosen file is copied, as is,
to the path the engine generates in TM4's layout
(``<subprojects>/<task>/<category>/<dcc>/<work>/<work>_v<NNN>.<ext>``). The DCC comes from
the file's extension unless the person picks one; a file no DCC opens makes a
``standalone`` work. The copy goes through the normal save flow (claim, write, record,
``latest`` pointer, event), so everything that reads work versions sees it.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from tik_manager5.core.records import Record
from tik_manager5.engine import naming
from tik_manager5.engine.auth import Principal
from tik_manager5.engine.context import EngineContext
from tik_manager5.engine.errors import NameCollision, ParentDeleted, SourceFileError

__all__ = [
    "DCC_EXTENSIONS",
    "STANDALONE",
    "FileCopy",
    "Works",
    "dcc_for_file",
]

#: The scene extensions each DCC opens. Anything else is a standalone file.
DCC_EXTENSIONS: dict[str, tuple[str, ...]] = {
    "maya": (".ma", ".mb"),
    "houdini": (".hip", ".hipnc", ".hiplc"),
    "nuke": (".nk", ".nknc"),
    "blender": (".blend",),
}

#: TM4's DCC name for a work that is just files (an image, a PDF, a reference video).
STANDALONE = "standalone"


def dcc_for_file(path: str | os.PathLike[str]) -> str:
    """The DCC that opens ``path``, from its extension; ``standalone`` when none does."""
    ext = Path(path).suffix.lower()
    for dcc, extensions in DCC_EXTENSIONS.items():
        if ext in extensions:
            return dcc
    return STANDALONE


class FileCopy:
    """A ``SceneHandler`` whose "scene" is a file already on disk: ``save_as`` copies it."""

    def __init__(self, source: Path, dcc: str):
        self.source = source
        self.name = dcc
        self.formats = [source.suffix]

    def version(self) -> str:
        return ""

    def save_as(self, path: str | os.PathLike[str]) -> str:
        shutil.copyfile(self.source, path)
        return str(path)

    def save(self, path: str | os.PathLike[str] | None = None) -> None:
        raise NotImplementedError("a copied file is never saved over")

    def thumbnail(self, path: str | os.PathLike[str], width: int, height: int) -> str | None:
        return None

    def read_input_stamps(self) -> list[str]:
        return []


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
    ) -> tuple[Record, Record, bool]:
        """Copy ``file_path`` in as the next work version of the work ``name`` in a category.

        As in TM4, a live work of that name and DCC gets a new work version; otherwise a
        work is created first. Returns ``(work, work_version, created)``. ``dcc`` defaults
        to the one the extension names (``standalone`` for other files). The file must
        exist, be a file and have an extension; nothing is written when it does not.
        """
        self.ctx.authorize(principal, "create_work", category_id)
        category = self.ctx.get(category_id, "category")
        source = _source(file_path)
        if not isinstance(name, str):
            raise SourceFileError("work name must be a string")
        name = name.strip()
        if name:
            naming.check_name(name, "work name")
        dcc = (dcc or "").strip() or dcc_for_file(source)
        naming.sanitize_component(dcc)
        index = self.ctx.index
        for record_id in index.lineage(category.id):
            if index.is_deleted(record_id):
                raise ParentDeleted(
                    f"the {index.get(record_id).kind} {index.label(record_id)!r} is deleted: "
                    "restore it first"
                )

        _subprojects, task_name, category_name = self.ctx.category_path_names(category)
        full_name = naming.construct_work_name(task_name, category_name, name)
        work = self._existing(category_id, full_name, dcc)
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
                    "(Show deleted), or pick another name",
                ) from None
        work_version = self.work_versions.new_work_version(
            work.id, principal, FileCopy(source, dcc), notes, file_format=source.suffix
        )
        return work, work_version, created

    def _existing(self, category_id: str, full_name: str, dcc: str) -> Record | None:
        """The live work with this constructed name and DCC (case-insensitive), if any."""
        key, dcc_key = naming.collision_key(full_name), naming.collision_key(dcc)
        for work in self.ctx.index.children(category_id, "work"):
            if naming.collision_key(work.body.get("dcc", "") or "_") != dcc_key:
                continue
            if naming.collision_key(work.body.get("name", "") or "_") == key:
                return work
        return None


def _source(file_path: str | os.PathLike[str]) -> Path:
    if not isinstance(file_path, (str, os.PathLike)) or not str(file_path).strip():
        raise SourceFileError("choose a file")
    source = Path(os.path.abspath(file_path))
    if source.is_dir():
        raise SourceFileError(f"{source} is a folder; New Work from File takes one file")
    if not source.is_file():
        raise SourceFileError(f"there is no file at {source}")
    if not source.suffix or source.suffix == ".":
        raise SourceFileError(f"{source.name} has no extension, so no application can open it")
    if not os.access(source, os.R_OK):
        raise SourceFileError(f"{source} cannot be read")
    return source
