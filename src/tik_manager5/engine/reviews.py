"""Artist review (TM5-200): sending a work version or publish version for review.

A ``review`` record under the version says what was sent, fixed when it was sent: the
movies, sequences or stills to watch (``media``), hashed, with the scene frames they stand
for, so a later preview never changes what a note was about. The version's reserved
``review`` annotation, ``{state, review, note}``, says how it stands (:data:`STATES`);
the latest change wins as for any annotation, and a version with none was never sent.

The version's author sends and withdraws it with ``write_work_versions`` (``review_own``);
anyone else needs ``review``. It is refused where the project is read-only (the studio
lock), never for a task a production tracker owns: only its status is then left alone.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

from tik_manager5 import media as media_files
from tik_manager5.core.annotations import REVIEW_STATES
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.records import Record
from tik_manager5.engine import tasks
from tik_manager5.engine.errors import WrongKind
from tik_manager5.engine.previews import VERSION_KINDS, previews_of
from tik_manager5.engine.publishing import MANIFEST_NAME, hash_file
from tik_manager5.engine.sequences import find_sequences
from tik_manager5.engine.thumbnails import current_thumbnail

if TYPE_CHECKING:
    from tik_manager5.engine import Engine

__all__ = ["REVIEW", "STATES", "media_for", "review_state", "send", "withdraw"]

REVIEW = "review"
STATES = REVIEW_STATES
#: Images a reviewer can be shown; anything else a preview wrote (sound, data) is not sent.
STILL_EXTENSIONS = (
    ".bmp", ".dpx", ".exr", ".gif", ".hdr", ".jpeg", ".jpg", ".png", ".tga", ".tif", ".tiff",
    ".webp",
)  # fmt: skip
#: The task statuses that sending moves to ``review``; a task marked done stays done.
_MOVES_TO_REVIEW = ("not_started", "in_progress", "retake")


def review_state(index, version_id: str) -> str | None:
    """The version's review state (:data:`STATES`), or None when it was never sent."""
    value = index.value(version_id, REVIEW)
    return value.get("state") if isinstance(value, dict) else None


def _version(engine: Engine, version_id: str) -> Record:
    record = engine.ctx.get(version_id)
    if record.kind not in VERSION_KINDS:
        raise WrongKind(
            f"only work versions and publish versions are reviewed; {version_id} is a {record.kind}"
        )
    if any(engine.index.is_deleted(i) for i in engine.index.lineage(version_id)):
        raise WrongKind(f"{version_id} is deleted: restore it to review it")
    return record


def _action(engine: Engine, version: Record) -> str:
    """``review_own`` for the version's author, ``create_review`` (review) else."""
    author = version.body.get("author") or version.created_by
    return "review_own" if engine.principal.is_me(author) else "create_review"


def send(
    engine: Engine,
    version_id: str,
    note: str = "",
    *,
    preview: str | None = None,
    reviewers: Iterable[str] = (),
    answered: Iterable[str] = (),
) -> Record:
    """Send a version for review; returns its ``review`` record. A version already in
    review is not sent twice: its open review is returned and nothing is written.

    ``preview`` is the id of the ``preview`` annotation to send (the newest by default),
    ``reviewers`` the people asked (none: everyone who may review) and ``answered`` the
    ids of earlier notes this version answers. The task moves to Review when the sender
    may move it there."""
    engine.refresh()
    version = _version(engine, version_id)
    action = _action(engine, version)
    engine.authorize(action, version_id)
    if review_state(engine.index, version_id) == "in_review":
        return engine.ctx.get(engine.index.value(version_id, REVIEW)["review"], "review")

    people = list(dict.fromkeys(str(p) for p in reviewers if p))
    if people:
        known = {p["id"] for p in tasks.assignable_people(engine)}
        for person in people:
            if person not in known:
                raise WrongKind(f"{person} is not a person of this project")
    media_from, preview_id, media = media_for(engine, version, preview)
    note = str(note or "").strip()
    body = {
        "note": note,
        "media_from": media_from,
        "preview": preview_id,
        "media": media,
        "reviewers": people,
        "open_notes": list(dict.fromkeys(str(n) for n in answered if n)),
    }
    review = engine.ctx.write(Record.new("review", version_id, engine.principal.id, body))
    _set_state(engine, version_id, action, "in_review", review.id, note)
    _task_to_review(engine, version_id)
    return review


def withdraw(engine: Engine, version_id: str) -> Record:
    """Take a version back out of review; returns the annotation."""
    engine.refresh()
    version = _version(engine, version_id)
    action = _action(engine, version)
    engine.authorize(action, version_id)
    if review_state(engine.index, version_id) != "in_review":
        raise WrongKind(f"{version_id} is not in review")
    review_id = engine.index.value(version_id, REVIEW)["review"]
    return _set_state(engine, version_id, action, "withdrawn", review_id)


def _set_state(
    engine: Engine, version_id: str, action: str, state: str, review_id: str, note: str = ""
) -> Record:
    value = {"state": state, "review": review_id, "note": note}
    return engine.projects.annotate(
        engine.principal, version_id, REVIEW, value, reserved=True, action=action
    )


def _task_to_review(engine: Engine, version_id: str) -> None:
    """Move the version's task to Review, or leave it alone where the sender may not (a
    task a production tracker owns, or one they are not on)."""
    index = engine.index
    for record in index.ancestors(version_id):
        if record.kind == "task":
            if tasks.task_status(index, record.id) in _MOVES_TO_REVIEW:
                try:
                    tasks.set_status(engine, [record.id], "review")
                except PermissionDenied:
                    pass
            return


# What is sent -----------------------------------------------------------------------------
def media_for(
    engine: Engine, version: Record, preview: str | None = None
) -> tuple[str, str | None, list[dict[str, Any]]]:
    """What a reviewer of ``version`` watches: ``(media_from, preview annotation id,
    media)``, each entry ``{path, role, sha256, size, first_frame, last_frame, frames,
    fps}`` with ``path`` relative to the project root.

    A work version's preview (``preview``, else the newest); a publish version's own
    preview elements, else the preview of the work version it was made from; else the
    thumbnail. Naming a ``preview`` of a publish version's work version sends that one."""
    source, media_from = version, "preview"
    if version.kind == "publish_version":
        if preview is None:
            media = _entries(engine, _published_files(engine, version), {}, version)
            if media:
                return "publish", None, media
        source = engine.index.find(str(version.body.get("work_version_id") or ""))
        media_from = "work_version"
    previews = previews_of(engine.index, source) if source is not None else []
    if preview is not None:
        previews = [p for p in previews if p["annotation_id"] == preview]
        if not previews:
            raise WrongKind(f"{preview} is not a preview of this version")
    for found in previews:
        media = _entries(engine, found["files"], found["settings"])
        if media:
            return media_from, found["annotation_id"], media
    return "thumbnail", None, _thumbnail(engine, version)


def _entries(
    engine: Engine,
    files: list[dict[str, Any]],
    settings: Mapping[str, Any],
    published: Record | None = None,
) -> list[dict[str, Any]]:
    """The movies among ``files`` and the image sequences no movie was made of; without
    any movie, the stills too. A sequence is named by its first file, and ``frames``
    counts its files."""
    movies = [f for f in files if f["path"].lower().endswith(media_files.VIDEO_EXTENSIONS)]
    out = []
    if movies:
        configured = engine.ctx.shared_setting("preview", "ffmpeg_path")
        ffmpeg = media_files.find_ffmpeg(str(configured or "") or None)
        for movie in movies:
            if published is not None:  # an unsent package is on this machine
                path = engine.ctx.file_path(published, movie["path"])
            else:
                path = engine.ctx.abs_path(movie["path"])
            out.append(_entry(movie, settings, *media_files.probe(path, ffmpeg)))

    images = {f["path"]: f for f in files if f["path"].lower().endswith(STILL_EXTENSIONS)}
    folders: dict[str, list[str]] = {}
    for path in images:
        folder, _, name = path.rpartition("/")
        folders.setdefault(folder, []).append(name)
    sequences, stills = [], []
    for folder, names in folders.items():
        prefix = f"{folder}/" if folder else ""
        found, singles = find_sequences(names)
        sequences += [(s.name, prefix + s.file(s.frames[0]), len(s.frames)) for s in found]
        stills += [prefix + name for name in singles]
    # The DCCs' extractors name a movie after its sequence (the camera), except in a run
    # of one camera, whose movie is ``<work>_review``: there the one is of the other.
    if len(movies) == len(sequences) == 1:
        sequences = []
    made = {PurePosixPath(m["path"]).stem for m in movies}
    out += [
        _entry(images[first], settings, count)
        for name, first, count in sequences
        if name not in made
    ]
    if not movies:
        out += [_entry(images[path], settings) for path in stills]
    return out


def _entry(
    file: Mapping[str, Any],
    settings: Mapping[str, Any],
    frames: int | None = None,
    fps: float | None = None,
) -> dict[str, Any]:
    """One media entry: the file as it was recorded and the scene frames it stands for."""
    first = _frame(settings.get("start_frame"))
    last = _frame(settings.get("end_frame"))
    if first is None:
        first = 1
    if last is None and frames is not None:
        last = first + frames - 1
    return {
        "path": file["path"],
        "role": file.get("role"),
        "sha256": file.get("sha256"),
        "size": file.get("size"),
        "first_frame": first,
        "last_frame": last,
        "frames": frames,
        "fps": fps,
    }


def _frame(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return round(value)


def _published_files(engine: Engine, version: Record) -> list[dict[str, Any]]:
    """The files of a publish version's preview elements, ``{path, role, sha256, size}``;
    a folder element's are read from the package's manifest, which lists them."""
    roles = version.body.get("previews") or ()
    elements = [e for e in version.body.get("elements") or () if e.get("role") in roles]
    if not any(e.get("bundled") for e in elements):
        return elements
    trees = _manifest_trees(engine, version)
    files = []
    for element in elements:
        if not element.get("bundled"):
            files.append(element)
            continue
        for rel, (sha, size) in (trees.get(element["role"]) or {}).items():
            files.append(
                {
                    "path": f"{element['path']}/{rel}",
                    "role": element["role"],
                    "sha256": sha,
                    "size": size,
                }
            )
    return files


def _manifest_trees(engine: Engine, version: Record) -> dict[str, Any]:
    """``{role: {relative path: [sha256, size]}}`` of the package's folder elements; empty
    when the manifest is not on this machine."""
    rel = engine.ctx.rel_path(engine.publishing.package_dir(version) / MANIFEST_NAME)
    try:
        manifest = json.loads(engine.ctx.file_path(version, rel).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    trees = manifest.get("files") if isinstance(manifest, dict) else None
    return trees if isinstance(trees, dict) else {}


def _thumbnail(engine: Engine, version: Record) -> list[dict[str, Any]]:
    """The version's thumbnail as one still; nothing when it has none."""
    path = current_thumbnail(engine.index, version)
    if path is None:
        return []
    try:
        sha, size = hash_file(engine.ctx.file_path(version, path))
    except OSError:  # not on this machine: the review still names it
        sha, size = None, None
    return [_entry({"path": path, "role": "thumbnail", "sha256": sha, "size": size}, {})]
