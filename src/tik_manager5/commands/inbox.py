"""``tik inbox``: the studio's inbox of external seats' submissions (decision 0007).

On a studio machine with the project folder::

    tik inbox list ROOT [--state quarantined]
    tik inbox show ROOT <submission>                 # an id, or the start of one
    tik inbox validate ROOT <submission> [--plugins DIR]
    tik inbox accept ROOT <submission>               # becomes a live publish version
    tik inbox reject ROOT <submission> --reason "Wrong frame range"

``validate`` runs the category's publish workflow (decision 0006) with the plugins installed
here (entry points, and ``--plugins`` folders) over the submitted files; ``accept`` needs it
to have passed. ``validate`` exits 1 when it fails.
"""

from __future__ import annotations

import argparse
import json
import socket
from typing import Any

from tik_manager5.commands._common import (
    CommandError,
    add_project_arguments,
    cli_principal,
    metadata_root,
)
from tik_manager5.core.annotations import INGEST_STATES
from tik_manager5.core.errors import TikError
from tik_manager5.engine import Engine
from tik_manager5.inbox import (
    Submission,
    accept,
    find_submission,
    list_submissions,
    reject,
    validate,
)
from tik_manager5.workflows import WorkflowError


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "inbox",
        help="external seats' submissions: list, validate, accept, reject",
        description="Submissions from external seats wait here, quarantined, until a studio "
        "machine validates and accepts them.",
    )
    actions = parser.add_subparsers(dest="action", metavar="<action>", required=True)

    list_ = actions.add_parser("list", help="the submissions, oldest first")
    add_project_arguments(list_)
    list_.add_argument("--state", action="append", choices=INGEST_STATES, help="only these")
    list_.add_argument("--json", action="store_true", help="print JSON")
    list_.set_defaults(func=run_list)

    show = actions.add_parser("show", help="one submission, with its validation report")
    add_project_arguments(show)
    show.add_argument("submission", help="its id, or the start of it")
    show.add_argument("--json", action="store_true", help="print JSON")
    show.set_defaults(func=run_show)

    check = actions.add_parser("validate", help="run the publish workflow over a submission")
    add_project_arguments(check)
    check.add_argument("submission", help="its id, or the start of it")
    check.add_argument(
        "--plugins", action="append", default=[], metavar="DIR", help="a plugin folder to load"
    )
    check.add_argument(
        "--no-entry-points", action="store_true", help="do not load installed plugin packages"
    )
    check.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    check.add_argument("--json", action="store_true", help="print the report as JSON")
    check.set_defaults(func=run_validate)

    take = actions.add_parser("accept", help="publish a validated submission")
    add_project_arguments(take)
    take.add_argument("submission", help="its id, or the start of it")
    take.add_argument("--notes", help="notes for the publish version (default: the seat's)")
    take.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    take.set_defaults(func=run_accept)

    turn_down = actions.add_parser("reject", help="turn a submission down, with a reason")
    add_project_arguments(turn_down)
    turn_down.add_argument("submission", help="its id, or the start of it")
    turn_down.add_argument("--reason", required=True, help="what the seat is told")
    turn_down.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    turn_down.set_defaults(func=run_reject)


def _open(args: argparse.Namespace) -> Engine:
    meta = metadata_root(args)
    if not meta.is_dir():
        raise CommandError(f"{meta} does not exist; is {args.project_root} a tik project?")
    return Engine.open(
        args.project_root,
        cli_principal(getattr(args, "user", None)),
        metadata_root=meta,
        host=socket.gethostname(),
    )


def _find(engine: Engine, ref: str) -> Submission:
    try:
        return find_submission(engine, ref)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None


def _who(engine: Engine, principal_id: str) -> str:
    record = engine.index.find(principal_id)
    if record is not None and record.kind == "principal":
        return str(record.body.get("name") or principal_id)
    return principal_id


def _where(engine: Engine, submission: Submission) -> str:
    work_version = engine.index.find(submission.work_version_id)
    if work_version is None:
        return "?"
    work = engine.index.find(work_version.parent_id or "")
    name = engine.index.label(work.id) if work is not None else "?"
    return f"{name} v{int(work_version.body.get('number', 0)):03d}"


def _summary(engine: Engine, submission: Submission) -> dict[str, Any]:
    body = submission.record.body
    return {
        "id": submission.id,
        "state": submission.state,
        "reason": submission.ingest.reason,
        "submitted_by": submission.principal_id,
        "submitted_by_name": _who(engine, submission.principal_id),
        "work_version": _where(engine, submission),
        "work_version_id": submission.work_version_id,
        "roles": [e.get("role") for e in body.get("elements") or ()],
        "entry": body.get("entry"),
        "notes": body.get("notes", ""),
        "created_at": submission.record.created_at,
        "publish_version_id": submission.ingest.publish_version_id,
    }


def run_list(args: argparse.Namespace) -> int:
    engine = _open(args)
    found = list_submissions(engine, states=args.state)
    rows = [_summary(engine, s) for s in found]
    if args.json:
        print(json.dumps({"submissions": rows}, indent=2, sort_keys=True))
        return 0
    if not rows:
        print("The inbox is empty.")
        return 0
    for row in rows:
        roles = ", ".join(str(r) for r in row["roles"])
        print(
            f"{row['id'][:18]}  {row['state']:<11}  {row['work_version']}  "
            f"by {row['submitted_by_name']}  [{roles}]"
        )
    return 0


def run_show(args: argparse.Namespace) -> int:
    engine = _open(args)
    submission = _find(engine, args.submission)
    if args.json:
        print(json.dumps(submission.to_dict(), indent=2, sort_keys=True))
        return 0
    row = _summary(engine, submission)
    print(f"Submission {row['id']}")
    print(f"  state:     {row['state']}" + (f" ({row['reason']})" if row["reason"] else ""))
    print(f"  from:      {row['submitted_by_name']} ({row['submitted_by']})")
    print(f"  of:        {row['work_version']}")
    print(f"  entry:     {row['entry']}")
    for element in submission.record.body.get("elements") or ():
        print(f"  element:   {element['role']}: {element['name']} ({element['size']} bytes)")
    if row["notes"]:
        print(f"  notes:     {row['notes']}")
    if row["publish_version_id"]:
        print(f"  published: {row['publish_version_id']}")
    validation = submission.ingest.validation
    if validation:
        print(f"  validation: {'passed' if validation.get('ok') else 'failed'}")
        for problem in validation.get("problems") or ():
            print(f"    problem: {problem}")
        for warning in validation.get("warnings") or ():
            print(f"    warning: {warning}")
    return 0


def run_validate(args: argparse.Namespace) -> int:
    engine = _open(args)
    submission = _find(engine, args.submission)
    try:
        submission, report = validate(
            engine,
            submission.id,
            plugin_dirs=args.plugins,
            entry_points=not args.no_entry_points,
        )
    except (TikError, WorkflowError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True, default=str))
        return 0 if report.ok else 1
    workflow = report.workflow or {}
    print(f"Workflow: {workflow.get('name', '?')} (version {workflow.get('version', '?')})")
    for step in report.steps:
        message = f": {step['message']}" if step.get("message") else ""
        print(f"  {step['step']}: {step['state']}{message}")
    for problem in report.problems:
        print(f"  problem: {problem}")
    for warning in report.warnings:
        print(f"  warning: {warning}")
    if report.ok:
        print(f"Validated. Accept it with: tik inbox accept {args.project_root} {submission.id}")
        return 0
    print("Validation failed; the submission stays quarantined.")
    return 1


def run_accept(args: argparse.Namespace) -> int:
    engine = _open(args)
    submission = _find(engine, args.submission)
    try:
        record = accept(engine, submission.id, notes=args.notes)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print(
        f"Accepted: publish version v{int(record.body['number']):03d} ({record.id}) is live, "
        f"from {_who(engine, submission.principal_id)}."
    )
    for line in engine.publish_messages:
        print(f"  {line}")
    return 0


def run_reject(args: argparse.Namespace) -> int:
    engine = _open(args)
    submission = _find(engine, args.submission)
    try:
        reject(engine, submission.id, args.reason)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print(f"Rejected {submission.id}: {args.reason.strip()}")
    return 0
