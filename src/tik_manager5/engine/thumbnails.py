"""Replacing a version's thumbnail (TM5-151).

TM4 let an artist replace a work version's thumbnail from the viewport, a screen region
or an image file, and wrote the new image over the old one. Publish versions could not
take one. TM5 also takes an image pasted from the clipboard. A replacement writes a new
image beside the original, never over it, and a reserved ``thumbnail`` annotation names
it: ``{path, sha256, size, source}``. The record stays write-once, the latest change
wins, and every earlier image stays in the history with who captured it and when. Work
versions and publish versions both take one.

The version's author replaces it with ``write_work_versions`` (``thumbnail_own``);
anyone else needs ``review``. The engine copies image files; capturing the viewport is
the DCC's (``SceneHandler.thumbnail``) and grabbing the screen is the hub's.
"""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path
from typing import Any

from tik_manager5.core.ids import new_id
from tik_manager5.core.records import Record
from tik_manager5.engine.auth import is_me

LOG = logging.getLogger(__name__)

__all__ = [
    "IMAGE_EXTENSIONS",
    "SOURCES",
    "THUMBNAIL",
    "current_thumbnail",
    "replace_thumbnail",
    "thumbnail_action",
    "thumbnail_files",
    "thumbnail_history",
]

THUMBNAIL = "thumbnail"
#: Where a replacement came from.
SOURCES = ("viewport", "screen", "file", "clipboard")
#: Images a thumbnail may be. GIF and WebP may be animated: the hub plays them on hover.
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".webp")
VERSION_KINDS = ("work_version", "publish_version")


def current_thumbnail(index, record: Record) -> str | None:
    """The thumbnail to show, relative to the project root: the latest replacement, else
    the one the version was saved with."""
    value = index.value(record.id, THUMBNAIL)
    if isinstance(value, dict) and isinstance(value.get("path"), str):
        return value["path"]
    found = record.body.get("thumbnail")
    return found if isinstance(found, str) and found else None


def thumbnail_history(index, record: Record) -> list[dict[str, Any]]:
    """Every thumbnail the version had, the current one first: ``{path, by, at, source,
    current}``. The original is ``source: "saved"`` (or ``"published"``)."""
    from tik_manager5.engine.history import newest_first

    out: list[dict[str, Any]] = []
    for annotation in newest_first(index, record.id, THUMBNAIL):  # ``at`` is shown only
        value = annotation.body.get("value")
        if isinstance(value, dict) and isinstance(value.get("path"), str):
            out.append(
                {
                    "path": value["path"],
                    "by": annotation.created_by,
                    "at": annotation.created_at,
                    "source": str(value.get("source") or "file"),
                    "annotation_id": annotation.id,
                }
            )
    original = record.body.get("thumbnail")
    if isinstance(original, str) and original:
        out.append(
            {
                "path": original,
                "by": record.body.get("author") or record.created_by,
                "at": record.created_at,
                "source": "saved" if record.kind == "work_version" else "published",
                "annotation_id": None,
            }
        )
    current = current_thumbnail(index, record)
    for entry in out:
        entry["current"] = entry["path"] == current
    return out


def thumbnail_files(index, record: Record) -> list[dict[str, Any]]:
    """The replacement images (``{path, sha256, size}``), for a purge."""
    out = []
    for annotation in index.annotations(record.id, THUMBNAIL):
        value = annotation.body.get("value")
        if isinstance(value, dict) and isinstance(value.get("path"), str):
            out.append(
                {"path": value["path"], "sha256": value.get("sha256"), "size": value.get("size")}
            )
    return out


def thumbnail_action(record: Record, principal_id) -> str:
    """``thumbnail_own`` for the version's author, ``annotate.thumbnail`` (review) else."""
    author = record.body.get("author") or record.created_by
    return "thumbnail_own" if is_me(principal_id, author) else f"annotate.{THUMBNAIL}"


def _folder(engine, record: Record) -> Path:
    original = record.body.get("thumbnail")
    if isinstance(original, str) and original:
        return engine.ctx.abs_path(original).parent
    if record.kind == "publish_version":
        return engine.publishing.package_dir(record)
    from tik_manager5.engine import naming

    work = engine.ctx.get(record.parent_id or "", "work")
    rel = naming.thumbnail_path(*engine.ctx.work_path_names(work), int(record.body["number"]))
    return engine.ctx.abs_path(rel).parent


def _stem(engine, record: Record) -> str:
    original = record.body.get("thumbnail")
    if isinstance(original, str) and original:
        return Path(original).stem
    if record.kind == "publish_version":
        return "thumbnail"
    work = engine.ctx.get(record.parent_id or "", "work")
    return f"{work.body.get('name', 'work')}_v{int(record.body['number']):03d}_thumbnail"


def replace_thumbnail(engine, version_id: str, source_path: str | os.PathLike[str], source: str):
    """Copy the image at ``source_path`` in beside the version's thumbnail and make it the
    version's thumbnail. Returns the annotation. The source file is left as it is."""
    from tik_manager5.engine.publishing import hash_file

    if source not in SOURCES:
        raise ValueError(f"source must be one of {', '.join(SOURCES)}")
    record = engine.ctx.get(version_id)
    if record.kind not in VERSION_KINDS:
        raise ValueError(f"only work versions and publish versions take a thumbnail: {record.kind}")
    action = thumbnail_action(record, engine.principal)
    engine.authorize(action, version_id)
    if isinstance(engine.index.value(version_id, "purged"), dict):
        raise ValueError("its files were purged from disk; it takes no new thumbnail")
    if record.kind == "publish_version" and engine.publishing.unsent(record):
        # Its package is only in this machine's cache: an image written at the studio
        # would make the package folder there, and the send would then refuse it.
        raise ValueError(
            "this publish version is only on this machine; "
            "send it to the studio first, then replace its thumbnail"
        )
    path = Path(source_path)
    ext = path.suffix.lower()
    if ext not in IMAGE_EXTENSIONS:
        kinds = ", ".join(IMAGE_EXTENSIONS)
        raise ValueError(f"a thumbnail is a {kinds} image, not {ext or path.name}")
    if not path.is_file():
        raise FileNotFoundError(f"no image at {path}")
    folder = _folder(engine, record)
    folder.mkdir(parents=True, exist_ok=True)
    # A new name every time: nothing is written over, two machines never collide.
    target = folder / f"{_stem(engine, record)}_{new_id()[-8:].lower()}{ext}"
    with open(path, "rb") as reader, open(target, "xb") as writer:
        shutil.copyfileobj(reader, writer)
    sha, size = hash_file(target)
    if record.kind == "publish_version" and engine.publishing._write_protect():
        # Every file of a package is read-only, the thumbnail too (protect.py).
        from tik_manager5.engine.protect import protect_tree

        for problem in protect_tree(target):
            LOG.warning("could not make the new thumbnail read-only: %s", problem)
    value = {"path": engine.ctx.rel_path(target), "sha256": sha, "size": size, "source": source}
    return engine.projects.annotate(
        engine.principal, version_id, THUMBNAIL, value, reserved=True, action=action
    )
