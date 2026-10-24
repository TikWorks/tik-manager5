"""``tik people``: the studio's people, and who you are (decision 0013).

- ``tik people whoami [--project ROOT]``: who acts here and how they were found.
- ``tik people list [STUDIO]``: the studio's people.
- ``tik people add NAME [--login L ...] [--email E] [--initials I] [--service]``.
- ``tik people bind PERSON LOGIN`` / ``unbind PERSON LOGIN``: that OS login acts as them.
- ``tik people rename PERSON NAME``; ``deactivate PERSON``; ``reactivate PERSON``.

PERSON is an id, a name or a login. STUDIO defaults to the user's studio folder. People are
written as whoever this login is in the studio; changing them needs write access to the
studio folder.
"""

from __future__ import annotations

import argparse
import json

from tik_manager5.commands._common import CommandError, open_engine
from tik_manager5.core.errors import TikError
from tik_manager5.engine import naming
from tik_manager5.engine.identity import host_name, resolve
from tik_manager5.engine.people import People, Person, login_key
from tik_manager5.engine.settings import Studio, studio_folder


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "people",
        help="the studio's people, and who you are",
        description="People live in the studio folder with stable ids; each OS login bound "
        "to a person acts as them on every machine.",
    )
    sub = parser.add_subparsers(dest="people_command", metavar="<subcommand>", required=True)

    whoami = sub.add_parser("whoami", help="who acts here, and how they were found")
    whoami.add_argument("--project", metavar="ROOT", help="in this project (its studio)")
    whoami.add_argument("--json", action="store_true", help="print JSON")
    whoami.set_defaults(func=run_whoami)

    listing = sub.add_parser("list", help="the studio's people")
    _studio_argument(listing)
    listing.add_argument("--json", action="store_true", help="print JSON")
    listing.set_defaults(func=run_list)

    add = sub.add_parser("add", help="add a person")
    add.add_argument("name", help="their name, such as 'Anil Yilmaz'")
    add.add_argument("--login", action="append", default=[], help="an OS login (repeatable)")
    add.add_argument("--email", default="")
    add.add_argument("--initials", default="")
    add.add_argument("--service", action="store_true", help="a service person (the farm)")
    _studio_argument(add, option=True)
    add.set_defaults(func=run_add)

    for name, help_text in (
        ("bind", "bind an OS login to a person"),
        ("unbind", "take an OS login away from a person"),
    ):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("person", help="an id, name or login")
        cmd.add_argument("login", help="the OS login, such as anil or STUDIOX\\anil")
        _studio_argument(cmd, option=True)
        cmd.set_defaults(func=run_bind, unbind=name == "unbind")

    rename = sub.add_parser("rename", help="rename a person (their id never changes)")
    rename.add_argument("person", help="an id, name or login")
    rename.add_argument("name", help="the new name")
    _studio_argument(rename, option=True)
    rename.set_defaults(func=run_rename)

    for name, help_text in (
        ("deactivate", "a person who left: their records stay theirs"),
        ("reactivate", "bring a deactivated person back"),
    ):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("person", help="an id, name or login")
        _studio_argument(cmd, option=True)
        cmd.set_defaults(func=run_deactivate, reactivate=name == "reactivate")


def _studio_argument(parser: argparse.ArgumentParser, *, option: bool = False) -> None:
    if option:
        parser.add_argument("--studio", metavar="FOLDER", help="default: your studio folder")
    else:
        parser.add_argument("studio", nargs="?", help="the studio folder (default: yours)")


def _people(args: argparse.Namespace) -> People:
    """The studio's people, written as whoever this login is there."""
    folder = getattr(args, "studio", None) or studio_folder()
    if folder is None:
        raise CommandError("no studio folder: give one, or set yours in the hub's Settings")
    reader = Studio(folder, resolve(None).principal, host=host_name(), max_age=0)
    if reader.record() is None:
        raise CommandError(f"{folder} is not a studio (tik studio init FOLDER --name NAME)")
    mode = str(reader.values("access").get("mode") or "open")
    me = resolve(reader, mode=mode, service=False).principal
    return People(Studio(folder, me, host=host_name(), max_age=0))


def _find(people: People, ref: str) -> Person:
    found = people.find(ref) or people.lookup(ref)
    if found is None:
        raise CommandError(f"no person {ref!r} in {people.studio.name}")
    return found


def _line(person: Person) -> str:
    logins = ", ".join(person.logins) or "no login"
    return f"{person.display_name}  [{person.id}]  {logins}  {person.email}".rstrip()


def _run(call):
    try:
        return call()
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None


def run_whoami(args: argparse.Namespace) -> int:
    if args.project:
        engine = open_engine(args.project)
        identity = engine.identity
        chip = engine.chip()
    else:
        folder = studio_folder()
        studio = Studio(folder, resolve(None).principal, host=host_name()) if folder else None
        if studio is not None and studio.record() is None:
            studio = None
        mode = str(studio.values("access").get("mode") or "open") if studio else "open"
        identity = _run(lambda: resolve(studio, mode=mode))
        chip = identity.principal.display_name
    if args.json:
        print(json.dumps({**identity.to_dict(), "chip": chip}, indent=2, sort_keys=True))
        return 0
    how = {
        "person": "your login is bound to this studio person",
        "newcomer": "the studio does not know your login yet (a newcomer)",
        "login": "no studio applies: you act as your login",
        "requested": "asked for (TIK_USER or --user), honoured in open mode",
    }.get(identity.source, identity.source)
    print(f"You:      {chip}")
    print(f"Id:       {identity.principal.id}")
    print(f"Login:    {identity.login} on {identity.host}")
    print(f"How:      {how}")
    return 0


def run_list(args: argparse.Namespace) -> int:
    people = _people(args).list()
    if args.json:
        print(json.dumps([p.to_dict() for p in people], indent=2, sort_keys=True))
        return 0
    if not people:
        print("No people yet: tik people add NAME --login LOGIN")
    for person in people:
        print(_line(person))
    return 0


def run_add(args: argparse.Namespace) -> int:
    people = _people(args)
    person = _run(
        lambda: people.add(
            args.name,
            logins=args.login,
            email=args.email,
            initials=args.initials,
            principal_type="service" if args.service else "user",
        )
    )
    print(_line(person))
    return 0


def run_bind(args: argparse.Namespace) -> int:
    people = _people(args)
    person = _find(people, args.person)
    if args.unbind:
        person = _run(lambda: people.unbind_login(person.id, args.login))
    else:
        person = _run(lambda: people.bind_login(person.id, args.login))
    print(_line(person))
    return 0


def run_rename(args: argparse.Namespace) -> int:
    people = _people(args)
    person = _find(people, args.person)
    print(_line(_run(lambda: people.rename(person.id, args.name))))
    return 0


def run_deactivate(args: argparse.Namespace) -> int:
    people = _people(args)
    if args.reactivate:
        # match the way the store keys people (casefolded logins, collision-keyed names),
        # an inactive person first so a live namesake is not picked
        key, name_key = login_key(args.person), naming.collision_key(args.person)
        matches = [
            p
            for p in people.list()
            if (key and key in p.logins) or naming.collision_key(p.name) == name_key
        ]
        person = people.find(args.person) or next(
            (p for p in sorted(matches, key=lambda p: p.active)), None
        )
        if person is None:
            raise CommandError(f"no person {args.person!r} in {people.studio.name}")
        person = _run(lambda: people.reactivate(person.id))
    else:
        person = _run(lambda: people.deactivate(_find(people, args.person).id))
    print(_line(person))
    return 0
