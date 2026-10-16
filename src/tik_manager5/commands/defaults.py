"""``tik defaults``: what this installation gives everyone on the computer (TM5-172).

``tik defaults show`` prints the install defaults and which studio applies, and why.
``tik defaults set --studio PATH`` sets the studio a new workstation starts with (the
installers run it for ``/STUDIO=`` and ``--studio``); ``--studio ""`` removes it. A person's
own studio folder (Settings > User > General) and a launcher's ``TIK_STUDIO`` come first.
"""

from __future__ import annotations

import argparse
import json
import os

from tik_manager5.engine.settings import (
    STUDIO_ENV,
    UserSettings,
    install_defaults,
    install_defaults_path,
    studio_folder,
    write_install_defaults,
)


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "defaults",
        help="show or set this installation's defaults (the default studio)",
        description="Defaults for everyone on this computer, written by the installer.",
    )
    actions = parser.add_subparsers(dest="action", required=True)
    show = actions.add_parser("show", help="print the install defaults and the studio used")
    show.add_argument("--json", action="store_true", help="print JSON instead of text")
    show.set_defaults(func=run_show)
    setter = actions.add_parser("set", help="set the install defaults")
    setter.add_argument(
        "--studio", required=True, help='the studio folder a new workstation uses ("" removes)'
    )
    setter.set_defaults(func=run_set)


def _why() -> tuple[str, str]:
    user = UserSettings.load()
    if str(user.get("general", "studio_folder", "") or "").strip():
        return "your Settings > User > General", str(user.path)
    if os.environ.get(STUDIO_ENV, "").strip():
        return f"{STUDIO_ENV}, set by whatever started this program", ""
    if str(install_defaults().get("studio_folder") or "").strip():
        return "this installation's defaults", str(install_defaults_path())
    return "nothing: no studio folder is set", ""


def run_show(args: argparse.Namespace) -> int:
    folder = studio_folder()
    why, where = _why()
    doc = {
        "file": str(install_defaults_path()),
        "defaults": install_defaults(),
        "studio_folder": str(folder) if folder else None,
        "studio_from": why,
    }
    if args.json:
        print(json.dumps(doc, indent=2, sort_keys=True))
        return 0
    print(f"Install defaults: {doc['file']}")
    for key, value in sorted(doc["defaults"].items()):
        print(f"  {key}: {value}")
    print(f"Studio folder:    {doc['studio_folder'] or '(none)'}")
    print(f"  from {why}" + (f" ({where})" if where else ""))
    return 0


def run_set(args: argparse.Namespace) -> int:
    try:
        path = write_install_defaults(studio_folder=args.studio)
    except OSError as exc:
        print(f"tik defaults: could not write the install defaults: {exc}")
        return 1
    if args.studio.strip():
        print(f"New workstations use the studio at {args.studio.strip()} ({path}).")
    else:
        print(f"Removed the default studio ({path}).")
    return 0
