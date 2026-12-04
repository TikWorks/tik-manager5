"""``run_relay.py``: run a relay, and let projects use it.

On the machine that runs the relay::

    python relay/run_relay.py serve --db relay.sqlite3 --host 0.0.0.0 --port 8765
    python relay/run_relay.py add-project PROJECT_ID_OR_FOLDER --db relay.sqlite3
    python relay/run_relay.py remove-project PROJECT_ID_OR_FOLDER --db relay.sqlite3

Each artist's machine then runs ``tik relay use``. See docs/installing.md, "Running a relay".
"""

from __future__ import annotations

import argparse
import ipaddress
import logging
import sys
from pathlib import Path

from tik_manager5.commands._common import CommandError, cli_principal
from tik_manager5.core.machine import host_name
from tik_manager5.engine import METADATA_DIR, Engine
from tik_manager5.relay import protocol

DEFAULT_DB = "tik-relay.sqlite3"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_relay.py",
        description=(
            "A relay hands out version numbers from one place, so two machines on a sync "
            "folder never both save v006. It never stores files."
        ),
    )
    actions = parser.add_subparsers(dest="action", metavar="<action>", required=True)

    serve = actions.add_parser("serve", help="run a relay")
    serve.add_argument("--db", default=DEFAULT_DB, help=f"its database file (default {DEFAULT_DB})")
    serve.add_argument(
        "--host",
        default=protocol.DEFAULT_HOST,
        help=f"address to listen on (default {protocol.DEFAULT_HOST}: this machine only)",
    )
    serve.add_argument(
        "--port", type=int, default=protocol.DEFAULT_PORT, help="port (default %(default)s)"
    )
    serve.add_argument("--quiet", action="store_true", help="do not log each request")
    serve.set_defaults(func=run_serve)

    add = actions.add_parser("add-project", help="let a project use this relay; prints its secret")
    add.add_argument("project", help="the project id, or the project folder")
    add.add_argument(
        "--db", default=DEFAULT_DB, help=f"the relay's database (default {DEFAULT_DB})"
    )
    add.add_argument("--name", default="", help="a name to recognise it by")
    add.set_defaults(func=run_add_project)

    remove = actions.add_parser(
        "remove-project", help="stop a project using this relay; its numbers are kept"
    )
    remove.add_argument("project", help="the project id, or the project folder")
    remove.add_argument(
        "--db", default=DEFAULT_DB, help=f"the relay's database (default {DEFAULT_DB})"
    )
    remove.set_defaults(func=run_remove_project)
    return parser


# The relay side ---------------------------------------------------------------------
def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def run_serve(args: argparse.Namespace) -> int:
    from tik_relay.server import make_server

    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(message)s",
        stream=sys.stderr,
    )
    try:
        server = make_server(args.db, args.host, args.port)
    except OSError as exc:
        raise CommandError(f"cannot listen on {args.host}:{args.port}: {exc}") from None
    projects = server.db.projects()
    print(f"Tik relay listening on {server.url}", flush=True)
    print(f"Database: {Path(args.db).resolve()} ({len(projects)} projects)", flush=True)
    if not projects:
        print("No projects yet: add one with `run_relay.py add-project`.", flush=True)
    if not _is_loopback(args.host):
        print(
            "Reachable from other machines. Requests need a project's secret, but the "
            "traffic is not encrypted: put HTTPS in front of it before it crosses the internet.",
            flush=True,
        )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.db.close()
    return 0


def _project_id(value: str) -> str:
    """A project id, read from a project folder when ``value`` is one."""
    folder = Path(value)
    if (folder / METADATA_DIR).is_dir():
        engine = Engine.open(folder, cli_principal(), host=host_name())
        projects = engine.index.records("project")
        if not projects:
            raise CommandError(f"{folder} holds no project")
        return projects[0].id
    if folder.exists():
        raise CommandError(f"{folder} is not a tik project folder")
    return value


def run_add_project(args: argparse.Namespace) -> int:
    from tik_relay.server import RelayDb

    project_id = _project_id(args.project)
    db = RelayDb(args.db)
    try:
        secret = db.add_project(project_id, args.name)
    except ValueError as exc:
        raise CommandError(str(exc)) from None
    finally:
        db.close()
    print(f"Project {project_id} can use this relay. Its secret:")
    print(secret)
    print("Give it to the team privately; each machine runs `tik relay use <folder> --secret ...`.")
    return 0


def run_remove_project(args: argparse.Namespace) -> int:
    from tik_relay.server import RelayDb

    project_id = _project_id(args.project)
    db = RelayDb(args.db)
    try:
        removed = db.remove_project(project_id)
    finally:
        db.close()
    if not removed:
        raise CommandError(f"project {project_id} is not on this relay")
    print(f"Project {project_id} can no longer use this relay. Its numbers are kept;")
    print("`add-project` lets it back in with a new secret, continuing them.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except CommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
