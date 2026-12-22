"""``tik access``: roles, grants and the access mode (decision 0013).

- ``tik access show [--project ROOT]``: the mode, the roles, who holds what, the owners.
- ``tik access grant PERSON ROLE [--project ROOT [--at PATH]]``: a role at the studio, or
  at a project, subproject, task or category ("lead on Shots/SQ010").
- ``tik access revoke PERSON [--project ROOT [--at PATH]]``.
- ``tik access can ACTION --project ROOT [--at PATH]``: may I, and if not, who can say yes.
- ``tik access mode MODE [--project ROOT]``: open, guardrails or enforced (a project can
  raise the studio's mode, never lower it).
- ``tik access preview (--mode MODE | --role ROLE --capabilities A,B)``: who would lose what.
- ``tik access acknowledge GRANT``: another owner acknowledges an owner recovery.
- ``tik access acl-plan [--studio FOLDER]``: the Windows and POSIX permissions that make the
  studio folder admin-only (docs/source/studio_guide/protecting.md).

Everything is written as whoever this login is in the studio; the engine refuses what the
rules refuse (yourself, more than you hold, the last owner).
"""

from __future__ import annotations

import argparse
import json

from tik_manager5.commands._common import CommandError, open_engine
from tik_manager5.core.errors import TikError
from tik_manager5.engine.access import MODE_LABELS
from tik_manager5.engine.grants import STUDIO_SCOPE, Grants, grant_dict, preview_losses
from tik_manager5.engine.identity import host_name, resolve
from tik_manager5.engine.settings import Studio, studio_folder


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "access",
        help="roles, grants and the access mode",
        description="Who may change what. Guardrails prevent mistakes, not malice; see "
        "docs/source/studio_guide/security_model.md for what each setup guarantees.",
    )
    sub = parser.add_subparsers(dest="access_command", metavar="<subcommand>", required=True)

    show = sub.add_parser("show", help="the mode, roles, grants and owners")
    _project_option(show)
    show.add_argument("--json", action="store_true", help="print JSON")
    show.set_defaults(func=run_show)

    grant = sub.add_parser("grant", help="give a person a role at a scope")
    grant.add_argument("person", help="an id, name or login")
    grant.add_argument("role", help="observer, artist, lead, admin, owner or a studio role")
    _project_option(grant, at=True)
    grant.set_defaults(func=run_grant, revoke=False)

    revoke = sub.add_parser("revoke", help="take a person's role at a scope away")
    revoke.add_argument("person", help="an id, name or login")
    _project_option(revoke, at=True)
    revoke.set_defaults(func=run_grant, revoke=True, role=None)

    can = sub.add_parser("can", help="whether you may do something, and who can grant it")
    can.add_argument("action", help="an engine action, such as create_task or publish")
    _project_option(can, at=True, required=True)
    can.set_defaults(func=run_can)

    mode = sub.add_parser("mode", help="set the access mode")
    mode.add_argument("mode", choices=sorted(MODE_LABELS))
    _project_option(mode)
    mode.set_defaults(func=run_mode)

    preview = sub.add_parser("preview", help="who would lose what")
    preview.add_argument("--mode", choices=sorted(MODE_LABELS))
    preview.add_argument("--role")
    preview.add_argument("--capabilities", help="comma-separated, with --role")
    _project_option(preview)
    preview.set_defaults(func=run_preview)

    acl = sub.add_parser(
        "acl-plan",
        help="print the file permissions that make the studio folder admin-only",
        description="Prints icacls (Windows) and chgrp/chmod (Linux, macOS) commands; it "
        "changes nothing. Run them as the file server's administrator, then run "
        "'tik studio check' as an artist to prove it.",
    )
    acl.add_argument("--studio", metavar="FOLDER", help="default: your studio folder")
    acl.add_argument("--admins", default="tik-admins", help="the admins' group")
    acl.add_argument("--artists", default="tik-artists", help="everyone else's group")
    acl.set_defaults(func=run_acl_plan)

    ack = sub.add_parser("acknowledge", help="acknowledge an owner recovery")
    ack.add_argument("grant", help="the recovered owner grant's id")
    ack.add_argument("--studio", metavar="FOLDER", help="default: your studio folder")
    ack.set_defaults(func=run_acknowledge)


def _project_option(parser, *, at: bool = False, required: bool = False) -> None:
    parser.add_argument("--project", metavar="ROOT", required=required, help="a project folder")
    if at:
        parser.add_argument("--at", metavar="PATH", help="a path inside the project")
    parser.add_argument("--studio", metavar="FOLDER", help="default: your studio folder")


def _studio(folder: str | None) -> Studio:
    chosen = folder or studio_folder()
    if chosen is None:
        raise CommandError("no studio folder: give one, or set yours in the hub's Settings")
    reader = Studio(chosen, resolve(None).principal, host=host_name(), max_age=0)
    if reader.record() is None:
        raise CommandError(f"{chosen} is not a studio (tik studio init FOLDER --name NAME)")
    me = resolve(reader, mode=reader.mode(), service=False).principal
    return Studio(chosen, me, host=host_name(), max_age=0)


def _context(args: argparse.Namespace):
    """``(Grants, engine or None, scope id or None)``."""
    from tik_manager5.engine.access import studio_applies

    engine = None
    scope = None
    if getattr(args, "at", None) and not getattr(args, "project", None):
        # without a project the role would land on the whole studio
        raise CommandError("--at needs --project ROOT")
    if getattr(args, "project", None):
        engine = open_engine(args.project)
        projects = engine.index.records("project")
        if not projects:
            raise CommandError(f"{args.project} holds no project")
        scope = projects[0].id
        if getattr(args, "at", None):
            from tik_manager5.commands.edit import _find

            scope = _find(engine, projects[0], args.at, want_deleted=False).id
        if not studio_applies(engine):
            return Grants(engine=engine), engine, scope
        studio = engine.studio()
        return Grants(studio), engine, scope
    return Grants(_studio(getattr(args, "studio", None))), None, None


def _run(call):
    try:
        return call()
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None


def run_show(args: argparse.Namespace) -> int:
    grants, engine, _ = _context(args)
    rights = grants.rights(engine)
    project_id = engine.ctx.project_id() if engine is not None else None
    roles = rights.roles()  # once for every grant listed
    listed = [
        grant_dict(g, rights, engine.index if engine else None, roles=roles)
        for g in grants.list(project_id=project_id)
    ]
    mode = rights.mode()
    if args.json:
        out = {
            "mode": mode,
            "roles": [r.to_dict() for r in roles.values()],
            "grants": listed,
            "owners": grants.owners(),
            "recoveries": [grant_dict(g, rights, roles=roles) for g in grants.recoveries()],
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    print(f"Mode:     {MODE_LABELS.get(mode, mode)}")
    for recovery in grants.recoveries():
        info = recovery.body.get("recovery") or {}
        print(
            f"WARNING:  owner recovered by {info.get('os_login')} on {info.get('host')}: "
            f"{info.get('reason')} (tik access acknowledge {recovery.id})"
        )
    print("Roles:")
    for role in rights.roles().values():
        if role.name.startswith("tik-"):
            continue
        print(f"  {role.label:<10} {', '.join(sorted(role.capabilities)) or '-'}")
    print("Grants:")
    for item in listed:
        print(f"  {item['name']}: {item['role_label'] or ''} on {item['where']}")
    return 0


def _person_id(grants: Grants, ref: str) -> str:
    if grants.in_studio:
        from tik_manager5.engine.people import People

        people = People(grants.studio)
        person = people.find(ref) or people.lookup(ref)
        if person is None:
            raise CommandError(f"no person {ref!r} in {grants.studio.name}")
        return person.id
    return ref


def run_grant(args: argparse.Namespace) -> int:
    grants, engine, scope = _context(args)
    person = _person_id(grants, args.person)
    target = scope if scope is not None else (STUDIO_SCOPE if grants.in_studio else None)
    _run(
        lambda: grants.set_role(
            person, None if args.revoke else args.role, scope_id=target, project_engine=engine
        )
    )
    word = "revoked" if args.revoke else f"is {args.role}"
    print(f"{args.person} {word} on {args.at or args.project or 'the studio'}")
    return 0


def run_can(args: argparse.Namespace) -> int:
    from tik_manager5.engine.auth import capability_for

    _, engine, scope = _context(args)
    capability = _run(lambda: capability_for(args.action))
    policy = engine.ctx.policy
    if policy.allows(engine.principal, capability, scope):
        print(f"yes: {engine.principal.display_name} may {args.action} there")
        return 0
    rights = getattr(policy, "rights", None)
    reason = (
        rights().refusal(engine.principal, capability, scope).text(engine.principal.display_name)
        if rights is not None
        else f"needs {capability}"
    )
    print(f"no: {reason}")
    return 1


def run_mode(args: argparse.Namespace) -> int:
    if args.project:
        engine = open_engine(args.project)
        _run(lambda: engine.set_setting("access", "mode", args.mode))
        print(f"{args.project}: {MODE_LABELS[args.mode]}")
        return 0
    studio = _studio(args.studio)
    _run(lambda: studio.set("access", "mode", args.mode))
    print(f"{studio.name}: {MODE_LABELS[args.mode]}")
    return 0


def run_preview(args: argparse.Namespace) -> int:
    grants, engine, _ = _context(args)
    caps = None
    if args.role:
        caps = [c.strip() for c in (args.capabilities or "").split(",") if c.strip()]
    losses = _run(
        lambda: preview_losses(
            grants.rights(engine), mode=args.mode, role=args.role, capabilities=caps
        )
    )
    if not losses:
        print("Nobody loses anything.")
    for loss in losses:
        print(f"{loss['name']} loses: {', '.join(loss['lost'])}")
    return 0


def run_acknowledge(args: argparse.Namespace) -> int:
    grants = Grants(_studio(args.studio))
    _run(lambda: grants.acknowledge(args.grant))
    print("Acknowledged.")
    return 0


def acl_plan(folder: str, admins: str = "tik-admins", artists: str = "tik-artists") -> str:
    """The commands that let only ``admins`` write the studio folder (its store, templates,
    plugins and workflows included) while ``artists`` read it."""
    win = folder.rstrip("\\/")
    posix = folder.rstrip("/")
    return "\n".join(
        [
            "# Windows (an elevated Command Prompt on the file server):",
            f'icacls "{win}" /inheritance:r /grant:r "{admins}:(OI)(CI)F" '
            f'"{artists}:(OI)(CI)RX" "SYSTEM:(OI)(CI)F" /T',
            "# Linux or macOS (as root on the file server):",
            f'chown -R root:"{admins}" "{posix}"',
            f'chmod -R u=rwX,g=rwX,o=rX "{posix}"',
            f'find "{posix}" -type d -exec chmod g+s {{}} +',
            f"# Artists ({artists}) must not be in {admins}: a file's owner can make it",
            "# writable again, so nothing in the studio folder may be owned by an artist.",
            "# Then, logged in as an artist: tik studio check",
        ]
    )


def run_acl_plan(args: argparse.Namespace) -> int:
    folder = args.studio or studio_folder()
    if folder is None:
        raise CommandError("no studio folder: give one with --studio")
    print(acl_plan(str(folder), args.admins, args.artists))
    return 0
