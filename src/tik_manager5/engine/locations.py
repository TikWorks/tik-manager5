"""Where records are on disk, and where a save or publish would write, without writing.

``folder_of`` (TM5-159) is the folder (and, for a work version, the file) of any record,
built from the names records were created with, so a renamed record still opens the right
folder; ``link_for`` is its ``tik://`` link. Hub, CLI (``tik path``) and sidecar
(``paths.of``) all use it.

``plan_new_work``, ``plan_work_version`` and ``plan_publish`` are the dry runs
behind the hub's live path preview (TM5-158): the folder, the file name and the next number
a Save New Work, Increment Version, Ingest Version or Publish would get, never claiming it,
plus the sentence saying why it cannot happen when it cannot.
"""

from __future__ import annotations

import posixpath
from typing import Any

from tik_manager5.core.errors import TikError
from tik_manager5.core.records import Record
from tik_manager5.engine import naming
from tik_manager5.engine.context import EngineContext
from tik_manager5.engine.deletion import erased
from tik_manager5.engine.publishing import publish_id_for

__all__ = [
    "TIK_LINK_PREFIX",
    "folder_of",
    "link_for",
    "locate",
    "plan_new_work",
    "plan_publish",
    "plan_work_version",
    "structure_names",
]


#: ``tik://<project id>/<record id>``: a link to one record that survives renames and moves.
TIK_LINK_PREFIX = "tik://"


def link_for(ctx: EngineContext, record_id: str) -> str:
    """The ``tik://`` link of a record: its project's id, then its own."""
    return f"{TIK_LINK_PREFIX}{ctx.project_id() or 'project'}/{record_id}"


def structure_names(ctx: EngineContext, record: Record) -> list[str]:
    """The creation names from the top subproject down to ``record`` (a subproject, task or
    category), as their folders are named. Renames and moves never change them."""
    names: list[str] = []
    current: Record | None = record
    seen: set[str] = set()
    while current is not None and current.kind in ("subproject", "task", "category"):
        if current.id in seen:
            break
        seen.add(current.id)
        names.append(str(current.body.get("name", "")))
        current = ctx.index.find(current.parent_id) if current.parent_id else None
    names.reverse()
    return names


def _join(*parts: str) -> str:
    return "/".join(p for p in parts if p)


def folder_of(ctx: EngineContext, record: Record) -> dict[str, Any]:
    """``{folder, file}`` of a record, relative to the project root (POSIX; "" is the root):
    the folder Open folder shows and, for a work version, its scene file (a folder work
    version is its own folder). A publish version's folder is its package."""
    kind = record.kind
    file = None
    if kind == "project":
        folder = ""
    elif kind in ("subproject", "task", "category"):
        folder = _join(*(naming.sanitize_component(n) for n in structure_names(ctx, record)))
    elif kind == "work":
        subprojects, task, category, dcc, name = ctx.work_path_names(record)
        base = _join(*(naming.sanitize_component(n) for n in (*subprojects, task, category)))
        folder = _join(base, naming.sanitize_component(dcc), naming.work_dir_component(name))
    elif kind == "work_version":
        scene = str(record.body.get("scene_path") or "")
        if record.body.get("folder"):
            folder, file = scene, None
        else:
            folder, file = posixpath.dirname(scene), scene
    elif kind == "publish":
        work = ctx.get(record.parent_id or "", "work")
        folder = naming.publish_dir(*ctx.work_path_names(work))
    elif kind == "publish_version":
        publish = ctx.get(record.parent_id or "", "publish")
        work = ctx.get(publish.parent_id or "", "work")
        number = int(record.body.get("number") or 0)
        folder = naming.publish_version_dir(*ctx.work_path_names(work), number)
    else:
        raise TikError(f"a {kind} has no folder of its own")
    return {"folder": folder, "file": file}


def locate(ctx: EngineContext, record: Record) -> dict[str, Any]:
    """Everything Open folder and the Copy menu need for a record: its id and ``tik://``
    link, its folder and file relative to the project root and absolute, the project's
    metadata folder, and its local copy's folder (None until local work exists)."""
    found = folder_of(ctx, record)
    store_root = getattr(ctx.store, "root", None)
    return {
        "id": record.id,
        "kind": record.kind,
        "label": ctx.index.label(record.id),
        "link": link_for(ctx, record.id),
        "folder": found["folder"],
        "abs_folder": str(ctx.abs_path(found["folder"]))
        if found["folder"]
        else str(ctx.project_root),
        "file": found["file"],
        "abs_file": str(ctx.abs_path(found["file"])) if found["file"] else None,
        "metadata_root": None if store_root is None else str(store_root),
        "local": None,
    }


def _problem(exc: Exception) -> str:
    text = str(exc) or type(exc).__name__
    return text[:1].upper() + text[1:]


def _next_number(ctx: EngineContext, stream_id: str) -> int:
    """The number the stream would claim now: only a guide, nothing is reserved."""
    return int(ctx.store.highest_claimed(stream_id)) + 1


def _version_plan(
    ctx: EngineContext, names: tuple, number: int, file_format: str | None
) -> dict[str, Any]:
    rel = naming.work_file_path(*names, number, file_format)
    return {
        "folder": posixpath.dirname(rel),
        "file_name": posixpath.basename(rel),
        "path": rel,
        "abs_folder": str(ctx.abs_path(posixpath.dirname(rel))),
        "abs_path": str(ctx.abs_path(rel)),
        "number": number,
    }


def _empty(problem: str, **extra: Any) -> dict[str, Any]:
    return {
        "ok": False,
        "problem": problem,
        "folder": "",
        "file_name": "",
        "path": "",
        "abs_folder": "",
        "abs_path": "",
        "number": 0,
        **extra,
    }


def _format(file_format: str | None) -> str | None:
    """None for a folder work version; else the extension as typed (``.ma`` or ``ma``)."""
    text = (file_format or "").strip()
    return text or None


def _kind_of_version(ctx: EngineContext, work_id: str) -> str | None:
    """What the work's newest version is: ``"folder"``, its file's extension, or None
    when it has none yet."""
    versions = ctx.index.work_versions(work_id)
    if not versions:
        return None
    newest = max(versions, key=lambda version: int(version.body.get("number", 0) or 0))
    if newest.body.get("folder"):
        return "folder"
    return naming.normalize_extension(str(newest.body.get("file_format") or "")) or None


def _format_refusal(ctx: EngineContext, work: Any, dcc: str, file_format: str | None) -> str:
    """Why this save cannot be the next version of ``work``: a folder into a file
    work, a file into a folder work, or a format its DCC does not save beside the
    work's own (a ``.usda`` into a ``.trf`` work); ``""`` when it can."""
    from tik_manager5.core import dccs

    have = _kind_of_version(ctx, work.id)
    wanted = _format(file_format)
    want = naming.normalize_extension(wanted) if wanted else "folder"
    if have is None or have == want:
        return ""
    spec = dccs.spec_for(dcc)
    family = {naming.normalize_extension(e) for e in spec.all_extensions} if spec else set()
    if have != "folder" and want != "folder" and {have, want} <= family:
        return ""  # a Maya .ma work takes a .mb version, as in TM4
    said = {"folder": "a folder"}
    name = work.body.get("name", "")
    return (
        f"{name} is a work of {said.get(have, have)} versions; this saves "
        f"{said.get(want, want)}: pick another work, or type a new name."
    )


def plan_new_work(
    ctx: EngineContext,
    category_id: str,
    name: str,
    dcc: str,
    file_format: str | None,
    check_format: bool = False,
) -> dict[str, Any]:
    """What Save New Work of ``name`` in a category would write: the work's full name
    (``<task>_<category>_<name>``), its folder and file name and the version number. As
    Save New Work does, a live work of that name and DCC gets its next version
    (``existing_work_id``); otherwise the work is new and starts at v001.
    ``check_format``: ``file_format`` is what will be saved (``""`` or None a folder),
    and an existing work whose versions are another kind refuses the plan (the quick
    Save New Work says so before it closes)."""
    category = ctx.get(category_id, "category")
    typed = name.strip() if isinstance(name, str) else ""
    try:
        if typed:
            naming.check_name(name, "the work name")
        _subprojects, task, category_name = ctx.category_path_names(category)
        full = naming.construct_work_name(task, category_name, typed)
        naming.work_dir_component(full)
        if not (dcc or "").strip():
            raise naming.InvalidName("no application is named")
        naming.sanitize_component(dcc)
    except (TikError, ValueError) as exc:
        return _empty(_problem(exc), work_name="", existing_work_id=None)
    for record_id in ctx.index.lineage(category.id):
        if ctx.index.is_deleted(record_id):
            kind = ctx.index.get(record_id).kind
            return _empty(
                f"The {kind} {ctx.index.label(record_id)!r} is deleted: restore it first.",
                work_name=full,
                existing_work_id=None,
            )
    key, dcc_key = naming.collision_key(full), naming.collision_key(dcc)
    existing = None
    for work in ctx.index.children(category_id, "work", include_deleted=True):
        if naming.collision_key(work.body.get("dcc", "") or "_") != dcc_key:
            continue
        if naming.collision_key(work.body.get("name", "") or "_") != key:
            continue
        if erased(ctx.index, work.id):
            continue  # deleted permanently: the name is free
        if ctx.index.is_deleted(work.id):
            return _empty(
                f"The deleted work {work.body.get('name')!r} still owns that folder: restore "
                "it (Show deleted), delete it permanently to free the name, or pick another "
                "name.",
                work_name=full,
                existing_work_id=None,
            )
        existing = work
    if check_format and existing is not None:
        refusal = _format_refusal(ctx, existing, dcc, file_format)
        if refusal:
            return _empty(refusal, work_name=full, existing_work_id=None)
    names = (*ctx.category_path_names(category), dcc, full)
    number = _next_number(ctx, existing.id) if existing is not None else 1
    try:
        plan = _version_plan(ctx, names, number, _format(file_format))
    except (TikError, ValueError) as exc:
        return _empty(_problem(exc), work_name=full, existing_work_id=None)
    return {
        "ok": True,
        "problem": "",
        **plan,
        "work_name": full,
        "existing_work_id": existing.id if existing is not None else None,
    }


def plan_work_version(ctx: EngineContext, work_id: str, file_format: str | None) -> dict[str, Any]:
    """What the next work version of a work (Increment Version, Ingest Version) would be."""
    work = ctx.get(work_id, "work")
    full = str(work.body.get("name", ""))
    if ctx.index.is_deleted(work_id):
        return _empty("The work is deleted: restore it first.", work_name=full)
    try:
        plan = _version_plan(
            ctx, ctx.work_path_names(work), _next_number(ctx, work_id), _format(file_format)
        )
    except (TikError, ValueError) as exc:
        return _empty(_problem(exc), work_name=full)
    return {"ok": True, "problem": "", **plan, "work_name": full}


def plan_publish(ctx: EngineContext, work_version_id: str) -> dict[str, Any]:
    """The publish version folder a publish of this work version would get now."""
    work_version = ctx.get(work_version_id, "work_version")
    work = ctx.get(work_version.parent_id or "", "work")
    number = _next_number(ctx, publish_id_for(work.id))
    try:
        rel = naming.publish_version_dir(*ctx.work_path_names(work), number)
    except (TikError, ValueError) as exc:
        return _empty(_problem(exc), work_name=str(work.body.get("name", "")))
    return {
        "ok": True,
        "problem": "",
        "folder": rel,
        "file_name": "",
        "path": rel,
        "abs_folder": str(ctx.abs_path(rel)),
        "abs_path": str(ctx.abs_path(rel)),
        "number": number,
        "work_name": str(work.body.get("name", "")),
    }
