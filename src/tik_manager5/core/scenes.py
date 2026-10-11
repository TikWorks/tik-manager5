"""Matching a scene file back to its work version record, shared by every index."""

from __future__ import annotations

from collections.abc import Iterable

from tik_manager5.core.records import Record

__all__ = ["scene_key", "pick_scene_work_version"]


def scene_key(rel_path: str) -> str:
    """How scene paths are matched: POSIX separators, case-folded.

    Case-insensitive because Windows and macOS artists may hand back a path in
    another case; the sanitizer already keeps two works from differing by case.
    """
    return str(rel_path).replace("\\", "/").casefold()


def pick_scene_work_version(rel_path: str, candidates: Iterable[Record]) -> Record | None:
    """The one work version for a scene path among live candidates sharing its key.

    An exact-case match wins, then the highest claimed number, then the greatest id.
    """
    wanted = str(rel_path).replace("\\", "/")
    ranked = sorted(
        candidates,
        key=lambda r: (
            r.body.get("scene_path") == wanted,
            int(r.body.get("number", 0) or 0),
            r.id,
        ),
    )
    return ranked[-1] if ranked else None
