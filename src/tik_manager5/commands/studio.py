"""``tik studio``: the studio's identity (decision 0013).

- ``tik studio init PATH --name NAME``: make a folder a studio, on purpose, with a new
  random uid (or give a studio from before uids its uid).
- ``tik studio show [PATH]``: the studio's uid, name and state; without PATH, the user's
  studio folder.
- ``tik studio rename PATH NAME``: rename it (its uid never changes).
"""

from __future__ import annotations

import argparse
import json
import socket

from tik_manager5.commands._common import CommandError, cli_principal
from tik_manager5.core.errors import TikError
from tik_manager5.engine.settings import Studio, studio_folder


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
    show.add_argument("--json", action="store_true", help="print JSON")
    show.add_argument("--user", help=argparse.SUPPRESS)
    show.set_defaults(func=run_show)

    rename = sub.add_parser("rename", help="rename the studio")
    rename.add_argument("folder", help="the studio folder")
    rename.add_argument("name", help="the new name")
    rename.add_argument("--user", help=argparse.SUPPRESS)
    rename.set_defaults(func=run_rename)


def _studio(folder: str | None, user: str | None = None) -> Studio:
    chosen = folder or studio_folder()
    if chosen is None:
        raise CommandError("no studio folder: give one, or set yours in the hub's Settings")
    return Studio(chosen, cli_principal(user), host=socket.gethostname(), max_age=0)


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
        studio = Studio.init(
            args.folder, args.name, cli_principal(args.user), host=socket.gethostname()
        )
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    _print_status(studio.status())
    return 0


def run_show(args: argparse.Namespace) -> int:
    _print_status(_studio(args.folder, args.user).status(), args.json)
    return 0


def run_rename(args: argparse.Namespace) -> int:
    studio = _studio(args.folder, args.user)
    try:
        studio.rename(args.name)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    _print_status(studio.status())
    return 0
