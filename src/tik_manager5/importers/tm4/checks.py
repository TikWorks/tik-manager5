"""Checks that run on a read TM4 project before anything is written."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

from tik_manager5.importers.tm4.reader import PURGATORY_DIR, TM4Project
from tik_manager5.importers.tm4.report import Code, Severity

__all__ = ["run_checks", "windows_path_issues", "WINDOWS_MAX_PATH"]

WINDOWS_MAX_PATH = 260
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{n}" for p in ("COM", "LPT") for n in range(1, 10)}
_INVALID = re.compile(r'[<>:"|?*\x00-\x1f]')


def windows_path_issues(rel_path: str) -> tuple[list[str], list[str]]:
    """(reserved-name segments, segments with characters Windows refuses) of a POSIX path."""
    reserved, invalid = [], []
    for segment in rel_path.split("/"):
        if not segment or segment in (".", ".."):
            continue
        stem = segment.split(".")[0].rstrip(" ").upper()
        if stem in _RESERVED or segment.endswith((" ", ".")):
            reserved.append(segment)
        if _INVALID.search(segment):
            invalid.append(segment)
    return reserved, invalid


def _check_path(p: TM4Project, rel_path: str | None, source: str, seen: set[str]) -> None:
    if not rel_path or rel_path in seen:
        return
    seen.add(rel_path)
    reserved, invalid = windows_path_issues(rel_path)
    if reserved:
        p.problem(
            Code.WINDOWS_RESERVED_NAME,
            Severity.WARNING,
            f"{rel_path!r} uses names Windows reserves: {', '.join(reserved)}",
            source,
        )
    if invalid:
        p.problem(
            Code.WINDOWS_INVALID_CHARACTER,
            Severity.WARNING,
            f"{rel_path!r} has characters Windows refuses in: {', '.join(invalid)}",
            source,
        )
    full = len(p.root.as_posix()) + 1 + len(rel_path)
    if full > WINDOWS_MAX_PATH:
        p.problem(
            Code.PATH_TOO_LONG,
            Severity.WARNING,
            f"path is {full} characters under this project root (Windows limit "
            f"{WINDOWS_MAX_PATH}): {rel_path!r}",
            source,
        )


def _exists(root: Path, rel_path: str) -> bool:
    return root.joinpath(*rel_path.split("/")).exists()


def _duplicates(p: TM4Project, label: str, items: Iterable[tuple[object, str]]) -> None:
    by_id: dict[object, list[str]] = defaultdict(list)
    for tm4_id, source in items:
        if tm4_id is None or isinstance(tm4_id, (dict, list)):
            continue
        by_id[tm4_id].append(source)
    for tm4_id, sources in by_id.items():
        if len(sources) > 1:
            p.problem(
                Code.DUPLICATE_TM4_ID,
                Severity.WARNING,
                f"{label} id {tm4_id} is used by {len(sources)} items: {', '.join(sources)}; "
                "each is imported separately",
                sources[0],
            )


def run_checks(p: TM4Project) -> None:
    """Add file, id and path problems to ``p.problems``. Reads the disk; writes nothing."""
    seen: set[str] = set()

    for sub in p.subs.values():
        _check_path(p, sub.path, sub.source, seen)
    for task in p.tasks.values():
        _check_path(p, task.key.removeprefix("task:"), task.source, seen)

    for work in p.works.values():
        _check_path(p, work.source, work.source, seen)
        for v in work.work_versions:
            if not v.scene_path:
                p.problem(
                    Code.MISSING_WORK_FILE,
                    Severity.WARNING,
                    f"{work.name} v{v.number:03d} has no scene_path",
                    work.source,
                )
                continue
            _check_path(p, v.scene_path, work.source, seen)
            v.file_exists = _exists(p.root, v.scene_path)
            if v.deleted and not v.file_exists:
                purgatory = f"{PURGATORY_DIR}/{v.scene_path}"
                if _exists(p.root, purgatory):
                    v.purgatory_path = purgatory
                    continue
            if v.file_exists:
                continue
            if v.localized:
                # TM4's Localization, not synced: imported as only on its workstation.
                where = v.workstation or "the machine that saved it"
                p.problem(
                    Code.LOCALIZED,
                    Severity.WARNING,
                    f"{work.name} v{v.number:03d} was saved in a TM4 local cache on {where} "
                    f"({v.localized_path or 'path unknown'}) and never synced; imported as "
                    "only on that machine. Copy the file into the project to make it "
                    "reachable.",
                    work.source,
                )
                continue
            note = " (deleted in TM4, not in .purgatory either)" if v.deleted else ""
            p.problem(
                Code.MISSING_WORK_FILE,
                Severity.WARNING,
                f"{work.name} v{v.number:03d}: {v.scene_path} does not exist{note}",
                work.source,
            )

    for pub in p.publish_versions.values():
        _check_path(p, pub.source, pub.source, seen)
        unsynced = False
        for el in pub.elements:
            _check_path(p, el.path, pub.source, seen)
            el.exists = el.abs_path.exists()
            if el.exists:
                continue
            if pub.localized:
                unsynced = True
                continue
            if pub.deleted and _exists(p.root, f"{PURGATORY_DIR}/{el.path}"):
                el.purgatory_path = f"{PURGATORY_DIR}/{el.path}"
                continue
            note = " (deleted in TM4, not in .purgatory either)" if pub.deleted else ""
            p.problem(
                Code.MISSING_PUBLISH_FILE,
                Severity.WARNING,
                f"publish version v{pub.number:03d} element {el.role!r}: "
                f"{el.path} does not exist{note}",
                pub.source,
            )
        if unsynced:
            pub.local_only = True
            p.problem(
                Code.LOCALIZED,
                Severity.WARNING,
                f"publish version v{pub.number:03d} was written to a TM4 local cache "
                f"({pub.localized_path or 'path unknown'}) and never synced; imported as "
                "only on the machine that published it (live does not move to it). Copy "
                "its package into the project to make it reachable.",
                pub.source,
            )

    ids = [(p.tm4_id, p.structure_source)] + [
        (s.tm4_id, f"{s.source}:{s.path}") for s in p.subs.values() if not s.synthetic
    ]
    _duplicates(p, "subproject", ids)
    _duplicates(p, "task", [(t.tm4_id, t.source) for t in p.tasks.values()])
    _duplicates(p, "work", [(w.tm4_id, w.source) for w in p.works.values()])
    _duplicates(p, "publish version", [(x.tm4_id, x.source) for x in p.publish_versions.values()])
