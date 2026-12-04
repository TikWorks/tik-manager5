"""``run_gateway.py``: run a gateway, and manage the seats it serves.

On the machine that runs the gateway (it needs the project folder, like any studio
machine)::

    python gateway/run_gateway.py add-project D:/Projects/Show --url https://gw.example.com
    python gateway/run_gateway.py serve --host 0.0.0.0 --port 8770 --tls-cert c.pem --tls-key k.pem
    python gateway/run_gateway.py invite D:/Projects/Show --task Shots/SH010/anim --name "Jane Doe"
    python gateway/run_gateway.py list-seats
    python gateway/run_gateway.py revoke <seat id> --reason "job done"
    python gateway/run_gateway.py rotate-key D:/Projects/Show
    python gateway/run_gateway.py audit export --out audit.jsonl

Each freelancer then runs ``tik seat join <invitation>``. See docs/installing.md, "Running a
gateway", and docs/decisions/0007-gateway-and-external-seats.md.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import logging
import sys
from pathlib import Path

from tik_gateway.db import GatewayDb, ProjectRow
from tik_manager5.commands._common import CommandError, cli_principal
from tik_manager5.core.errors import TikError
from tik_manager5.core.ids import is_id
from tik_manager5.core.iters import zip_equal
from tik_manager5.core.machine import host_name
from tik_manager5.core.records import Record
from tik_manager5.engine import METADATA_DIR, Engine
from tik_manager5.engine.auth import live_assignments
from tik_manager5.seats import protocol

DEFAULT_DB = "tik-gateway.sqlite3"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_gateway.py",
        description=(
            "A gateway serves a project to external seats (freelancers) who never mount the "
            "share: each sees only the tasks they are assigned, and their publishes arrive in "
            "the studio's inbox."
        ),
    )
    actions = parser.add_subparsers(dest="action", metavar="<action>", required=True)

    def db_arg(p: argparse.ArgumentParser) -> None:
        p.add_argument("--db", default=DEFAULT_DB, help=f"the gateway's database ({DEFAULT_DB})")

    serve = actions.add_parser("serve", help="run the gateway")
    db_arg(serve)
    serve.add_argument(
        "--host",
        default=protocol.DEFAULT_HOST,
        help=f"address to listen on (default {protocol.DEFAULT_HOST}: this machine only)",
    )
    serve.add_argument("--port", type=int, default=protocol.DEFAULT_PORT, help="port (%(default)s)")
    serve.add_argument("--data-dir", help="where uploads are staged (default <db>-data)")
    serve.add_argument("--tls-cert", help="serve HTTPS with this certificate (PEM)")
    serve.add_argument("--tls-key", help="the certificate's private key (PEM)")
    serve.add_argument(
        "--access-minutes", type=float, default=15, help="access token lifetime (%(default)s)"
    )
    serve.add_argument("--quiet", action="store_true", help="do not log each request")
    serve.set_defaults(func=run_serve)

    add = actions.add_parser("add-project", help="serve a project folder through this gateway")
    add.add_argument("project_root", help="the project folder")
    add.add_argument("--metadata-root", help=f"when it is not <project_root>/{METADATA_DIR}")
    add.add_argument("--name", default="", help="a name to recognise it by")
    add.add_argument(
        "--url", default="", help="the address seats reach this gateway at (for invitations)"
    )
    db_arg(add)
    add.set_defaults(func=run_add_project)

    invite = actions.add_parser("invite", help="make an external seat and print its invitation")
    invite.add_argument("project", help="the project folder or id")
    invite.add_argument(
        "--task", action="append", required=True, metavar="PATH", help="e.g. Shots/SH010/anim"
    )
    invite.add_argument("--name", required=True, help="the freelancer's name")
    invite.add_argument("--email", default="", help="their email, for the record")
    invite.add_argument(
        "--input",
        action="append",
        default=[],
        metavar="ID",
        help="a publish or publish version outside the task they may use (repeatable)",
    )
    invite.add_argument("--days", type=float, default=7, help="the invitation lasts (%(default)s)")
    invite.add_argument("--url", help="the gateway's address, if not the project's --url")
    invite.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    db_arg(invite)
    invite.set_defaults(func=run_invite)

    revoke = actions.add_parser("revoke", help="end a seat: its tokens stop working at once")
    revoke.add_argument("seat", help="the seat id (see list-seats)")
    revoke.add_argument("--reason", default="", help="why, for the record")
    revoke.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    db_arg(revoke)
    revoke.set_defaults(func=run_revoke)

    rotate = actions.add_parser(
        "rotate-key", help="a new token key: every access token of a project stops working at once"
    )
    rotate.add_argument("project", help="the project folder or id")
    db_arg(rotate)
    rotate.set_defaults(func=run_rotate_key)

    seats = actions.add_parser("list-seats", help="the seats and their tasks")
    seats.add_argument("project", nargs="?", help="only this project (folder or id)")
    seats.add_argument("--json", action="store_true", help="print JSON")
    db_arg(seats)
    seats.set_defaults(func=run_list_seats)

    audit = actions.add_parser("audit", help="the audit log")
    audit_actions = audit.add_subparsers(dest="audit_action", metavar="<action>", required=True)
    export = audit_actions.add_parser("export", help="write the audit log as JSON lines")
    export.add_argument("--project", help="only this project (folder or id)")
    export.add_argument("--seat", help="only this seat")
    export.add_argument("--after", type=int, default=0, help="only rows after this sequence")
    export.add_argument("--out", help="write to this file (default: standard output)")
    db_arg(export)
    export.set_defaults(func=run_audit_export)
    return parser


# Helpers ------------------------------------------------------------------------------------
def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _project_row(db: GatewayDb, value: str) -> ProjectRow:
    row = db.project(value)
    if row is not None:
        return row
    try:
        folder = str(Path(value).resolve())
    except OSError:
        folder = value
    for row in db.projects():
        if str(Path(row.root).resolve()) == folder:
            return row
    raise CommandError(f"this gateway does not serve {value!r}; run add-project first")


def _engine(row: ProjectRow, user: str | None) -> tuple[Engine, Record]:
    engine = Engine.open(
        row.root, cli_principal(user), metadata_root=row.metadata_root, host=host_name()
    )
    project = engine.index.find(row.project_id)
    if project is None or project.kind != "project":
        raise CommandError(f"{row.root} no longer holds project {row.project_id}")
    return engine, project


def _task(engine: Engine, project: Record, value: str) -> Record:
    from tik_manager5.commands.edit import _find

    if is_id(value):
        record = engine.index.find(value)
        if record is None:
            raise CommandError(f"no record {value}")
    else:
        record = _find(engine, project, value, want_deleted=False)
    if record.kind != "task":
        raise CommandError(f"{value!r} is a {record.kind}; give a task")
    if engine.is_deleted(record.id):
        raise CommandError(f"the task {value!r} is deleted")
    return record


def _path(engine: Engine, record: Record) -> str:
    labels = [engine.index.label(r.id) for r in engine.index.ancestors(record.id)][:-1]
    return "/".join([*reversed(labels), engine.index.label(record.id)])


# Actions ------------------------------------------------------------------------------------
def run_serve(args: argparse.Namespace) -> int:
    from tik_gateway.server import make_server, tls_context
    from tik_gateway.service import Settings

    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(message)s",
        stream=sys.stderr,
    )
    if bool(args.tls_cert) != bool(args.tls_key):
        raise CommandError("give both --tls-cert and --tls-key")
    try:
        tls = tls_context(args.tls_cert, args.tls_key) if args.tls_cert else None
    except (OSError, ValueError) as exc:
        raise CommandError(f"cannot load the certificate: {exc}") from None
    settings = Settings(access_lifetime=max(60.0, args.access_minutes * 60))
    try:
        server = make_server(
            args.db, args.host, args.port, data_dir=args.data_dir, settings=settings, tls=tls
        )
    except OSError as exc:
        raise CommandError(f"cannot listen on {args.host}:{args.port}: {exc}") from None
    projects = server.db.projects()
    print(f"Tik gateway listening on {server.url}", flush=True)
    print(f"Database: {Path(args.db).resolve()} ({len(projects)} projects)", flush=True)
    if not projects:
        print("No projects yet: add one with `run_gateway.py add-project`.", flush=True)
    if not _is_loopback(args.host) and tls is None:
        print(
            "Reachable from other machines without HTTPS: give --tls-cert/--tls-key or put an "
            "HTTPS reverse proxy in front before it crosses the internet.",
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


def run_add_project(args: argparse.Namespace) -> int:
    root = Path(args.project_root).resolve()
    meta = Path(args.metadata_root).resolve() if args.metadata_root else root / METADATA_DIR
    if not meta.is_dir():
        raise CommandError(f"{meta} does not exist; is {root} a tik project?")
    engine = Engine.open(root, cli_principal(), metadata_root=meta, host=host_name())
    projects = engine.index.records("project")
    if not projects:
        raise CommandError(f"{root} holds no project")
    project = projects[0]
    url = ""
    if args.url:
        try:
            url = protocol.check_url(args.url)
        except ValueError as exc:
            raise CommandError(str(exc)) from None
    db = GatewayDb(args.db)
    try:
        db.add_project(project.id, str(root), str(meta), args.name or project.body["name"], url)
    finally:
        db.close()
    print(f"The gateway serves project {project.body.get('name')!r} ({project.id}) from {root}")
    return 0


def run_invite(args: argparse.Namespace) -> int:
    db = GatewayDb(args.db)
    try:
        row = _project_row(db, args.project)
        url = (
            args.url or row.public_url or f"http://{protocol.DEFAULT_HOST}:{protocol.DEFAULT_PORT}"
        )
        try:
            url = protocol.check_url(url)
        except ValueError as exc:
            raise CommandError(str(exc)) from None
        engine, project = _engine(row, args.user)
        tasks = [_task(engine, project, value) for value in args.task]
        try:
            principal = engine.create_principal(project.id, args.name, "external", args.email)
            assignments = [
                engine.create_assignment(task.id, principal.id, inputs=args.input) for task in tasks
            ]
        except (TikError, ValueError) as exc:
            raise CommandError(str(exc)) from None
        db.add_seat(principal.id, project.id, args.name, args.email, engine.principal.id)
        token = db.create_invitation(principal.id, args.days * 24 * 3600)
    finally:
        db.close()
    print(f"Seat {principal.id} for {args.name}, assigned to:")
    for task, assignment in zip_equal(tasks, assignments):
        print(f"  {_path(engine, task)}  (assignment {assignment.id})")
    print(f"Invitation (one use, {args.days:g} days); send it to them privately:")
    print(protocol.encode_invitation(url, token))
    print("They run: tik seat join <invitation>")
    return 0


def run_revoke(args: argparse.Namespace) -> int:
    db = GatewayDb(args.db)
    try:
        seat = db.seat(args.seat)
        if seat is None:
            raise CommandError(f"no seat {args.seat!r}")
        user = cli_principal(args.user)
        changed = db.revoke_seat(seat.seat_id, user.id, args.reason)
        row = db.project(seat.project_id)
    finally:
        db.close()
    ended = 0
    if row is not None:
        engine, _project = _engine(row, args.user)
        for assignment in live_assignments(engine.index, seat.seat_id):
            engine.end_assignment(assignment.id)
            ended += 1
    word = "Revoked" if changed else "Already revoked:"
    print(f"{word} seat {seat.seat_id} ({seat.name}); {ended} assignment(s) ended.")
    return 0


def run_rotate_key(args: argparse.Namespace) -> int:
    db = GatewayDb(args.db)
    try:
        row = _project_row(db, args.project)
        db.rotate_key(row.project_id)
    finally:
        db.close()
    print(
        f"Rotated the token key of {row.name!r} ({row.project_id}): every access token of it "
        "is refused now. Seats that are not revoked get a new one with their refresh token."
    )
    return 0


def run_list_seats(args: argparse.Namespace) -> int:
    db = GatewayDb(args.db)
    try:
        project_id = _project_row(db, args.project).project_id if args.project else None
        seats = db.seats(project_id)
        rows = {r.project_id: r for r in db.projects()}
    finally:
        db.close()
    engines: dict[str, Engine] = {}
    out = []
    for seat in seats:
        entry = seat.to_dict()
        entry["tasks"] = []
        row = rows.get(seat.project_id)
        if row is not None:
            if row.project_id not in engines:
                engines[row.project_id] = _engine(row, None)[0]
            engine = engines[row.project_id]
            for assignment in live_assignments(engine.index, seat.seat_id):
                task = engine.index.get(assignment.parent_id or "")
                entry["tasks"].append(_path(engine, task))
        out.append(entry)
    if args.json:
        print(json.dumps({"seats": out}, indent=2, sort_keys=True))
        return 0
    if not out:
        print("No seats.")
        return 0
    for entry in out:
        state = f"revoked {entry['revoked_at']}" if entry["revoked_at"] else "active"
        tasks = ", ".join(entry["tasks"]) or "no tasks"
        print(f"{entry['seat_id']}  {entry['name']}  {state}  {tasks}")
    return 0


def run_audit_export(args: argparse.Namespace) -> int:
    db = GatewayDb(args.db)
    try:
        project_id = _project_row(db, args.project).project_id if args.project else None
        filters = {"project_id": project_id, "seat_id": args.seat, "after": args.after}
        if args.out:
            with open(args.out, "w", encoding="utf-8") as handle:
                count = db.export_audit(handle, **filters)
            print(f"Wrote {count} audit rows to {args.out}", file=sys.stderr)
        else:
            db.export_audit(sys.stdout, **filters)
    finally:
        db.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except CommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
