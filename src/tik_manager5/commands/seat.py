"""``tik seat``: work on a studio's project as an external seat (a freelancer), through the
studio's gateway. Nothing is mounted: the seat sees only the tasks it is assigned, and its
publishes go to the studio's inbox.

On the freelancer's machine::

    tik seat join <invitation> [--sandbox DIR]     # once; the studio sends the invitation
    tik seat status                                # tasks, inputs, submissions and their states
    tik seat pull                                  # inputs and the task's files
    tik seat save Shots/SH010/anim/Animation scene.blend --work main --dcc blender
    tik seat submit <work version id> --element cache=shot.abc --entry cache
    tik seat leave                                 # forget its login here; its files stay

The gateway is a separate program (``python gateway/run_gateway.py``); see
docs/decisions/0007-gateway-and-external-seats.md and docs/source/studio_guide/gateway.md.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from tik_manager5.commands._common import CommandError
from tik_manager5.core.errors import TikError
from tik_manager5.core.ids import is_id
from tik_manager5.engine.naming import construct_work_name
from tik_manager5.seats import (
    GatewayClient,
    Sandbox,
    SeatError,
    SeatProfile,
    SeatProfiles,
    decode_invitation,
)
from tik_manager5.seats.local import alias_for


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "seat",
        help="work on a studio's project as an external seat (freelancer)",
        description="Work on a studio's project through its gateway, as an external seat.",
    )
    actions = parser.add_subparsers(dest="action", metavar="<action>", required=True)

    join = actions.add_parser("join", help="join a seat with the studio's invitation")
    join.add_argument("invitation", help="the invitation (tik-invite:...)")
    join.add_argument(
        "--sandbox", help="the local folder for its files (default ~/TikSeats/<name>)"
    )
    join.add_argument("--alias", help="a short name for this seat (default: from the project)")
    join.add_argument("--url", help="reach the gateway at this address instead")
    join.add_argument("--cafile", help="trust this certificate authority (a self-signed gateway)")
    join.set_defaults(func=run_join)

    status = actions.add_parser("status", help="the seat's tasks, inputs and submissions")
    _seat_argument(status)
    status.add_argument("--json", action="store_true", help="print JSON")
    status.set_defaults(func=run_status)

    pull = actions.add_parser("pull", help="fetch the seat's records and files into the sandbox")
    _seat_argument(pull)
    pull.add_argument("--json", action="store_true", help="print JSON")
    pull.set_defaults(func=run_pull)

    save = actions.add_parser("save", help="save a file as the next work version of a work")
    _seat_argument(save)
    save.add_argument("where", help="a work id, or a category path (Shots/SH010/anim/Animation)")
    save.add_argument("file", help="the scene file")
    save.add_argument("--work", default="", help="the work's name, with a category path")
    save.add_argument("--dcc", help="the work's DCC when it is new (maya, blender, ...)")
    save.add_argument("--notes", default="", help="notes for the work version")
    save.add_argument(
        "--input", action="append", default=[], metavar="ID", help="a publish version it uses"
    )
    save.add_argument("--json", action="store_true", help="print the record as JSON")
    save.set_defaults(func=run_save)

    submit = actions.add_parser("submit", help="send a publish of a work version to the studio")
    _seat_argument(submit)
    submit.add_argument("work_version", help="the work version id")
    submit.add_argument(
        "--element",
        action="append",
        required=True,
        metavar="ROLE=FILE",
        help="one published file and its role (repeatable)",
    )
    submit.add_argument("--entry", help="the role of the entry point (default: the first)")
    submit.add_argument("--notes", default="", help="notes for the studio")
    submit.add_argument(
        "--input", action="append", default=None, metavar="ID", help="a publish version it uses"
    )
    submit.add_argument("--json", action="store_true", help="print JSON")
    submit.set_defaults(func=run_submit)

    leave = actions.add_parser(
        "leave",
        help="forget a seat's login on this machine; its files stay",
        description="Forgets the seat's saved login on this machine. Its files are not "
        "deleted: it says where they are. The studio still has the seat until it revokes it, "
        "and coming back needs a new invitation. When the newest work version of a work was "
        "never submitted it stops and lists it, unless you give --yes.",
    )
    leave.add_argument(
        "alias", nargs="?", help="which seat (needed when this machine has more than one)"
    )
    leave.add_argument("--yes", action="store_true", help="leave even with work not submitted")
    leave.set_defaults(func=run_leave)


def _seat_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--seat", help="which seat (default: the last joined)")


# Helpers ----------------------------------------------------------------------------------
def _client(profile: SeatProfile, profiles: SeatProfiles) -> GatewayClient:
    return GatewayClient(
        profile.url,
        refresh_token=profile.refresh_token or None,
        cafile=profile.cafile or None,
        on_tokens=lambda token: profiles.set_refresh_token(profile.alias, token),
    )


def _open(args: argparse.Namespace) -> tuple[SeatProfile, GatewayClient]:
    profiles = SeatProfiles()
    try:
        profile = profiles.get(getattr(args, "seat", None))
    except SeatError as exc:
        raise CommandError(str(exc)) from None
    return profile, _client(profile, profiles)


def _fail(exc: Exception) -> CommandError:
    return CommandError(str(exc))


# Actions ----------------------------------------------------------------------------------
def run_join(args: argparse.Namespace) -> int:
    try:
        url, token = decode_invitation(args.invitation)
    except ValueError as exc:
        raise CommandError(str(exc)) from None
    if args.url:
        url = args.url
    try:
        client = GatewayClient(url, cafile=args.cafile)
        answer = client.join(token)
    except (SeatError, ValueError, OSError) as exc:
        raise _fail(exc) from None
    project = answer["project"]
    seat = answer["seat"]
    alias = args.alias or alias_for(project.get("name") or "seat")
    sandbox = Path(args.sandbox) if args.sandbox else Path.home() / "TikSeats" / alias
    profile = SeatProfile(
        alias=alias,
        url=client.url,
        project_id=project["id"],
        project_name=project.get("name", ""),
        seat_id=seat["id"],
        seat_name=seat.get("name", ""),
        sandbox=str(sandbox.resolve()),
        refresh_token=client.refresh_token or "",
        cafile=str(Path(args.cafile).resolve()) if args.cafile else "",
    )
    path = SeatProfiles().save(profile)
    print(f"Joined {project.get('name')!r} as {seat.get('name')} (seat {alias!r}).")
    print(f"Sandbox: {profile.sandbox}")
    print(f"This machine's seats are kept in {path}")
    print("Next: tik seat pull")
    return 0


def run_status(args: argparse.Namespace) -> int:
    profile, client = _open(args)
    try:
        status = client.seat()
    except SeatError as exc:
        if args.json:
            print(json.dumps({"seat": profile.to_dict(), "state": exc.code or "error"}, indent=2))
        raise _fail(exc) from None
    if args.json:
        print(json.dumps({"profile": profile.to_dict(), **status}, indent=2, sort_keys=True))
        return 0
    print(f"Seat:     {status['seat']['name']} ({profile.alias}) on {profile.url}")
    print(f"Project:  {status['project']['name']}")
    print(f"Sandbox:  {profile.sandbox}")
    print("Tasks:")
    for assignment in status["assignments"]:
        caps = ", ".join(assignment["capabilities"])
        print(f"  {assignment['path']}  ({caps})")
    print(f"Inputs:   {len(status['inputs'])} publish version(s)")
    submissions = status["submissions"]
    print(f"Submissions: {len(submissions) or 'none'}")
    for item in submissions:
        line = f"  {item['id']}  {item['state']}"
        if item.get("reason"):
            line += f": {item['reason']}"
        print(line)
    return 0


def run_pull(args: argparse.Namespace) -> int:
    profile, client = _open(args)
    sandbox = Sandbox(profile.sandbox, profile.seat_id)
    try:
        result = sandbox.pull(client)
    except (SeatError, TikError) as exc:
        raise _fail(exc) from None
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
        return 0
    print(
        f"{result.records} new record(s); {len(result.downloaded)} file(s) downloaded, "
        f"{result.unchanged} unchanged, into {sandbox.root}"
    )
    for path in result.downloaded:
        print(f"  {path}")
    return 0


def _work_id(args: argparse.Namespace, profile: SeatProfile, client: GatewayClient) -> str:
    if is_id(args.where):
        return args.where
    from tik_manager5.commands.edit import _find

    sandbox = Sandbox(profile.sandbox, profile.seat_id)
    if not sandbox.metadata_root.is_dir():
        raise CommandError("pull first (tik seat pull), so paths can be found")
    engine = sandbox.engine()
    projects = engine.index.records("project")
    if not projects:
        raise CommandError("pull first (tik seat pull), so paths can be found")
    category = _find(engine, projects[0], args.where, want_deleted=False)
    if category.kind != "category":
        raise CommandError(f"{args.where!r} is a {category.kind}; give a category's path")
    task = engine.index.get(category.parent_id or "")
    name = args.work.strip()
    full = construct_work_name(task.body["name"], category.body["name"], name)
    for work in engine.children(category.id, "work"):
        if work.body.get("name") == full and (not args.dcc or work.body.get("dcc") == args.dcc):
            return work.id
    if not args.dcc:
        raise CommandError(f"no work {full!r} yet: give --dcc to create it")
    record = client.create_work(category.id, name, args.dcc)
    sandbox.mirror([record])
    return str(record["id"])


def run_save(args: argparse.Namespace) -> int:
    profile, client = _open(args)
    scene = Path(args.file)
    if not scene.is_file():
        raise CommandError(f"{scene} is not a file")
    try:
        work_id = _work_id(args, profile, client)
        record = client.save_work_version(work_id, scene, notes=args.notes, inputs=args.input)
    except (SeatError, TikError) as exc:
        raise _fail(exc) from None
    Sandbox(profile.sandbox, profile.seat_id).mirror([record])
    if args.json:
        print(json.dumps(record, indent=2, sort_keys=True))
        return 0
    print(f"Saved v{int(record['body']['number']):03d} ({record['id']}) of work {work_id}")
    return 0


def _elements(values: list[str]) -> list[tuple[str, Path]]:
    out = []
    for value in values:
        role, sep, path = value.partition("=")
        if not sep or not role.strip() or not path.strip():
            raise CommandError(f"--element takes ROLE=FILE, not {value!r}")
        file = Path(path.strip())
        if not file.is_file():
            raise CommandError(f"{file} is not a file")
        out.append((role.strip(), file))
    return out


def run_submit(args: argparse.Namespace) -> int:
    profile, client = _open(args)
    elements = _elements(args.element)
    entry = args.entry or elements[0][0]
    try:
        answer: dict[str, Any] = client.submit(
            args.work_version, elements, entry, notes=args.notes, inputs=args.input
        )
    except (SeatError, TikError) as exc:
        raise _fail(exc) from None
    sent = answer.get("submission")
    if isinstance(sent, dict):  # so tik seat leave knows, without asking the gateway
        Sandbox(profile.sandbox, profile.seat_id).mirror([sent])
    if args.json:
        print(json.dumps(answer, indent=2, sort_keys=True))
        return 0
    print(f"Submitted {answer['id']}: {answer['state']}. The studio validates it next;")
    print("`tik seat status` shows when it is live or why it was turned down.")
    return 0


def _not_submitted(profile: SeatProfile) -> list[str]:
    """The seat's works whose newest work version was never submitted ("main v003"), from
    the sandbox's own copy of the records: no gateway is asked, as it may be gone."""
    sandbox = Sandbox(profile.sandbox, profile.seat_id)
    if not sandbox.metadata_root.is_dir():
        return []
    index = sandbox.engine().index
    newest: dict[str, Any] = {}
    for record in index.records("work_version"):
        if record.body.get("author") != profile.seat_id or index.is_deleted(record.id):
            continue
        work = record.parent_id or ""
        if work not in newest or record.body["number"] > newest[work].body["number"]:
            newest[work] = record
    sent = {r.body.get("work_version_id") for r in index.records("submission")}
    return sorted(
        f"{index.label(work)} v{int(record.body['number']):03d}"
        for work, record in newest.items()
        if record.id not in sent
    )


def run_leave(args: argparse.Namespace) -> int:
    profiles = SeatProfiles()
    joined = [p.alias for p in profiles.all()]
    if args.alias is None and len(joined) > 1:
        raise CommandError(f"say which seat to leave: {', '.join(joined)}")
    try:
        profile = profiles.get(args.alias)
    except SeatError as exc:
        raise CommandError(str(exc)) from None
    if not args.yes:
        try:
            waiting = _not_submitted(profile)
        except (TikError, OSError, ValueError) as exc:
            raise CommandError(
                f"could not check {profile.sandbox} for work not submitted: {exc}. "
                "Add --yes to leave anyway."
            ) from None
        if waiting:
            raise CommandError(
                f"not submitted yet: {', '.join(waiting)}. Submit first (tik seat submit), "
                "or add --yes to leave anyway."
            )
    profiles.forget(profile.alias)
    print(f"Left the seat {profile.alias!r}. Its login is forgotten on this machine.")
    print(f"Its files are still in {profile.sandbox}")
    print("Delete that folder yourself when you are done with it.")
    print("To come back you need a new invitation from the studio.")
    return 0
