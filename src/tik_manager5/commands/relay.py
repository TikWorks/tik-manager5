"""``tik relay``: point a project at a relay.

The relay itself is a separate, proprietary program in the repository's ``relay/`` folder
(``python relay/run_relay.py serve``); see docs/decisions/0001 and 0004.

On each artist's machine::

    tik relay use ROOT --url http://relay.example:8765 --secret <secret>   # once per project
    tik relay use ROOT --secret <secret>          # teammates: the address is in the project
    tik relay status ROOT
    tik relay offline ROOT on|off                  # when the relay is down and work must go on
    tik relay disable ROOT                         # back to claim files alone, for everyone

See docs/decisions/0004-relay.md and docs/installing.md, "Running a relay".
"""

from __future__ import annotations

import argparse
import json
import socket
from pathlib import Path

from tik_manager5.commands._common import (
    CommandError,
    add_project_arguments,
    cli_principal,
    metadata_root,
)
from tik_manager5.core.errors import TikError
from tik_manager5.core.records import Record
from tik_manager5.engine import Engine
from tik_manager5.relay.client import check_url
from tik_manager5.relay.local import LocalRelaySettings


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "relay",
        help="hand out version numbers from one place (sync-folder teams)",
        description=(
            "A relay hands out version numbers from one place, so two machines on a sync "
            "folder never both save v006. It never stores files."
        ),
    )
    actions = parser.add_subparsers(dest="action", metavar="<action>", required=True)

    use = actions.add_parser("use", help="claim this project's numbers through a relay")
    add_project_arguments(use)
    use.add_argument("--url", help="the relay's address, e.g. http://relay.example:8765")
    secret = use.add_mutually_exclusive_group()
    secret.add_argument("--secret", help="the project's secret (from `run_relay.py add-project`)")
    secret.add_argument("--secret-file", metavar="PATH", help="read the secret from a file")
    use.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    use.set_defaults(func=run_use)

    disable = actions.add_parser("disable", help="stop using a relay (for everyone)")
    add_project_arguments(disable)
    disable.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    disable.set_defaults(func=run_disable)

    status = actions.add_parser("status", help="does the project use a relay, is it reachable")
    add_project_arguments(status)
    status.add_argument("--json", action="store_true", help="print JSON instead of text")
    status.set_defaults(func=run_status)

    offline = actions.add_parser(
        "offline", help="claim without the relay on this machine (it is down)"
    )
    add_project_arguments(offline)
    offline.add_argument("mode", choices=("on", "off"))
    offline.set_defaults(func=run_offline)


# The project side -------------------------------------------------------------------
def _open(args: argparse.Namespace) -> tuple[Engine, Record]:
    meta = metadata_root(args)
    if not meta.is_dir():
        raise CommandError(f"{meta} does not exist; is {args.project_root} a tik project?")
    engine = Engine.open(
        args.project_root,
        cli_principal(getattr(args, "user", None)),
        metadata_root=meta,
        host=socket.gethostname(),
    )
    projects = engine.index.records("project")
    if not projects:
        raise CommandError(f"{meta} holds no project; run `tik init` first")
    return engine, projects[0]


def _print_status(engine: Engine, project: Record) -> int:
    status = engine.relay_status(project.id)
    if status.state == "off":
        print("This project claims version numbers with claim files (no relay).")
        return 0
    print(f"Relay:  {status.url}")
    print(f"State:  {status.state}")
    if status.message:
        print(status.message)
    return 0 if status.state in ("connected", "offline") else 1


def run_use(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    secret = args.secret
    if args.secret_file:
        try:
            secret = Path(args.secret_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise CommandError(f"cannot read {args.secret_file}: {exc}") from None
    current = engine.relay_url(project.id)
    url = current
    if args.url:
        try:
            url = check_url(args.url)
        except ValueError as exc:
            raise CommandError(str(exc)) from None
    if url is None:
        raise CommandError("this project has no relay yet: give its address with --url")
    if secret:
        path = LocalRelaySettings().set_secret(project.id, secret)
        print(f"Saved the secret for this machine in {path}")
    if url != current:
        try:
            engine.set_relay(project.id, url)
        except (TikError, ValueError) as exc:
            raise CommandError(str(exc)) from None
        print(f"Project {project.body.get('name', '')!r} now claims version numbers through {url}")
    _print_status(engine, project)
    return 0  # the settings are saved; `tik relay status` exits 1 while the relay is not usable


def run_disable(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    if engine.relay_url(project.id) is None:
        print("This project does not use a relay.")
        return 0
    engine.set_relay(project.id, None)
    print("This project claims version numbers with claim files again (no relay).")
    return 0


def run_status(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    if args.json:
        status = engine.relay_status(project.id)
        print(json.dumps(status.to_dict(), indent=2, sort_keys=True))
        return 0
    return _print_status(engine, project)


def run_offline(args: argparse.Namespace) -> int:
    engine, project = _open(args)
    on = args.mode == "on"
    LocalRelaySettings().set_offline(project.id, on)
    if on:
        print(
            "Offline mode is on for this machine: numbers are claimed without the relay. Two "
            "machines may now take the same number; turn it off as soon as the relay is back."
        )
    else:
        print("Offline mode is off: numbers come from the relay again.")
    _print_status(engine, project)
    return 0
