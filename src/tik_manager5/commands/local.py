"""``tik local ...``: local work on this machine (decision 0014).

- ``tik local status ROOT``: the localization in effect for this project, every
  ``localization`` and ``local_cache`` setting with where its value comes from, and the
  Local Cache Folder with its problems.
- ``tik local send ROOT [ID...] [--all]``: Send to Studio; ``tik local sync ROOT`` sends
  everything of yours saved here (TM4's Sync).
- ``tik local pull ROOT ID... [--with-dependencies]``: Make Available Locally (a version,
  work, task...; with every version they depend on).
- ``tik local clean ROOT [--apply] [--limit-gb N] [--include-deleted-unsent]``: Free
  Local Space; lists first, removes only with ``--apply``.
- ``tik local verify ROOT``, ``tik local relink ROOT``: re-hash local copies; find them
  again after moving the Local Cache Folder.
- ``tik local report ROOT``: the Unsent Work report per artist and machine.
- ``tik local lost ROOT ID [--reason R]`` / ``tik local lost ROOT --host HOST``: Mark as
  Lost.
- ``tik local queue ROOT ID... [--pull]`` / ``--unsent [--latest]``: queue sends (or pulls)
  on this machine's transfer queue; ``tik local run ROOT [--budget S]`` works it (resuming
  what a closed DCC left); ``tik local jobs ROOT [--retry ID...] [--cancel ID...]``.
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
from typing import Any, Callable

from tik_manager5.commands._common import CommandError, add_project_arguments
from tik_manager5.core.errors import PermissionDenied, TikError

__all__ = ["open_engine", "register", "status_doc"]


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "local",
        help="local work: status, send, pull, clean...",
        description="Work in a Local Cache Folder and send only what is needed to the studio.",
    )
    sub = parser.add_subparsers(dest="local_command", required=True)
    status = sub.add_parser("status", help="the localization in effect and where it comes from")
    _common(status)
    status.set_defaults(func=run_status)
    for module in _EXTRA:
        module(sub)


def _engine_errors(func: Callable[[argparse.Namespace], int]):
    """Show what the engine refuses (an unknown id, a bad name...) as ``tik: error:``, not
    as a traceback. ``PermissionDenied`` goes on to the CLI, which reports it itself."""

    @functools.wraps(func)
    def wrapper(args: argparse.Namespace) -> int:
        try:
            return func(args)
        except PermissionDenied:
            raise
        except (TikError, ValueError) as exc:
            raise CommandError(str(exc)) from None

    return wrapper


def _register_send(sub) -> None:
    send = sub.add_parser("send", help="Send to Studio: send versions saved on this machine")
    _common(send)
    send.add_argument("record_ids", nargs="*", help="work or publish version ids")
    send.add_argument("--all", action="store_true", help="every version of yours not sent")
    send.set_defaults(func=run_send)


@_engine_errors
def run_send(args: argparse.Namespace) -> int:
    engine = open_engine(args)
    if args.all:
        results = engine.send_all()
    elif args.record_ids:
        results = engine.send(args.record_ids)
    else:
        raise CommandError("name the versions to send, or use --all")
    if args.json:
        json.dump([r.to_dict() for r in results], sys.stdout, indent=2)
        print()
    else:
        for result in results:
            print(("ok    " if result.ok else "FAILED ") + result.message)
        if not results:
            print("Nothing to send.")
    return 0 if all(r.ok for r in results) else 1


def _register_files(sub) -> None:
    sync = sub.add_parser("sync", help="send every version of yours saved on this machine")
    _common(sync)
    sync.set_defaults(func=lambda a: run_send(_with(a, all=True, record_ids=[])))
    pull = sub.add_parser("pull", help="Make Available Locally: copy from the studio")
    _common(pull)
    pull.add_argument("record_ids", nargs="+", help="versions, works, tasks... to copy here")
    pull.add_argument(
        "--with-dependencies",
        action="store_true",
        help="also every version they depend on (their dependency closure)",
    )
    pull.set_defaults(func=run_pull)
    clean = sub.add_parser("clean", help="Free Local Space: list, then remove with --apply")
    _common(clean)
    clean.add_argument("--apply", action="store_true", help="remove what the plan lists")
    clean.add_argument(
        "--limit-gb",
        type=float,
        default=None,
        help="keep the area under N GB (default: your Cache limit setting)",
    )
    clean.add_argument(
        "--include-deleted-unsent",
        action="store_true",
        help="also remove deleted versions never sent (recorded as lost)",
    )
    clean.set_defaults(func=run_clean)
    verify = sub.add_parser("verify", help="re-hash this machine's local copies")
    _common(verify)
    verify.set_defaults(func=run_verify)
    relink = sub.add_parser("relink", help="find local copies again after moving the folder")
    _common(relink)
    relink.set_defaults(func=run_relink)
    report = sub.add_parser("report", help="the Unsent Work report per artist and machine")
    _common(report)
    report.set_defaults(func=run_report)
    lost = sub.add_parser("lost", help="Mark as Lost: a version, or every one on a machine")
    _common(lost)
    lost.add_argument("record_id", nargs="?", help="the version whose file is gone")
    lost.add_argument("--host", help="every unsent version saved on this machine")
    lost.add_argument("--reason", default="", help="why (kept with it)")
    lost.set_defaults(func=run_lost)


def _with(args: argparse.Namespace, **values: Any) -> argparse.Namespace:
    for key, value in values.items():
        setattr(args, key, value)
    return args


def _print(args: argparse.Namespace, doc: Any, lines: list[str]) -> None:
    if args.json:
        json.dump(doc, sys.stdout, indent=2, sort_keys=True)
        print()
    else:
        for line in lines:
            print(line)


@_engine_errors
def run_pull(args: argparse.Namespace) -> int:
    results = open_engine(args).make_available(
        args.record_ids, with_dependencies=bool(getattr(args, "with_dependencies", False))
    )
    _print(
        args,
        [r.to_dict() for r in results],
        [("ok    " if r.ok else "FAILED ") + r.message for r in results] or ["Nothing to copy."],
    )
    return 0 if all(r.ok for r in results) else 1


@_engine_errors
def run_clean(args: argparse.Namespace) -> int:
    engine = open_engine(args)
    limit_gb = args.limit_gb
    if limit_gb is None:  # the artist's Cache limit (Settings > Localization), 0 for none
        limit_gb = engine.localization().cache_limit_gb or None
    options = {"limit_gb": limit_gb, "include_deleted_unsent": args.include_deleted_unsent}
    if not args.apply:
        plan = engine.free_local_space(dry_run=True, **options)
        free = sum(i.size for i in plan if i.action != "keep")
        lines = [f"{i.action:<12} {i.rel_path}  ({i.reason})" for i in plan]
        lines.append(f"{free / 1024**2:.1f} MB would be freed. Run again with --apply.")
        _print(args, [i.to_dict() for i in plan], lines)
        return 0
    removed = engine.free_local_space(dry_run=False, **options)
    freed = sum(i.size for i in removed)
    lines = [f"removed {i.rel_path}" for i in removed]
    lines.append(f"Freed {freed / 1024**2:.1f} MB.")
    _print(args, [i.to_dict() for i in removed], lines)
    return 0


@_engine_errors
def run_verify(args: argparse.Namespace) -> int:
    problems = open_engine(args).verify_local()
    _print(args, problems, [p["problem"] for p in problems] or ["Every local copy is intact."])
    return 1 if problems else 0


@_engine_errors
def run_relink(args: argparse.Namespace) -> int:
    found = open_engine(args).relink_local()
    _print(args, {"found": found}, [f"Found {found} local copies."])
    return 0


@_engine_errors
def run_report(args: argparse.Namespace) -> int:
    groups = open_engine(args).unsent_report()
    lines = []
    for group in groups:
        lines.append(
            f"{group['owner']} on {group['host']}: {len(group['versions'])} version(s) not "
            f"sent, oldest saved {group['oldest']}"
        )
    _print(args, groups, lines or ["Nothing is waiting to be sent."])
    return 0


@_engine_errors
def run_lost(args: argparse.Namespace) -> int:
    engine = open_engine(args)
    if args.host:
        written = engine.mark_host_lost(args.host, args.reason)
        _print(
            args,
            [r.to_dict() for r in written],
            [f"Marked {len(written)} version(s) on {args.host} as lost."],
        )
        return 0
    if not args.record_id:
        raise CommandError("name the version, or use --host")
    written = engine.mark_lost(args.record_id, args.reason)
    _print(args, written.to_dict(), ["Marked as lost."])
    return 0


def _register_queue(sub) -> None:
    queue = sub.add_parser("queue", help="queue sends or pulls on this machine's queue")
    _common(queue)
    queue.add_argument("record_ids", nargs="*", help="work or publish version ids")
    queue.add_argument("--pull", action="store_true", help="queue Make Available Locally")
    queue.add_argument("--unsent", action="store_true", help="every version of yours not sent")
    queue.add_argument("--latest", action="store_true", help="with --unsent: newest per work")
    queue.set_defaults(func=run_queue)
    run = sub.add_parser("run", help="work the transfer queue until nothing is due")
    _common(run)
    run.add_argument("--budget", type=float, default=None, help="stop after S seconds")
    run.set_defaults(func=run_run)
    jobs = sub.add_parser("jobs", help="the transfer queue: queued, running, done, failed")
    _common(jobs)
    jobs.add_argument("--retry", type=int, nargs="*", default=[], help="queue failed jobs again")
    jobs.add_argument("--cancel", type=int, nargs="*", default=[], help="cancel jobs")
    jobs.set_defaults(func=run_jobs_command)


@_engine_errors
def run_queue(args: argparse.Namespace) -> int:
    engine = open_engine(args)
    if args.unsent:
        jobs = engine.queue_unsent(latest_only=args.latest)
    elif args.record_ids:
        try:
            jobs = engine.queue_transfers("pull" if args.pull else "send", args.record_ids)
        except ValueError as exc:
            raise CommandError(str(exc)) from None
    else:
        raise CommandError("name the versions to queue, or use --unsent")
    lines = [f"queued {j.kind} of {j.record_id} (job {j.id})" for j in jobs]
    _print(args, [j.to_dict() for j in jobs], lines or ["Nothing to queue."])
    return 0


@_engine_errors
def run_run(args: argparse.Namespace) -> int:
    results = open_engine(args).run_transfers(budget_seconds=args.budget)
    lines = [f"{r['state']:<9} job {r['job']}: {r['message']}" for r in results]
    _print(args, results, lines or ["Nothing is due."])
    return 0 if all(r["ok"] for r in results) else 1


@_engine_errors
def run_jobs_command(args: argparse.Namespace) -> int:
    engine = open_engine(args)
    queue = engine.local.queue()
    if args.retry:
        queue.retry(args.retry)
    if args.cancel:
        queue.cancel(args.cancel)
    jobs = engine.transfer_jobs()
    lines = []
    for job in jobs:
        size = f" {job.bytes_done}/{job.bytes_total} bytes" if job.state == "running" else ""
        why = f": {job.error}" if job.error and job.state != "done" else ""
        lines.append(f"{job.id:>4} {job.state:<9} {job.kind} {job.record_id}{size}{why}")
    _print(args, [j.to_dict() for j in jobs], lines or ["The transfer queue is empty."])
    return 0


#: Subcommand registrars, in order.
_EXTRA: list = [_register_send, _register_files, _register_queue]


def _common(parser: argparse.ArgumentParser) -> None:
    add_project_arguments(parser)
    parser.add_argument("--user", help="who is acting (default: TIK_USER or your login)")
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")


def open_engine(args: argparse.Namespace):
    """An engine as the studio person this login is (``--user``/``TIK_USER`` only where the
    access mode allows it), on this machine's host name and the given metadata folder."""
    from tik_manager5.commands import _common

    meta = _common.metadata_root(args)
    if not meta.is_dir():
        raise CommandError(f"{meta} does not exist; is {args.project_root} a tik project?")
    return _common.open_engine(args.project_root, getattr(args, "user", None), metadata_root=meta)


def status_doc(engine) -> dict[str, Any]:
    from tik_manager5.localization import check_cache_folder

    settings = engine.settings()
    found = engine.localization(fresh=True)
    items = [
        {"section": i.section, "key": i.key, "value": i.value, "source": i.source}
        for i in settings.items
        if i.section in ("localization", "local_cache")
    ]
    area = engine.local_area()
    studio = engine.studio()
    problems = check_cache_folder(
        engine.local.folder,
        project_roots=[engine.project_root],
        studio_folder=studio.folder if studio is not None else None,
        min_free=0,
    )
    unsent = engine.unsent_versions(engine.ctx.host)
    return {
        "project_root": str(engine.project_root),
        "effective": found.to_dict(),
        "settings": items,
        "folder": str(engine.local.folder),
        "folder_problems": problems,
        "area": str(area.root) if area is not None else None,
        "unsent_here": len(unsent),
    }


@_engine_errors
def run_status(args: argparse.Namespace) -> int:
    doc = status_doc(open_engine(args))
    if args.json:
        json.dump(doc, sys.stdout, indent=2, sort_keys=True)
        print()
        return 0
    eff = doc["effective"]
    state = "on" if eff["enabled"] else "off"
    print(f"Localization: {state} (policy {eff['policy']}). {eff['reason']}")
    print(f"Cache Work Files: {'on' if eff['cache_works'] else 'off'}")
    print(f"Cache Publish Files: {'on' if eff['cache_publishes'] else 'off'}")
    print(f"Publish staging: {eff['publish_staging']}")
    print(f"Local Cache Folder: {doc['folder']}")
    for problem in doc["folder_problems"]:
        print(f"  problem: {problem}")
    if doc["area"]:
        print(f"This project's area: {doc['area']}")
    print(f"Versions only on this machine: {doc['unsent_here']}")
    print("Settings:")
    for item in doc["settings"]:
        print(
            f"  {item['section']}.{item['key']} = {json.dumps(item['value'])}  [{item['source']}]"
        )
    return 0
