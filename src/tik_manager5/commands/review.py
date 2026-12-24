"""``tik review``: send versions for review, see what waits, and decide (TM5-200).

- ``tik review list [--project ROOT] [--json]``: the versions waiting for your review, each
  with the day it was sent (this machine's day).
- ``tik review show VERSION [--json]``: a version's reviews, with their notes.
- ``tik review send VERSION [-m NOTE]``: send a version for review.
- ``tik review approve VERSION [-m NOTE] [--task-done]``.
- ``tik review retake VERSION -m NOTE``: say what to change.

``VERSION`` is a work version or publish version id or its ``tik://`` link, a work's path or
id (its latest work version), or the scene file of a work version. Without ``--project`` the
project is found from that file or the current folder.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from tik_manager5.commands._common import CommandError, open_engine
from tik_manager5.commands.create import _engine_errors
from tik_manager5.commands.path import _record
from tik_manager5.commands.publish import _project_of
from tik_manager5.core.annotations import REVIEW_LABELS as STATE_LABELS
from tik_manager5.engine import METADATA_DIR, Engine


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "review",
        help="send versions for review, see what waits, approve or ask for a retake",
        description="Artist review: what waits for you, a version's reviews and their notes, "
        "and the decision.",
    )
    sub = parser.add_subparsers(dest="review_command", metavar="<subcommand>", required=True)

    listed = sub.add_parser("list", help="the versions waiting for your review")
    _project_option(listed)
    listed.add_argument("--json", action="store_true", help="print JSON")
    listed.set_defaults(func=run_list)

    show = _version_command(sub, "show", "a version's reviews with their notes", run_show)
    show.add_argument("--json", action="store_true", help="print JSON")

    send = _version_command(sub, "send", "send a version for review", run_send)
    _note_option(send, "one line for the reviewers")

    approve = _version_command(sub, "approve", "approve a version sent for review", run_decide)
    _note_option(approve, "a line for the artist")
    approve.add_argument("--task-done", action="store_true", help="mark the task done too")
    approve.set_defaults(state="approved")

    retake = _version_command(sub, "retake", "ask for a retake of a version", run_decide)
    _note_option(retake, "what to change (needed unless the review has notes)")
    retake.set_defaults(state="retake", task_done=False)


def _version_command(sub, name: str, help_text: str, run) -> argparse.ArgumentParser:
    parser = sub.add_parser(name, help=help_text)
    parser.add_argument(
        "version",
        metavar="VERSION",
        help="a version's id or tik:// link, a work's path or id (its latest work version) "
        "or a scene file",
    )
    _project_option(parser)
    parser.set_defaults(func=run)
    return parser


def _project_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--project", metavar="ROOT", help="the project folder (default: found)")


def _note_option(parser: argparse.ArgumentParser, help_text: str) -> None:
    parser.add_argument("-m", dest="note", metavar="NOTE", default="", help=help_text)


def _open(args: argparse.Namespace, near: Path | None = None) -> Engine:
    root = Path(args.project) if args.project else _project_of(near or Path.cwd())
    if root is None or not (root / METADATA_DIR).is_dir():
        raise CommandError("no Tik Manager project here; pass --project ROOT")
    return open_engine(root)


def _version(args: argparse.Namespace) -> tuple[Engine, str]:
    """The engine and the id of the version ``args.version`` names."""
    scene = Path(args.version)
    if scene.is_file():
        engine = _open(args, scene)
        found = engine.context_for_path(scene.resolve())
        if found is None:
            raise CommandError(f"{args.version} is not the scene of a work version here")
        return engine, found.work_version_id
    engine = _open(args)
    projects = engine.index.records("project")
    if not projects:
        raise CommandError(f"{engine.project_root} holds no project")
    record = _record(engine, projects[0], args.version)
    if record.kind == "work":
        latest = engine.latest_work_version(record.id)
        if latest is None:
            raise CommandError(f"work {args.version} has no work version yet")
        record = latest
    if record.kind not in ("work_version", "publish_version"):
        raise CommandError(f"{args.version} is a {record.kind}, not a version")
    return engine, record.id


def _line(text: str) -> str:
    return " ".join(text.split())


def _local_day(at: str) -> str:
    """The day of a record's UTC time where the reader is: ``2026-12-23``."""
    try:
        return str(datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone().date())
    except ValueError:
        return at[:10]


def _label(engine: Engine, version_id: str) -> str:
    """``anim_Animation_main work version v001``."""
    version = engine.get(version_id)
    work = next((r for r in engine.index.ancestors(version_id) if r.kind == "work"), None)
    name = f"{engine.label(work.id)} " if work is not None else ""
    return f"{name}{version.kind.replace('_', ' ')} v{int(version.body['number']):03d}"


def run_list(args: argparse.Namespace) -> int:
    engine = _open(args)
    with _engine_errors():
        rows = engine.review_queue()
    if args.json:
        print(json.dumps(rows, indent=2, sort_keys=True))
        return 0
    for row in rows:
        number = f"v{row['number']:03d}"
        cells = (
            _local_day(row["at"]),
            row["path"],
            row["work"],
            number,
            row["sender"],
            _line(row["note"]),
        )
        print("  ".join(cells).rstrip())
    if not rows:
        print("Nothing to review.")
    return 0


def run_show(args: argparse.Namespace) -> int:
    from tik_manager5.engine.tasks import person_namer

    engine, version_id = _version(args)
    with _engine_errors():
        reviews = engine.reviews_of(version_id)
    if args.json:
        print(json.dumps(reviews, indent=2, sort_keys=True))
        return 0
    name = person_namer(engine)
    for review in reviews:
        state = STATE_LABELS.get(review["state"], "Sent")
        print(f"{state}, sent by {name(review['by'])} on {review['at'][:10]}")
        if review["note"]:
            print(f"  {_line(review['note'])}")
        decision = review["decision"]
        if decision:
            said = f": {_line(decision['note'])}" if decision["note"] else ""
            print(f"  {STATE_LABELS[decision['state']]} by {name(decision['by'])}{said}")
        for note in review["notes"]:
            box = "[x]" if note["resolved"] else "[ ]"
            where = _frames(review, note)
            print(f"  {box} {where}  {name(note['by'])}: {_line(note['text']) or '(a drawing)'}")
            for reply in note["replies"]:
                print(f"        {name(reply['by'])}: {_line(reply['text']) or '(a drawing)'}")
    if not reviews:
        print("Never sent for review.")
    return 0


def _frames(review: dict[str, Any], note: dict[str, Any]) -> str:
    """The scene frame or frames a note is on."""
    from tik_manager5.engine.reviews import frame_label

    if note["media"] is None:
        return "whole version"
    if note["frame"] is None:
        return "picture"
    if note["media_frame_to"] is None:
        return str(note["frame"])
    last = frame_label(review["media"][note["media"]], note["media_frame_to"])
    return f"{note['frame']}-{last}"


def run_send(args: argparse.Namespace) -> int:
    engine, version_id = _version(args)
    with _engine_errors():
        engine.send_to_review(version_id, args.note)
    print(f"{_label(engine, version_id)}: {STATE_LABELS['in_review']}")
    return 0


def run_decide(args: argparse.Namespace) -> int:
    from tik_manager5.engine.reviews import is_promoted, promotion_after

    engine, version_id = _version(args)
    with _engine_errors():
        engine.refresh()
        before = is_promoted(engine, version_id)
        engine.decide_review(version_id, args.state, args.note, task_done=args.task_done)
        promotion = promotion_after(engine, version_id, args.state, before)
    print(f"{_label(engine, version_id)}: {STATE_LABELS[args.state]}")
    if promotion == "not_promoted":
        print("Not promoted: you may not promote here, or the version is not at the studio yet.")
    return 0
