"""``tik tracker``: link a project to a production tracker (Kitsu, ftrack or Flow), sync it,
post publishes.

    tik tracker login --url https://kitsu.example.com --login arda@example.com
    tik tracker login --tracker ftrack --url https://studio.ftrackapp.com --login arda
                                             # asks for the API key (or --token-stdin)
    tik tracker login --tracker flow --url https://studio.shotgrid.autodesk.com \
        --login tik_pipeline --token-stdin   # a script name and its key
    tik tracker login --tracker flow --url https://studio.shotgrid.autodesk.com --web
                                             # SSO / Autodesk Identity: approve in a browser
    tik tracker logout --url https://kitsu.example.com
    tik tracker projects --url https://kitsu.example.com
    tik tracker link ROOT --url https://kitsu.example.com --project "Sintel Shorts"
    tik tracker sync ROOT --dry-run          # what would be created, linked or renamed
    tik tracker sync ROOT                    # do it
    tik tracker status ROOT [--check]
    tik tracker push ROOT [PUBLISH_VERSION_ID] [--dry-run]
    tik tracker unlink ROOT

``--tracker`` is ``kitsu`` by default for ``login``, ``projects`` and ``link``; the other
actions use the tracker the project is linked to.

Logins never go into the project: ``login`` keeps the session it opens (never the
password) in the OS secret store, noted in the user's ``trackers.json`` (TM5-146), and
``TIK_<TRACKER>_LOGIN``/``TIK_<TRACKER>_PASSWORD`` or ``TIK_<TRACKER>_TOKEN`` override it
(ftrack: ``TIK_FTRACK_API_USER``/``TIK_FTRACK_API_KEY``; Flow:
``TIK_FLOW_SCRIPT_NAME``/``TIK_FLOW_SCRIPT_KEY``; see ``tik_manager5.trackers.credentials``). Sync
creates subprojects, tasks and categories the way TM4's tracker sync lays them out and never
deletes anything (docs/decisions/0005, 0008).
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys

from tik_manager5.commands._common import CommandError, add_project_arguments
from tik_manager5.commands.create import _open
from tik_manager5.core.errors import TikError
from tik_manager5.trackers import (
    TRACKERS,
    TrackerError,
    link_project,
    linked_tracker,
    open_tracker,
    pick_status,
    require_link,
    sign_in,
    sign_out,
    status,
    tracker_info,
    unlink_project,
)
from tik_manager5.trackers.credentials import Credentials, config_path
from tik_manager5.trackers.push import push_pending, push_publish_version
from tik_manager5.trackers.secret_store import default_store
from tik_manager5.trackers.sync import Sync, SyncResult

_OPS = {"create": "+", "link": "=", "update": "~", "define": "*"}


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "tracker",
        help="link to a production tracker (Kitsu, ftrack, Flow), sync it, post publishes",
        description="Production trackers: link this project to a Kitsu, ftrack or Flow "
        "Production Tracking project, pull its assets, sequences, shots and tasks into "
        "subprojects, tasks and categories, and post a comment when something is published.",
    )
    actions = parser.add_subparsers(dest="action", metavar="<action>", required=True)

    def tracker_arg(p: argparse.ArgumentParser, linked: bool = False) -> None:
        if linked:
            p.add_argument(
                "--tracker",
                default=None,
                choices=sorted(TRACKERS),
                help="default: the one the project is linked to",
            )
        else:
            p.add_argument(
                "--tracker", default="kitsu", choices=sorted(TRACKERS), help="default: kitsu"
            )

    def user_arg(p: argparse.ArgumentParser) -> None:
        p.add_argument("--user", help="principal id to act as (default: $TIK_USER or login)")

    login = actions.add_parser("login", help="check a login and remember it for this user")
    tracker_arg(login)
    login.add_argument("--url", required=True, help="e.g. https://kitsu.example.com")
    login.add_argument(
        "--login",
        help="email or login; ftrack: the API user; Flow: a login or a script name "
        "(asked when missing)",
    )
    login.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    login.add_argument(
        "--token-stdin",
        action="store_true",
        help="read an API token or key from stdin (Kitsu: a bot token; ftrack: the API key; "
        "Flow: the script's key)",
    )
    login.add_argument(
        "--web",
        action="store_true",
        help="Flow: sign in in your browser (SSO, Autodesk Identity) instead of a password",
    )
    login.add_argument("--no-remember", action="store_true", help="only check it; save nothing")
    login.set_defaults(func=run_login)

    logout = actions.add_parser("logout", help="forget this user's session for a server")
    tracker_arg(logout)
    logout.add_argument("--url", required=True, help="e.g. https://kitsu.example.com")
    logout.set_defaults(func=run_logout)

    projects = actions.add_parser("projects", help="list the tracker's projects")
    tracker_arg(projects)
    projects.add_argument("--url", required=True)
    projects.add_argument("--json", action="store_true", help="print JSON")
    projects.add_argument("--all", action="store_true", help="also list closed projects")
    projects.set_defaults(func=run_projects)

    new = actions.add_parser(
        "new-project",
        help="make a project from a tracker project: named after it, linked and synced",
        description="TM4's create-from-tracker: <projects_folder>/<tracker project name>, "
        "linked to the tracker project and synced, with a category defined for each task "
        "type nothing defines yet.",
    )
    tracker_arg(new)
    new.add_argument("projects_folder", help="the folder the new project folder goes in")
    new.add_argument("--url", required=True, help="e.g. https://kitsu.example.com")
    new.add_argument("--project", required=True, help="the tracker project's name or id")
    new.add_argument("--name", help="the TM5 project's name (default: the tracker project's)")
    new.add_argument(
        "--template",
        metavar="NAME",
        help="also lay out a structure template first (see `tik templates list`)",
    )
    new.add_argument("--status", default="", help="the status a publish moves the task to")
    new.add_argument("--no-push", action="store_true", help="never comment on publishes")
    new.add_argument(
        "--drives-structure",
        action="store_true",
        help="the tracker owns the structure: subprojects and tasks change there only",
    )
    new.add_argument("--json", action="store_true", help="print JSON")
    user_arg(new)
    new.set_defaults(func=run_new_project)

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
    link.add_argument(
        "--drives-structure",
        action="store_true",
        help="the tracker owns the structure: subprojects and tasks change there only",
    )
    user_arg(link)
    link.set_defaults(func=run_link)

    unlink = actions.add_parser("unlink", help="unlink this project (records keep their links)")
    add_project_arguments(unlink)
    tracker_arg(unlink, linked=True)
    user_arg(unlink)
    unlink.set_defaults(func=run_unlink)

    sync = actions.add_parser(
        "sync", help="pull the tracker project into subprojects, tasks and categories"
    )
    add_project_arguments(sync)
    tracker_arg(sync, linked=True)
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
    tracker_arg(push, linked=True)
    push.add_argument("publish_version_id", nargs="?", help="one publish version id")
    push.add_argument("--dry-run", action="store_true", help="only say what would be posted")
    user_arg(push)
    push.set_defaults(func=run_push)


def _fail(exc: Exception) -> CommandError:
    return CommandError(str(exc))


#: What ``login`` asks for: (login prompt, secret prompt, the secret is a key (token)).
_PROMPTS = {
    "kitsu": ("Kitsu login (email): ", "Password: ", False),
    "ftrack": ("ftrack API user: ", "ftrack API key: ", True),
    "flow": ("Flow login or script name: ", "Password: ", False),
}


def run_logout(args: argparse.Namespace) -> int:
    label = tracker_info(args.tracker).label
    if sign_out(args.tracker, args.url):
        print(f"Signed out of {label} at {args.url} on this computer.")
    else:
        print(f"There was no {label} session for {args.url} on this computer.")
    return 0


#: Seconds between checks, and how long a browser sign-in is waited for.
WEB_POLL, WEB_WAIT = 2.0, 300.0


def run_web_login(args: argparse.Namespace) -> int:
    import time
    import webbrowser

    from tik_manager5.trackers.flow import web_login_poll, web_login_start

    if args.tracker != "flow":
        raise CommandError("--web is for Flow sites (SSO, Autodesk Identity)")
    try:
        started = web_login_start(args.url)
        print(f"Approve the sign-in in your browser: {started.browser_url}")
        webbrowser.open(started.browser_url)
        waited = 0.0
        creds = None
        while creds is None:
            creds = web_login_poll(args.url, started.request_id)
            if creds is None:
                if waited >= WEB_WAIT:
                    raise CommandError("Nobody approved the sign-in in time; run it again.")
                time.sleep(WEB_POLL)
                waited += WEB_POLL
        user, _port = sign_in(args.tracker, args.url, creds, remember=not args.no_remember)
    except TrackerError as exc:
        raise _fail(exc) from None
    print(f"Logged in to Flow at {args.url} as {user.name or user.login}")
    if not args.no_remember:
        _say_kept()
    return 0


def _say_kept() -> None:
    """Where the session (or API key) went; never the password (TM5-146)."""
    store = default_store()
    print(f"Kept the session, never the password, in {store.label} ({config_path()})")
    if store.warning:
        print(f"Note: {store.warning}")


def run_login(args: argparse.Namespace) -> int:
    if args.web:
        return run_web_login(args)
    label = tracker_info(args.tracker).label
    ask_login, ask_secret, secret_is_key = _PROMPTS.get(
        args.tracker, (f"{label} login: ", "Password: ", False)
    )
    token = password = ""
    login = args.login or ""
    if args.token_stdin:
        token = sys.stdin.readline().strip()
        if not login and args.tracker != "kitsu":
            raise CommandError(f"{label} needs --login with the key (whose key it is)")
    else:
        if not login:
            login = input(ask_login).strip()
        secret = (
            sys.stdin.readline().rstrip("\n")
            if args.password_stdin
            else getpass.getpass(ask_secret)
        )
        if secret_is_key:
            token = secret
        else:
            password = secret
    creds = Credentials(login, password, token, source="typed in")
    if not creds.usable:
        raise CommandError("give a login and password, or a token")
    try:
        user, _port = sign_in(args.tracker, args.url, creds, remember=not args.no_remember)
    except TrackerError as exc:
        raise _fail(exc) from None
    print(f"Logged in to {label} at {args.url} as {user.name or user.login}")
    if not args.no_remember:
        _say_kept()
    return 0


def run_projects(args: argparse.Namespace) -> int:
    try:
        port = open_tracker(args.tracker, args.url)
        port.connect()
        found = port.projects()
    except TrackerError as exc:
        raise _fail(exc) from None
    shown = found if args.all else [p for p in found if not p.closed]
    if args.json:
        print(json.dumps([p.to_dict() for p in shown], indent=2, ensure_ascii=False))
        return 0
    for project in shown:
        state = f"  ({project.status})" if project.status else ""
        dates = f"  {project.start or '?'} to {project.end or '?'}" if project.start else ""
        print(f"{project.name}{state}{dates}  {project.id}")
    hidden = len(found) - len(shown)
    if hidden:
        print(f"({hidden} closed project{'s' if hidden != 1 else ''} hidden; --all lists them)")
    return 0


def run_new_project(args: argparse.Namespace) -> int:
    import socket
    from pathlib import Path

    from tik_manager5.commands._common import METADATA_DIR, cli_principal
    from tik_manager5.engine import Engine
    from tik_manager5.engine.new_project import check_new_project
    from tik_manager5.engine.templates import apply_template, find_templates
    from tik_manager5.trackers.create import find_project, start_from_tracker

    label = tracker_info(args.tracker).label
    try:
        template = find_templates().get(args.template) if args.template else None
        port = open_tracker(args.tracker, args.url)
        port.connect()
        found = find_project(port, args.project)
        check = check_new_project(args.projects_folder, args.name or found.name)
        if not check.ok:
            raise CommandError(check.problem or "cannot create the project")
        root = Path(check.project_root or "")
        meta = root / METADATA_DIR
        meta.mkdir(parents=True, exist_ok=True)
        engine = Engine.open(
            root, cli_principal(args.user), metadata_root=meta, host=socket.gethostname()
        )
        settings = {}
        if template is not None:
            settings = {"template": {"id": template.id, "name": template.name}}
        project = engine.create_project(check.name, settings)
        if template is not None:
            apply_template(engine, project.id, template)
        result = start_from_tracker(
            engine,
            port,
            found,
            push_on_publish=not args.no_push,
            publish_status=args.status,
            drives_structure=args.drives_structure,
        )
    except (TikError, ValueError) as exc:
        raise _fail(exc) from None
    if args.json:
        out = {"project_root": str(root), "project": project.to_dict(), "sync": result.to_dict()}
        print(json.dumps(out, indent=2, ensure_ascii=False))
    else:
        print(f"Created project {check.name!r} in {root} from {label} project {found.name!r}")
        print(format_sync(result))
    return 1 if result.failed else 0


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
            drives_structure=args.drives_structure,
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
        name = linked_tracker(engine, args.tracker)
        unlink_project(engine, name)
    except TikError as exc:
        raise _fail(exc) from None
    print(
        f"Unlinked from {tracker_info(name).label}; subprojects, tasks and categories "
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
            + (f", {counts['define']} categories defined" if counts["define"] else "")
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
        link = require_link(engine, linked_tracker(engine, args.tracker))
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
        name = linked_tracker(engine, args.tracker)
        require_link(engine, name)
        if args.publish_version_id:
            outcomes = [
                push_publish_version(engine, args.publish_version_id, name, dry_run=args.dry_run)
            ]
        else:
            outcomes = push_pending(engine, name, dry_run=args.dry_run)
    except (TikError, ValueError) as exc:
        raise _fail(exc) from None
    if not outcomes:
        print("Nothing waits to be posted.")
    for outcome in outcomes:
        print(f"{outcome.publish_version_id}: {outcome.state}: {outcome.message}")
    return 1 if any(o.state == "pending" for o in outcomes) else 0
