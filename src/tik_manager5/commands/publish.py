"""``tik publish``: publish a work version headless, in its DCC's batch interpreter (TM5-109).

::

    tik publish WORK_VERSION [--project ROOT] [--workflow NAME] [--notes TEXT]
                [--ignore PLUGIN=REASON ...] [--skip EXTRACT ...] [--python PATH]
                [--dry-run] [--json]

``WORK_VERSION`` is a work version id, a work id (its latest work version) or the scene
file of a work version (the project is then found from it). The publish runs the same
category definition (or ``--workflow``), validators, extracts, gates and hooks as the
Publish button in the DCC; a failed check that may be ignored needs ``--ignore`` with a
reason. ``--dry-run`` prints the batch command and runs nothing.

Exit codes: 0 published, 1 the publish failed (a check, an extract, a hook's veto), 2 it
could not start (no batch interpreter, unknown work version).
"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from pathlib import Path

from tik_manager5.commands._common import CommandError, open_engine
from tik_manager5.core.errors import RecordNotFound
from tik_manager5.engine import METADATA_DIR, Engine
from tik_manager5.engine.new_project import is_tm5_project
from tik_manager5.headless import (
    HeadlessError,
    batch_command,
    batch_python,
    dependency_problems,
    publish_args,
    run_batch,
)


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "publish",
        help="publish a work version headless (mayapy, hython, Nuke -t, blender -b)",
        description="Open a work version's scene in its DCC's batch interpreter and publish "
        "it as the DCC's Publish button does: the same validators, extracts, gates and hooks.",
    )
    parser.add_argument(
        "work_version", help="work version id, work id (its latest) or the scene file"
    )
    parser.add_argument("--project", metavar="ROOT", help="the project folder (default: found)")
    parser.add_argument("--workflow", metavar="NAME", help="run this publish workflow instead")
    parser.add_argument("--notes", default="", help="the publish notes")
    parser.add_argument(
        "--ignore",
        action="append",
        default=[],
        metavar="PLUGIN=REASON",
        help="ignore an ignorable failed check, with the reason recorded (repeatable); a "
        "workflow step's name means that step only, a plugin's name means every step of it "
        "when no step has that name",
    )
    parser.add_argument(
        "--skip",
        action="append",
        default=[],
        metavar="EXTRACT",
        help="skip an optional extract (repeatable); a workflow step's name means that step "
        "only, a plugin's name means every step of it when no step has that name",
    )
    parser.add_argument("--python", metavar="PATH", help="the batch interpreter to run")
    parser.add_argument("--user", help="principal id to publish as (default: $TIK_USER or login)")
    parser.add_argument("--dry-run", action="store_true", help="print the command, run nothing")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    parser.set_defaults(func=run)


def _project_of(path: Path) -> Path | None:
    current = path.resolve()
    for folder in (current, *current.parents):
        if is_tm5_project(folder):  # a .tik with no store (say ~/.tik/run) is no project
            return folder
    return None


def resolve(args: argparse.Namespace) -> tuple[Engine, str, str, str]:
    """``(engine, work version id, dcc, dcc version)`` the arguments name."""
    target = args.work_version
    as_path = Path(target)
    root = Path(args.project) if args.project else None
    if root is None:
        root = _project_of(as_path if as_path.exists() else Path.cwd())
    if root is None or not (root / METADATA_DIR).is_dir():
        raise CommandError("no Tik Manager project here; pass --project ROOT", code=2)
    engine = open_engine(root, args.user)
    record = None
    if as_path.exists() and as_path.is_file():
        found = engine.context_for_path(as_path.resolve())
        if found is None:
            raise CommandError(f"{target} is not the scene of a work version here", code=2)
        record = engine.get(found.work_version_id)
    else:
        try:
            record = engine.get(target)
        except RecordNotFound:
            raise CommandError(f"no work version or work {target!r} in {root}", code=2) from None
        if record.kind == "work":
            latest = engine.latest_work_version(record.id)
            if latest is None:
                raise CommandError(f"work {target} has no work version yet", code=2)
            record = latest
        elif record.kind != "work_version":
            raise CommandError(f"{target} is a {record.kind}, not a work version", code=2)
    work = engine.get(record.parent_id or "")
    return (
        engine,
        record.id,
        str(work.body.get("dcc") or "standalone"),
        str(record.body.get("dcc_version") or ""),
    )


def _ignore(pairs: list[str]) -> dict[str, str]:
    out = {}
    for pair in pairs:
        name, _, reason = pair.partition("=")
        out[name.strip()] = reason.strip()
    return out


def run(args: argparse.Namespace) -> int:
    engine, work_version_id, dcc, dcc_version = resolve(args)
    batch_args = publish_args(
        engine.project_root,
        work_version_id,
        dcc,
        # Only an asked-for identity: the batch resolves this login (and TIK_USER, which it
        # inherits) to the same studio person or newcomer on its own (decision 0013).
        user=args.user or "",
        workflow=args.workflow,
        notes=args.notes,
        ignore=_ignore(args.ignore),
        skip=args.skip,
    )
    try:
        python = batch_python(dcc, dcc_version, python=args.python)
        command = batch_command(dcc, batch_args, python)
    except (HeadlessError, LookupError) as exc:
        raise CommandError(str(exc), code=2) from None
    if args.dry_run:
        print(" ".join(shlex.quote(a) for a in command.argv))
        return 0
    for line in dependency_problems(engine, work_version_id):  # TM5-175
        print(f"warning: {line}", file=sys.stderr)
    print(f"Publishing in {Path(python).name} ({dcc})...", file=sys.stderr)
    try:
        done = run_batch(command, echo=lambda line: print(line, file=sys.stderr))
    except HeadlessError as exc:
        raise CommandError(str(exc), code=2) from None
    if args.json:
        print(json.dumps({"returncode": done.returncode, **done.result}, indent=2, default=str))
    else:
        print(done.message)
        for line in done.result.get("details") or []:
            print(f"  {line}")
    if done.ok:
        return 0
    return 2 if done.returncode == 2 or not done.result else 1
