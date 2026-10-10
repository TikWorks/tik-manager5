"""``tik tracker``: link a project to a production tracker (Kitsu), sync it, post publishes.

    tik tracker login --url https://kitsu.example.com --login arda@example.com
    tik tracker projects --url https://kitsu.example.com
    tik tracker link ROOT --url https://kitsu.example.com --project "Sintel Shorts"
    tik tracker sync ROOT --dry-run          # what would be created, linked or renamed
    tik tracker sync ROOT                    # do it
    tik tracker status ROOT [--check]
    tik tracker push ROOT [PUBLISH_VERSION_ID] [--dry-run]
    tik tracker unlink ROOT

Logins never go into the project: ``login`` saves them in the user's ``trackers.json``,
and ``TIK_KITSU_LOGIN``/``TIK_KITSU_PASSWORD`` (or ``TIK_KITSU_TOKEN``) override it (see
``tik.trackers.credentials``). Sync creates subprojects, tasks and categories the way TM4's
Kitsu sync lays them out and never deletes anything (docs/decisions/0005).
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys

from tik.commands._common import CommandError, add_project_arguments
from tik.commands.create import _open
from tik.core.errors import TikError
from tik.trackers import (
    TRACKERS,
    TrackerError,
    link_project,
    open_tracker,
    pick_status,
    require_link,
    status,
    tracker_info,
    unlink_project,
)
from tik.trackers.credentials import Credentials, config_path, save_credentials
from tik.trackers.push import push_pending, push_publish_version
from tik.trackers.sync import Sync, SyncResult

_OPS = {"create": "+", "link": "=", "update": "~"}


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "tracker",
        help="link to a production tracker (Kitsu), sync it, post publishes",
        description="Production trackers: link this project to a Kitsu project, pull its "
        "assets, sequences, shots and tasks into subprojects, tasks and categories, and "
        "post a comment when something is published.",
    )
    actions = parser.add_subparsers(dest="action", metavar="<action>", required=True)

    def tracker_arg(p: argparse.ArgumentParser) -> None:
        p.add_argument(
            "--tracker", default="kitsu", choices=sorted(TRACKERS), help="default: kitsu"
        )

    def user_arg(p: argparse.ArgumentParser) -> None:
        p.add_argument("--user", help="principal id to act as (default: $TIK_USER or login)")

    login = actions.add_parser("login", help="check a login and remember it for this user")
    tracker_arg(login)
    login.add_argument("--url", required=True, help="e.g. https://kitsu.example.com")
    login.add_argument("--login", help="email or login (asked when missing)")
    login.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    login.add_argument("--token-stdin", action="store_true", help="read an API token from stdin")
    login.add_argument("--no-remember", action="store_true", help="only check it; save nothing")
    login.set_defaults(func=run_login)

    projects = actions.add_parser("projects", help="list the tracker's projects")
    tracker_arg(projects)
    projects.add_argument("--url", required=True)
    projects.add_argument("--json", action="store_true", help="print JSON")
    projects.set_defaults(func=run_projects)

    link = actions.add_parser("link", help="link this project to a tracker project")
    add_project_arguments(link)
    tracker_arg(link)
    link.add_argument("--url", required=True, help="e.g. https://kitsu.example.com")
    link.add_argument("--project", required=True, help="the tracker project's name or id")
    link.add_argument(
        "--status",
        default="",
        help="status a publish sets on the tracker task (default: keep it)",
    )
    link.add_argument(
        "--no-push", action="store_true", help="do not comment on the tracker when publishing"
    )
    user_arg(link)
    link.set_defaults(func=run_link)

    unlink = actions.add_parser("unlink", help="unlink this project (records keep their links)")
    add_project_arguments(unlink)
    tracker_arg(unlink)
    user_arg(unlink)
    unlink.set_defaults(func=run_unlink)

    sync = actions.add_parser(
        "sync", help="pull the tracker project into subprojects, tasks and categories"
    )
    add_project_arguments(sync)
    tracker_arg(sync)
    sync.add_argument(
        "--dry-run", action="store_true", help="only list what would change; write nothing"
    )
    sync.add_argument("--json", action="store_true", help="print JSON")
    user_arg(sync)
    sync.set_defaults(func=run_sync)

    st = actions.add_parser("status", help="what this project is linked to")
    add_project_arguments(st)
    st.add_argument("--check", action="store_true", help="also log in to the tracker")
    st.add_argument("--json", action="store_true", help="print JSON")
    user_arg(st)
    st.set_defaults(func=run_status)

    push = actions.add_parser(
        "push", help="post publish versions to their tracker tasks (the pending ones by default)"
    )
    add_project_arguments(push)
    tracker_arg(push)
    push.add_argument("publish_version_id", nargs="?", help="one publish version id")
    push.add_argument("--dry-run", action="store_true", help="only say what would be posted")
    user_arg(push)
    push.set_defaults(func=run_push)


def _fail(exc: Exception) -> CommandError:
    return CommandError(str(exc))


def run_login(args: argparse.Namespace) -> int:
    label = tracker_info(args.tracker).label
    token = password = ""
    login = args.login or ""
    if args.token_stdin:
        token = sys.stdin.readline().strip()
    else:
        if not login:
            login = input(f"{label} login (email): ").strip()
        password = sys.stdin.readline().rstrip("\n") if args.password_stdin else getpass.getpass()
    creds = Credentials(login, password, token, source="typed in")
    if not creds.usable:
        raise CommandError("give a login and password, or a token")
    try:
        user = open_tracker(args.tracker, args.url, creds).connect()
    except TrackerError as exc:
        raise _fail(exc) from None
    print(f"Logged in to {label} at {args.url} as {user.name or user.login}")
    if not args.no_remember:
        path = save_credentials(args.tracker, args.url, login=login, password=password, token=token)
        print(f"Saved the login in {path} (readable by you only)")
    return 0


def run_projects(args: argparse.Namespace) -> int:
    try:
        port = open_tracker(args.tracker, args.url)
        port.connect()
        found = port.projects()
    except TrackerError as exc:
        raise _fail(exc) from None
    if args.json:
        print(json.dumps([p.to_dict() for p in found], indent=2, ensure_ascii=False))
        return 0
    for project in found:
        state = f"  ({project.status})" if project.status else ""
        print(f"{project.name}{state}  {project.id}")
    return 0


def run_link(args: argparse.Namespace) -> int:
    engine, _project = _open(args)
    label = tracker_info(args.tracker).label
    try:
        port = open_tracker(args.tracker, args.url)
        port.connect()
        wanted = args.project.strip()
        found = [p for p in port.projects() if wanted in (p.id, p.name)]
        if not found:
            folded = [p for p in port.projects() if p.name.casefold() == wanted.casefold()]
            found = folded
        if len(found) != 1:
            names = ", ".join(p.name for p in port.projects()) or "none"
            what = "several projects match" if found else "no project matches"
            raise CommandError(f"{label}: {what} {wanted!r} (projects: {names})")
        status_name = pick_status(port, args.status)
        link_project(
            engine,
            args.tracker,
            port.url,
            found[0].id,
            found[0].name,
            push_on_publish=not args.no_push,
            publish_status=status_name,
        )
    except (TikError, ValueError) as exc:
        raise _fail(exc) from None
    push = "off" if args.no_push else f"on{f', status {status_name}' if status_name else ''}"
    print(f"Linked to {label} project {found[0].name!r} at {port.url} (publish comments {push})")
    print("Next: `tik tracker sync ROOT --dry-run` to see what a sync would create.")
    return 0


def run_unlink(args: argparse.Namespace) -> int:
    engine, _project = _open(args)
    try:
        unlink_project(engine, args.tracker)
    except TikError as exc:
        raise _fail(exc) from None
    print(
        f"Unlinked from {tracker_info(args.tracker).label}; subprojects, tasks and categories "
        "keep their links for a later link."
    )
    return 0


def format_sync(result: SyncResult) -> str:
    plan = result.plan
    label = plan.label
    head = "Would change" if result.dry_run else "Changed"
    lines = [f"{label} project {plan.link.project_name!r} ({plan.link.url})"]
    if not plan.changes:
        lines.append("Nothing to change: TM5 already matches.")
    else:
        counts = plan.counts()
        lines.append(
            f"{head}: {counts['create']} new, {counts['link']} linked, {counts['update']} updated"
        )
        for change in plan.changes:
            lines.append(
                f"  {_OPS.get(change.op, '?')} {change.kind:<10} {change.path}  ({change.detail})"
            )
    if plan.findings:
        lines.append(f"Left alone ({len(plan.findings)}):")
        for finding in plan.findings:
            lines.append(f"  ! {finding.path}: {finding.message}")
    if result.failed:
        lines.append(f"Failed ({len(result.failed)}):")
        for finding in result.failed:
            lines.append(f"  x {finding.path}: {finding.message}")
    if result.dry_run and plan.changes:
        lines.append("Dry run: nothing was written. Run without --dry-run to apply.")
    return "\n".join(lines)


def run_sync(args: argparse.Namespace) -> int:
    engine, _project = _open(args)
    try:
        link = require_link(engine, args.tracker)
        port = open_tracker(link.tracker, link.url)
        sync = Sync(engine, port, link)
        plan = sync.plan()
        result = SyncResult(plan, dry_run=True) if args.dry_run else sync.apply(plan)
    except (TikError, ValueError) as exc:
        raise _fail(exc) from None
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(format_sync(result))
    return 1 if result.failed else 0


def run_status(args: argparse.Namespace) -> int:
    engine, _project = _open(args)
    found = status(engine)
    if args.check:
        for link in found["links"]:
            try:
                user = open_tracker(link["tracker"], link["url"]).connect()
                link["check"] = {"ok": True, "user": user.to_dict()}
            except TrackerError as exc:
                link["check"] = {"ok": False, "error": str(exc)}
    if args.json:
        print(json.dumps(found, indent=2, ensure_ascii=False))
        return 0
    if not found["links"]:
        names = ", ".join(t["label"] for t in found["trackers"])
        print(f"Not linked to a production tracker ({names}). Use `tik tracker link`.")
        print(f"Logins: environment variables or {config_path()}")
        return 0
    failed = False
    for link in found["links"]:
        creds = link["credentials"]
        who = f"{creds['login'] or 'a token'} from {creds['source']}" if creds["found"] else "none"
        linked = link["linked"]
        push = "on" if link["push_on_publish"] else "off"
        if link["push_on_publish"] and link["publish_status"]:
            push += f", sets status {link['publish_status']}"
        print(f"{link['label']}: project {link['project_name']!r} at {link['url']}")
        print(f"  login: {who}")
        print(
            f"  linked: {linked.get('subproject', 0)} subprojects, {linked.get('task', 0)} tasks, "
            f"{linked.get('category', 0)} categories"
        )
        print(f"  publish comments: {push}; waiting to be posted: {link['pending_pushes']}")
        if "check" in link:
            check = link["check"]
            if check["ok"]:
                print(f"  connection: ok, logged in as {check['user']['name']}")
            else:
                failed = True
                print(f"  connection: FAILED: {check['error']}")
    return 1 if failed else 0


def run_push(args: argparse.Namespace) -> int:
    engine, _project = _open(args)
    try:
        require_link(engine, args.tracker)
        if args.publish_version_id:
            outcomes = [
                push_publish_version(
                    engine, args.publish_version_id, args.tracker, dry_run=args.dry_run
                )
            ]
        else:
            outcomes = push_pending(engine, args.tracker, dry_run=args.dry_run)
    except (TikError, ValueError) as exc:
        raise _fail(exc) from None
    if not outcomes:
        print("Nothing waits to be posted.")
    for outcome in outcomes:
        print(f"{outcome.publish_version_id}: {outcome.state}: {outcome.message}")
    return 1 if any(o.state == "pending" for o in outcomes) else 0
