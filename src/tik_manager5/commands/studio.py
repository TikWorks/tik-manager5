"""``tik studio``: the studio's identity (decision 0013).

- ``tik studio init PATH --name NAME``: make a folder a studio, on purpose, with a new
  random uid (or give a studio from before uids its uid).
- ``tik studio show [PATH]``: the studio's uid, name and state; without PATH, the user's
  studio folder.
- ``tik studio show --project ROOT``: which studio a project uses, and why.
- ``tik studio locate ROOT FOLDER``: where the studio of a project bound to an unknown
  studio is mounted here (it must have the binding's uid).
- ``tik studio known``: the studios this machine knows.
- ``tik studio rename PATH NAME``: rename it (its uid never changes).
- ``tik studio recover-owner PATH --principal ID --reason TEXT``: an owner again when every
  owner is gone; recorded, with a banner until another owner acknowledges it.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from tik_manager5.commands._common import CommandError, cli_principal
from tik_manager5.core.errors import TikError
from tik_manager5.engine import METADATA_DIR
from tik_manager5.engine.identity import host_name
from tik_manager5.engine.settings import Studio, short_uid, studio_folder
from tik_manager5.engine.studios import KnownStudios


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "studio",
        help="make, show and rename a studio",
        description="A studio folder holds the settings, templates, people and roles every "
        "project of the studio shares (TM4's commons). Studios are made only on purpose.",
    )
    sub = parser.add_subparsers(dest="studio_command", metavar="<subcommand>", required=True)

    init = sub.add_parser("init", help="make a folder a studio")
    init.add_argument("folder", help="the studio folder (it must exist)")
    init.add_argument("--name", required=True, help="the studio's name, such as 'Studio X'")
    init.add_argument("--user", help=argparse.SUPPRESS)
    init.set_defaults(func=run_init)

    show = sub.add_parser("show", help="the studio's uid, name and state")
    show.add_argument("folder", nargs="?", help="a studio folder (default: yours)")
    show.add_argument(
        "--project", metavar="ROOT", help="the studio that applies to this project, and why"
    )
    show.add_argument("--json", action="store_true", help="print JSON")
    show.add_argument("--user", help=argparse.SUPPRESS)
    show.set_defaults(func=run_show)

    locate = sub.add_parser(
        "locate", help="tell a project bound to an unknown studio where that studio is"
    )
    locate.add_argument("project_root", help="the project folder")
    locate.add_argument("folder", help="where its studio is mounted on this machine")
    locate.add_argument("--user", help=argparse.SUPPRESS)
    locate.set_defaults(func=run_locate)

    known = sub.add_parser("known", help="the studios this machine knows")
    known.set_defaults(func=run_known)

    recover = sub.add_parser(
        "recover-owner",
        help="make someone owner when every owner is gone (recorded, with a banner)",
        description="The deliberate backdoor: it needs only write access to the studio "
        "folder, records who ran it and why, and shows a red banner until another owner "
        "runs 'tik access acknowledge'.",
    )
    recover.add_argument("folder", help="the studio folder")
    recover.add_argument("--principal", required=True, help="the person: an id, name or login")
    recover.add_argument("--reason", required=True, help="why")
    recover.set_defaults(func=run_recover_owner)

    rename = sub.add_parser("rename", help="rename the studio")
    rename.add_argument("folder", help="the studio folder")
    rename.add_argument("name", help="the new name")
    rename.add_argument("--user", help=argparse.SUPPRESS)
    rename.set_defaults(func=run_rename)


def _studio(folder: str | None, user: str | None = None) -> Studio:
    chosen = folder or studio_folder()
    if chosen is None:
        raise CommandError("no studio folder: give one, or set yours in the hub's Settings")
    return Studio(chosen, cli_principal(user), host=host_name(), max_age=0)


def _print_status(status: dict, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(status, indent=2, sort_keys=True))
        return
    print(f"Folder:   {status['folder']}")
    if status["exists"]:
        print(f"Studio:   {status['name']} ({status['short_uid']})")
        print(f"Uid:      {status['uid'] or 'none yet (it gets one on the next change)'}")
    elif status["damaged"]:
        print("Studio:   damaged: a studio store without its studio record")
    elif not status["reachable"]:
        print("Studio:   the folder cannot be reached")
    else:
        print("Studio:   not a studio yet (tik studio init FOLDER --name NAME)")
    print(f"Writable: {'yes' if status['writable'] else 'no, read-only for you'}")


def run_init(args: argparse.Namespace) -> int:
    try:
        studio = Studio.init(args.folder, args.name, cli_principal(args.user), host=host_name())
        KnownStudios.load().remember(studio)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    _print_status(studio.status())
    return 0


def run_show(args: argparse.Namespace) -> int:
    if args.project:
        choice = _engine(args.project, args.user).studio_choice()
        status = choice.studio.status() if choice.studio is not None else None
        if args.json:
            print(json.dumps({"studio": status, "choice": choice.to_dict()}, indent=2))
            return 0
        if status is not None:
            _print_status(status)
        print(f"Why:      {choice.text()}")
        return 0
    _print_status(_studio(args.folder, args.user).status(), args.json)
    return 0


def _engine(project_root: str, user: str | None):
    from tik_manager5.engine import Engine

    root = Path(project_root)
    if not (root / METADATA_DIR).is_dir():
        raise CommandError(f"{root} is not a tik project")
    return Engine.open(root, cli_principal(user), host=host_name())


def run_locate(args: argparse.Namespace) -> int:
    engine = _engine(args.project_root, args.user)
    try:
        studio = engine.locate_studio(args.folder)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print(f"Located {studio.name} ({studio.status()['short_uid']}) at {studio.folder}")
    return 0


def run_known(args: argparse.Namespace) -> int:
    entries = KnownStudios.load().entries
    if not entries:
        print("No known studios yet.")
    for entry in entries:
        print(f"{entry.name} ({short_uid(entry.uid)})  {entry.folder() or '-'}  {entry.last_seen}")
    return 0


def run_rename(args: argparse.Namespace) -> int:
    studio = _studio(args.folder, args.user)
    try:
        studio.rename(args.name)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    _print_status(studio.status())
    return 0


def run_recover_owner(args: argparse.Namespace) -> int:
    from tik_manager5.engine.grants import Grants
    from tik_manager5.engine.identity import login_principal, os_login
    from tik_manager5.engine.people import People

    studio = Studio(args.folder, login_principal(), host=host_name(), max_age=0)
    if studio.record() is None:
        raise CommandError(f"{args.folder} is not a studio")
    people = People(studio)
    person = people.find(args.principal) or people.lookup(args.principal)
    if person is None:
        raise CommandError(f"no person {args.principal!r} in {studio.name}")
    try:
        grant = Grants(studio).recover_owner(
            person.id, args.reason, login=os_login(), host=host_name()
        )
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print(f"{person.name} is an owner of {studio.name} again (grant {grant.id}).")
    print("A banner shows until another owner runs: tik access acknowledge " + grant.id)
    return 0
