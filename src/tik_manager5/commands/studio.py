"""``tik studio``: the studio's identity (decision 0013).

- ``tik studio init PATH --name NAME``: make a folder a studio, on purpose, with a new
  random uid (or give a studio from before uids its uid).
- ``tik studio show [PATH]``: the studio's uid, name and state; without PATH, the user's
  studio folder.
- ``tik studio show --project ROOT``: which studio a project uses, and why.
- ``tik studio locate ROOT FOLDER``: where the studio of a project bound to an unknown
  studio is mounted here (it must have the binding's uid).
- ``tik studio known``: the studios this machine knows.
- ``tik studio forget STUDIO``: take one off that list; the studio itself is not touched.
- ``tik studio projects [FOLDER]``: the projects a studio accepted.
- ``tik studio release PROJECT [--studio FOLDER]``: release one of them, so the studio's
  roles and access mode stop applying to it.
- ``tik studio take-back PROJECT [--studio FOLDER]``: undo that release.
- ``tik studio rename PATH NAME``: rename it (its uid never changes).
- ``tik studio recover-owner PATH --principal ID --reason TEXT``: an owner again when every
  owner is gone; recorded, with a banner until another owner acknowledges it.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from tik_manager5.commands._common import CommandError, cli_principal
from tik_manager5.core.errors import TikError
from tik_manager5.engine import METADATA_DIR
from tik_manager5.engine.identity import host_name, login_principal
from tik_manager5.engine.settings import Studio, short_uid, studio_folder
from tik_manager5.engine.studios import (
    KnownStudios,
    forget_studio,
    project_rows,
    release_effect,
    take_back,
)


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

    forget = sub.add_parser(
        "forget",
        help="take a studio off this machine's list",
        description="Removes the studio from the list 'tik studio known' prints, on this "
        "machine only. Nothing in the studio folder is touched. Opening one of its projects "
        "lists it again. Your own studio folder is refused: pick another one first.",
    )
    forget.add_argument("studio", help="its name, id or folder, as 'tik studio known' prints them")
    forget.set_defaults(func=run_forget)

    projects = sub.add_parser("projects", help="the projects a studio accepted")
    projects.add_argument("folder", nargs="?", help="a studio folder (default: yours)")
    projects.add_argument("--json", action="store_true", help="print JSON")
    projects.set_defaults(func=run_projects)

    release = sub.add_parser(
        "release",
        help="release a project from the studio",
        description="The studio's roles, grants and access mode stop applying to the project: "
        "anyone who can reach its folder can then change everything in it, unless the project "
        "sets its own access mode. No file is deleted. The project still names the studio, so "
        "its people and the studio's other settings stay. Needs Admin. 'tik studio take-back' "
        "undoes it.",
    )
    release.add_argument("project", help="the project's id, or its name when only one has it")
    release.add_argument("--studio", metavar="FOLDER", help="default: your studio folder")
    release.set_defaults(func=run_release)

    back = sub.add_parser(
        "take-back",
        help="undo a release: the studio's roles and access mode apply again",
        description="The studio's roles, grants and access mode apply to the project again, "
        "with the grants it had. Nothing in the project is changed. Needs Admin. Refused when "
        "another studio this machine knows has accepted the project since.",
    )
    back.add_argument("project", help="the project's id, or its name when only one has it")
    back.add_argument("--studio", metavar="FOLDER", help="default: your studio folder")
    back.set_defaults(func=run_take_back)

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

    check = sub.add_parser(
        "check",
        help="prove the studio folder is protected: run it as an artist",
        description="Tries to write a probe file in the studio folder, its store, templates, "
        "plugins and workflows. It says protected only when every write is refused, which "
        "proves it only for the person running it: run it as an artist, not an admin. "
        "Exit 0 protected, 1 an artist can write, 2 not proven (you are an admin).",
    )
    check.add_argument("folder", nargs="?", help="a studio folder (default: yours)")
    check.set_defaults(func=run_check)

    approve = sub.add_parser(
        "approve-plugins",
        help="approve the studio's and a project's plugin files so they may run",
        description="Outside access mode open, a studio or project plugin is imported only "
        "when the studio approved its sha256. Lists every plugin file; approves the ones "
        "not approved yet (all of them, or the files named). Needs Admin.",
    )
    approve.add_argument("folder", nargs="?", help="a studio folder (default: yours)")
    approve.add_argument("--project", metavar="ROOT", help="also a project's .tik/plugins")
    approve.add_argument("--list", action="store_true", help="only list, approve nothing")
    approve.add_argument(
        "--file", action="append", default=[], help="approve only this file (repeatable)"
    )
    approve.add_argument("--revoke", metavar="SHA256", help="take one approval back")
    approve.set_defaults(func=run_approve_plugins)

    imp = sub.add_parser(
        "import-tm4",
        help="turn a TM4 commons into a studio: settings, templates, people and roles",
        description="Reads TM4's commons (category definitions, metadata, preview "
        "settings, structures, users) and writes them as a studio: by default the commons "
        "folder itself, as TM4's studio plugins and templates already live there. People "
        "get TM4's exact levels as roles; passwords are never read. A proposed login is "
        "bound only when you confirm it (--login or --accept-proposed-logins). TM4's four "
        "seeded accounts arrive deactivated.",
    )
    imp.add_argument("commons", help="the TM4 commons folder")
    imp.add_argument("--into", metavar="FOLDER", help="the studio folder (default: the commons)")
    imp.add_argument("--name", help="the studio's name (default: the commons folder's name)")
    imp.add_argument("--dry-run", action="store_true", help="only say what it would do")
    imp.add_argument(
        "--login",
        action="append",
        default=[],
        metavar="TM4NAME=LOGIN",
        help="confirm or correct a person's login (repeatable)",
    )
    imp.add_argument(
        "--accept-proposed-logins", action="store_true", help="bind every proposed login"
    )
    imp.add_argument("--json", action="store_true", help="print JSON")
    imp.set_defaults(func=run_import_tm4)

    rename = sub.add_parser("rename", help="rename the studio")
    rename.add_argument("folder", help="the studio folder")
    rename.add_argument("name", help="the new name")
    rename.set_defaults(func=run_rename)


def _studio(folder: str | None) -> Studio:
    """The studio, read as this login. No asked-for identity: a read needs none, and
    one honoured here would be unchecked against the studio's access mode."""
    from tik_manager5.engine.identity import resolve

    chosen = folder or studio_folder()
    if chosen is None:
        raise CommandError("no studio folder: give one, or set yours in the hub's Settings")
    return Studio(chosen, resolve(None).principal, host=host_name(), max_age=0)


def _acting_studio(folder: str | None) -> Studio:
    """The studio, as the person this login is there (decision 0013). Studio changes are
    always written as the login: ``TIK_USER`` is not read, whatever the access mode."""
    from tik_manager5.engine.identity import resolve

    reader = _studio(folder)
    if reader.record() is None:
        raise CommandError(f"{reader.folder} is not a studio (tik studio init FOLDER --name NAME)")
    me = resolve(reader, mode=reader.mode(), service=False).principal
    return Studio(reader.folder, me, host=host_name(), max_age=0)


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
        # The founder is the login running init, never TIK_USER: an owner no login is
        # bound to could not act in the new (guardrails mode) studio.
        studio = Studio.init(args.folder, args.name, login_principal(), host=host_name())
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
    _print_status(_studio(args.folder).status(), args.json)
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


def run_forget(args: argparse.Namespace) -> int:
    ref = args.studio.strip()
    path = os.path.normcase(os.path.abspath(ref))
    entries = KnownStudios.load().entries
    found = [e for e in entries if ref.lower() in (e.uid, short_uid(e.uid))]
    found = found or [
        e
        for e in entries
        if e.name.casefold() == ref.casefold()
        or (e.folder() and os.path.normcase(os.path.abspath(e.folder())) == path)
    ]
    if not found:
        raise CommandError(f"this machine does not know a studio {ref!r} (tik studio known)")
    if len(found) > 1:
        raise CommandError(
            f"{len(found)} studios match {ref!r}. Give the id of one:\n"
            + "\n".join(f"  {e.uid}  {e.name}  {e.folder() or '-'}" for e in found)
        )
    try:
        entry = forget_studio(found[0].uid)
    except TikError as exc:
        raise CommandError(str(exc)) from None
    print(f"Forgot {entry.name} on this machine. Nothing in the studio folder was touched.")
    print("Opening one of its projects lists it again.")
    return 0


def run_projects(args: argparse.Namespace) -> int:
    from tik_manager5.commands.access import _studio as resolved_studio

    studio = resolved_studio(args.folder)
    rows, gone = project_rows(studio), project_rows(studio, released=True)
    if args.json:
        print(json.dumps({"projects": rows, "released": gone}, indent=2, sort_keys=True))
        return 0
    if not rows:
        print(f"{studio.name} has no projects.")
    for row in rows:
        print(f"{row['id']}  {row['name']}  {row['folder'] or '-'}")
    if gone:
        print("Released (tik studio take-back):")
    for row in gone:
        print(f"{row['id']}  {row['name']}  {row['folder'] or '-'}")
    return 0


def _pick_project(studio: Studio, rows: list[dict], ref: str, missing: str) -> dict:
    """The one project ``ref`` (an id or a name) means among ``rows``."""
    found = [r for r in rows if r["id"] == ref.lower()]
    found = found or [r for r in rows if r["name"].casefold() == ref.casefold()]
    if not found:
        raise CommandError(f"{studio.name} {missing} {ref!r} (tik studio projects)")
    if len(found) > 1:
        raise CommandError(
            f"{studio.name} has {len(found)} projects named {ref!r}. Give the id of one:\n"
            + "\n".join(f"  {r['id']}  {r['folder'] or '-'}" for r in found)
        )
    return found[0]


def run_release(args: argparse.Namespace) -> int:
    from tik_manager5.commands.access import _studio as resolved_studio

    studio = resolved_studio(args.studio)
    found = _pick_project(studio, project_rows(studio), args.project.strip(), "has no project")
    name = found["name"]
    try:
        studio.release(found["id"])
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print(f"Released {name} from {studio.name}.")
    print(release_effect(name, studio.name))
    return 0


def run_take_back(args: argparse.Namespace) -> int:
    from tik_manager5.commands.access import _studio as resolved_studio

    studio = resolved_studio(args.studio)
    rows = project_rows(studio, released=True)
    found = _pick_project(studio, rows, args.project.strip(), "has not released a project")
    try:
        take_back(studio, found["id"])
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print(f"Took {found['name']} back. The roles and access mode of {studio.name} apply again.")
    return 0


def run_rename(args: argparse.Namespace) -> int:
    studio = _acting_studio(args.folder)
    try:
        studio.rename(args.name)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    _print_status(studio.status())
    return 0


def run_recover_owner(args: argparse.Namespace) -> int:
    from tik_manager5.engine.grants import Grants
    from tik_manager5.engine.identity import os_login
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


#: The studio folder's parts an artist must not be able to change (protecting.md).
PROTECTED_PARTS = (".", ".tik-studio", "templates", "plugins", "workflows")


def _probe(folder: Path) -> bool:
    """True when this person can create (and remove) a file in ``folder``."""
    import uuid

    probe = folder / f".tik-probe-{uuid.uuid4().hex}"
    try:
        probe.write_bytes(b"")
    except OSError:
        return False
    try:
        probe.unlink()
    except OSError:
        pass
    return True


def studio_check(folder: Path) -> dict:
    """``{folders: [{path, state}], protected, writable}``; state is protected, writable
    or missing."""
    folders = []
    for part in PROTECTED_PARTS:
        path = folder if part == "." else folder / part
        targets = [path]
        if part == ".tik-studio" and path.is_dir():
            targets += sorted(p for p in path.iterdir() if p.is_dir())
        for target in targets:
            if not target.is_dir():
                if target == path and part != ".":
                    folders.append({"path": str(target), "state": "missing"})
                continue
            state = "writable" if _probe(target) else "protected"
            folders.append({"path": str(target), "state": state})
    writable = [f["path"] for f in folders if f["state"] == "writable"]
    return {"folders": folders, "writable": writable, "protected": not writable}


def run_check(args: argparse.Namespace) -> int:
    from tik_manager5.commands.access import _studio as resolved_studio

    studio = resolved_studio(args.folder)
    found = studio_check(studio.folder)
    for entry in found["folders"]:
        print(f"  {entry['state']:<10} {entry['path']}")
    who = studio.principal.display_name
    if found["protected"]:
        print(f"Protected: {who} cannot write the studio folder.")
        return 0
    if studio.can("manage_settings") and studio.mode() != "open":
        print(
            f"Not proven: {who} may change the studio, so these writes prove nothing. "
            "Run tik studio check as an artist."
        )
        return 2
    print(
        f"NOT protected: {who} is not an admin and can write {found['writable'][0]}. "
        "tik access acl-plan prints the permissions to set."
    )
    return 1


def run_approve_plugins(args: argparse.Namespace) -> int:
    from tik_manager5.commands.access import _studio as resolved_studio
    from tik_manager5.engine import plugin_approval

    studio = resolved_studio(args.folder)
    try:
        if args.revoke:
            plugin_approval.revoke(studio, args.revoke)
            print(f"Revoked {args.revoke[:12]}: that file no longer runs.")
            return 0
        status = plugin_approval.plugin_status(studio, args.project)
        if not status["required"]:
            print(f"{studio.name} is in access mode open: every plugin runs without approval.")
        pending = []
        for entry in status["files"]:
            if entry["approved"]:
                mark = "approved"
            else:
                mark = "CHANGED" if entry["changed"] else "pending"
                if not args.file or entry["file"] in args.file or entry["path"] in args.file:
                    pending.append(entry)
            print(f"  {mark:<9} {entry['scope']:<8} {entry['file']}  {entry['sha256'][:12]}")
        if args.list or not pending:
            if not pending:
                print("Nothing to approve.")
            return 0
        done = plugin_approval.approve(studio, pending)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    print(f"Approved {len(done)} plugin file(s).")
    return 0


def run_import_tm4(args: argparse.Namespace) -> int:
    from tik_manager5.engine import tm4_commons

    commons = Path(args.commons)
    if not commons.is_dir():
        raise CommandError(f"{commons} is not a folder")
    plan = tm4_commons.read_commons(commons)
    logins = {}
    for item in args.login:
        name, sep, login = item.partition("=")
        if not sep or not name.strip() or not login.strip():
            raise CommandError(f"--login takes TM4NAME=LOGIN, not {item!r}")
        logins[name.strip()] = login.strip()
    if args.dry_run:
        if args.json:
            print(json.dumps(plan.to_dict(), indent=2, sort_keys=True))
            return 0
        print(f"TM4 commons {plan.name} ({plan.commons_id or 'no commons id'})")
        print(f"  {len(plan.settings)} settings that differ from TM4's defaults")
        print(f"  templates: {', '.join(sorted(plan.templates)) or 'none beyond TM4s five'}")
        for person in plan.people:
            mark = "seeded, arrives deactivated" if person.seeded else f"login? {person.login}"
            print(f"  person {person.name}: {person.role} (TM4 level {person.level}), {mark}")
        for path in plan.plugins:
            print(f"  plugin {path}: needs approval")
        for note in plan.notes:
            print(f"  note: {note}")
        return 0
    try:
        done = tm4_commons.import_commons(
            plan,
            args.into or commons,
            login_principal(),
            studio_name=args.name,
            logins=logins,
            accept_proposed_logins=args.accept_proposed_logins,
            host=host_name(),
        )
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    if args.json:
        print(json.dumps(done, indent=2, sort_keys=True, default=str))
        return 0
    status = done["studio"]
    verb = "Made" if done["made"] else "Updated"
    print(f"{verb} studio {status['name']} ({status['short_uid']}) in {status['folder']}")
    templates = ", ".join(done["templates"]) or "none"
    print(f"  {done['settings']} settings written; templates: {templates}")
    for person in done["people"]:
        login = person["bound_login"] or "no login yet (tik people bind)"
        print(f"  {person['name']}: {person['role']}, {login}, {person['state']}")
    if done["plugins"]:
        print(
            f"  {len(done['plugins'])} plugin file(s) wait for approval: tik studio approve-plugins"
        )
    for note in done["notes"]:
        print(f"  note: {note}")
    return 0
