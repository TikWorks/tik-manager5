"""Previews of work versions (TM5-152): Create Preview on demand, recorded and hashed.

TM4 made a playblast of the open scene from its own dialog, wrote it to a previews folder
and kept a path in the version's JSON, overwritten by the next one. Here the DCC's
preview extractor (the one a publish runs) writes into a new folder per run,
``<category>/<dcc>/previews/<work>_v<NNN>/<run>/``, and a reserved ``preview``
annotation on the version records it: ``{label, folder, files: [{path, role, sha256,
size}], settings, modified}``. Nothing is written over, every run stays in the history
(the latest one first), and a purge of the version takes its previews too.

The version's author records a preview with ``write_work_versions`` (``preview_own``);
anyone else needs ``review``.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from tik_manager5.core.files import bundle_files
from tik_manager5.core.ids import new_id
from tik_manager5.core.records import Record
from tik_manager5.engine.auth import is_me
from tik_manager5.media import VIDEO_EXTENSIONS

__all__ = [
    "PREVIEW",
    "new_preview_folder",
    "preview_action",
    "preview_files",
    "preview_root",
    "previews_of",
    "record_preview",
]

PREVIEW = "preview"
VERSION_KINDS = ("work_version", "publish_version")


def preview_action(record: Record, principal_id) -> str:
    """``preview_own`` for the version's author, ``annotate.preview`` (review) else."""
    author = record.body.get("author") or record.created_by
    return "preview_own" if is_me(principal_id, author) else f"annotate.{PREVIEW}"


def new_preview_folder(engine, version_id: str) -> Path:
    """A new, empty folder for one preview run of ``version_id`` (made here), after
    checking the principal may record one."""
    record = engine.ctx.get(version_id)
    if record.kind not in VERSION_KINDS:
        raise ValueError(f"only work versions and publish versions have previews: {record.kind}")
    engine.authorize(preview_action(record, engine.principal), version_id)
    folder = preview_root(engine, record) / new_id()[-10:].lower()
    folder.mkdir(parents=True, exist_ok=False)
    return folder


def preview_root(engine, record: Record) -> Path:
    """The folder the version's preview run folders are made in; it may not exist yet."""
    from tik_manager5.engine import naming

    if record.kind == "work_version":
        work = engine.ctx.get(record.parent_id or "", "work")
        number = int(record.body["number"])
    else:
        publish = engine.ctx.get(record.parent_id or "", "publish")
        work = engine.ctx.get(publish.parent_id or "", "work")
        number = int(record.body["number"])
    base = engine.ctx.abs_path(naming.preview_dir(*engine.ctx.work_path_names(work), number))
    if record.kind == "publish_version":
        base = base.parent / f"{base.name}_publish"
    return base


def record_preview(
    engine,
    version_id: str,
    folder: str | os.PathLike[str],
    elements: Iterable[tuple[str, str | os.PathLike[str]]],
    *,
    label: str = "",
    settings: Mapping[str, Any] | None = None,
    modified: bool = False,
) -> Record:
    """Hash what a preview run wrote (``elements``: ``(role, path)``, files or folders of
    image sequences, inside ``folder``) and record it on the version."""
    from tik_manager5.engine.publishing import _hash_bytes, hash_file

    record = engine.ctx.get(version_id)
    action = preview_action(record, engine.principal)
    engine.authorize(action, version_id)
    root = Path(folder)
    files = []
    for role, path in elements:
        path = Path(path)
        if not path.exists():
            continue
        if root not in path.parents and path != root:
            raise ValueError(f"{path} is not inside the preview folder {root}")
        if path.is_dir():  # the listing says what is a file: no stat each
            hashed = [(single, _hash_bytes(single)) for single in bundle_files(path)]
        else:
            hashed = [(path, hash_file(path))] if path.is_file() else []
        for single, (sha, size) in hashed:
            files.append(
                {"path": engine.ctx.rel_path(single), "role": role, "sha256": sha, "size": size}
            )
    if not files:
        raise ValueError("the preview wrote no files")
    value = {
        "label": label.strip(),
        "folder": engine.ctx.rel_path(root),
        "files": files,
        "settings": _jsonable(settings or {}),
        "modified": bool(modified),
    }
    return engine.projects.annotate(
        engine.principal, version_id, PREVIEW, value, reserved=True, action=action
    )


def previews_of(index, record: Record) -> list[dict[str, Any]]:
    """The version's previews, newest first: ``{label, folder, by, at, files, movies,
    sequences, modified, settings}``. ``movies`` are the files a player plays; each
    ``sequences`` entry is one image sequence (``pattern``, ``first_file``, ``first``,
    ``last``, ``count``...) or a single image, paths relative to the project root."""
    from tik_manager5.engine.history import newest_first
    from tik_manager5.engine.sequences import find_sequences

    out = []
    for annotation in newest_first(index, record.id, PREVIEW):  # ``at`` is shown only
        value = annotation.body.get("value")
        if not isinstance(value, dict) or not isinstance(value.get("files"), list):
            continue
        files = [f for f in value["files"] if isinstance(f, dict) and f.get("path")]
        movies = [f["path"] for f in files if f["path"].lower().endswith(VIDEO_EXTENSIONS)]
        images: dict[str, list[str]] = {}
        for f in files:
            if f["path"].lower().endswith(VIDEO_EXTENSIONS):
                continue
            folder, _, name = f["path"].rpartition("/")
            images.setdefault(folder, []).append(name)
        sequences = []
        for folder, names in images.items():
            found, rest = find_sequences(names)
            for sequence in found:
                entry = {"folder": folder, "name": sequence.name}
                sequences.append({**entry, **sequence.to_dict(folder)})
            sequences += [
                {"folder": folder, "name": n, "first_file": f"{folder}/{n}", "count": 1}
                for n in rest
            ]
        out.append(
            {
                "annotation_id": annotation.id,
                "label": str(value.get("label") or ""),
                "folder": value.get("folder"),
                "by": annotation.created_by,
                "at": annotation.created_at,
                "files": files,
                "movies": movies,
                "sequences": sequences,
                "settings": value.get("settings") or {},
                "modified": bool(value.get("modified")),
            }
        )
    return out


def preview_files(index, record: Record) -> list[dict[str, Any]]:
    """Every file the version's previews recorded (``{path, sha256, size}``), for a purge."""
    return [
        {"path": f["path"], "sha256": f.get("sha256"), "size": f.get("size")}
        for preview in previews_of(index, record)
        for f in preview["files"]
    ]


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)
