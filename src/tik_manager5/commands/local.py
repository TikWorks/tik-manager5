"""``tik local ...``: local work on this machine (decision 0014).

- ``tik local status ROOT``: the localization in effect for this project, every
  ``localization`` and ``local_cache`` setting with where its value comes from, and the
  Local Cache Folder with its problems.
- ``tik local send ROOT [ID...] [--all]``: Send to Studio.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from tik_manager5.commands._common import CommandError, add_project_arguments, cli_principal

__all__ = ["open_engine", "register", "status_doc"]


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "local",
        help="local work: status, send, pull, clean...",
        description="Work in a Local Cache Folder and send only what is needed to the studio.",
    )
    sub = parser.add_subparsers(dest="local_command", required=True)
    status = sub.add_parser("status", help="the localization in effect and where it comes from")
    _common(status)
    status.set_defaults(func=run_status)
    for module in _EXTRA:
        module(sub)


def _register_send(sub) -> None:
    send = sub.add_parser("send", help="Send to Studio: send versions saved on this machine")
    _common(send)
    send.add_argument("record_ids", nargs="*", help="work or publish version ids")
    send.add_argument("--all", action="store_true", help="every version of yours not sent")
    send.set_defaults(func=run_send)


def run_send(args: argparse.Namespace) -> int:
    engine = open_engine(args)
    if args.all:
        results = engine.send_all()
    elif args.record_ids:
        results = engine.send(args.record_ids)
    else:
        raise CommandError("name the versions to send, or use --all")
    if args.json:
        json.dump([r.to_dict() for r in results], sys.stdout, indent=2)
        print()
    else:
        for result in results:
            print(("ok    " if result.ok else "FAILED ") + result.message)
        if not results:
            print("Nothing to send.")
    return 0 if all(r.ok for r in results) else 1


#: Subcommand registrars, in order.
_EXTRA: list = [_register_send]


def _common(parser: argparse.ArgumentParser) -> None:
    add_project_arguments(parser)
    parser.add_argument("--user", help="who is acting (default: TIK_USER or your login)")
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")


def open_engine(args: argparse.Namespace):
    from tik_manager5.commands._common import metadata_root
    from tik_manager5.engine import Engine

    meta = metadata_root(args)
    if not meta.is_dir():
        raise CommandError(f"{meta} does not exist; is {args.project_root} a tik project?")
    return Engine.open(args.project_root, cli_principal(getattr(args, "user", None)))


def status_doc(engine) -> dict[str, Any]:
    from tik_manager5.localization import check_cache_folder

    settings = engine.settings()
    found = engine.localization(fresh=True)
    items = [
        {"section": i.section, "key": i.key, "value": i.value, "source": i.source}
        for i in settings.items
        if i.section in ("localization", "local_cache")
    ]
    area = engine.local_area()
    studio = engine.studio()
    problems = check_cache_folder(
        engine.local.folder,
        project_roots=[engine.project_root],
        studio_folder=studio.folder if studio is not None else None,
        min_free=0,
    )
    unsent = engine.unsent_versions(engine.ctx.host)
    return {
        "project_root": str(engine.project_root),
        "effective": found.to_dict(),
        "settings": items,
        "folder": str(engine.local.folder),
        "folder_problems": problems,
        "area": str(area.root) if area is not None else None,
        "unsent_here": len(unsent),
    }


def run_status(args: argparse.Namespace) -> int:
    doc = status_doc(open_engine(args))
    if args.json:
        json.dump(doc, sys.stdout, indent=2, sort_keys=True)
        print()
        return 0
    eff = doc["effective"]
    state = "on" if eff["enabled"] else "off"
    print(f"Localization: {state} (policy {eff['policy']}). {eff['reason']}")
    print(f"Cache Work Files: {'on' if eff['cache_works'] else 'off'}")
    print(f"Cache Publish Files: {'on' if eff['cache_publishes'] else 'off'}")
    print(f"Publish staging: {eff['publish_staging']}")
    print(f"Local Cache Folder: {doc['folder']}")
    for problem in doc["folder_problems"]:
        print(f"  problem: {problem}")
    if doc["area"]:
        print(f"This project's area: {doc['area']}")
    print(f"Versions only on this machine: {doc['unsent_here']}")
    print("Settings:")
    for item in doc["settings"]:
        print(
            f"  {item['section']}.{item['key']} = {json.dumps(item['value'])}  [{item['source']}]"
        )
    return 0
