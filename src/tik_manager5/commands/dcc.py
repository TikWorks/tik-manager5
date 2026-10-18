"""``tik dcc list`` and ``tik dcc install``: find the DCCs on this computer and install the
Tik Manager integration into them.

``tik dcc list [--json]`` shows each Maya, Houdini, Nuke, Blender, 3ds Max and Photoshop
found, its version, the Python it embeds, whether that Python is new enough, where it was
found and whether the integration is installed.

``tik dcc install --all`` installs into every DCC found; ``tik dcc install --pick`` lists
them and asks which; ``tik dcc install maya nuke`` installs into the ones named (even when
they were not found, for Maya and Nuke whose user folders do not depend on a version).
``--uninstall`` removes what it wrote; with ``--all`` it cleans every DCC's user folders.
Running it twice changes nothing. No network, no admin rights: only the current user's DCC
settings folders are written.
"""

from __future__ import annotations

import argparse
import json

from tik_manager5.commands._common import CommandError
from tik_manager5.integrations import DCCS, Host, detect
from tik_manager5.integrations.install import (
    engine_path_for_dccs,
    find_bridge,
    install,
    is_installed,
    record_hub_python,
    uninstall,
)


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "dcc",
        help="find installed DCCs and install the Tik Manager integration into them",
        description=__doc__.split("\n\n", 1)[1] if __doc__ else None,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="dcc_command", metavar="<list|install>")

    listing = sub.add_parser("list", help="show the DCCs found on this computer")
    listing.add_argument("--json", action="store_true", help="print JSON")
    listing.add_argument(
        "--brief",
        action="store_true",
        help="one line per DCC: its name, what was found and yes or no for runs Tik (installers)",
    )
    listing.set_defaults(func=run_list)

    installing = sub.add_parser(
        "install", help="install (or with --uninstall remove) the integration"
    )
    installing.add_argument("names", nargs="*", metavar="NAME", help=f"any of {', '.join(DCCS)}")
    installing.add_argument("--all", action="store_true", help="every DCC found")
    installing.add_argument(
        "--pick", action="store_true", help="list the DCCs found and ask which to install into"
    )
    installing.add_argument(
        "--uninstall", action="store_true", help="remove the integration instead"
    )
    installing.add_argument("--json", action="store_true", help="print JSON")
    installing.set_defaults(func=run_install)
    parser.set_defaults(func=lambda args: _help(parser))


def _help(parser: argparse.ArgumentParser) -> int:
    parser.print_help()
    return 0


def run_list(args: argparse.Namespace, host: Host | None = None) -> int:
    host = host or Host.current()
    found = detect(host)
    if getattr(args, "brief", False):
        for dcc, label, runs in _brief(found):
            print(f"{dcc}|{label}|{'yes' if runs else 'no'}")
        return 0
    if args.json:
        rows = []
        for item in found:
            row = item.to_json()
            row["integration_installed"] = is_installed(host, item)
            rows.append(row)
        print(json.dumps({"system": host.system, "dccs": rows}, indent=2))
        return 0
    if not found:
        print("No Maya, Houdini, Nuke, Blender, 3ds Max or Photoshop found.")
        print("Set TIK_MAYA_EXE (and so on) to an executable if one is installed elsewhere.")
        return 0
    rows = [("DCC", "Python", "Runs Tik", "Integration", "Found in", "Executable")]
    for item in found:
        if item.dcc == "photoshop":
            python = "none (panel)"
        elif item.python:
            python = item.python + ("" if item.python_from == "files" else " (typical)")
        else:
            python = "?"
        too_old = "no, needs 2023+" if item.dcc == "photoshop" else "no, needs 3.11+"
        runs = {True: "yes", False: too_old, None: "?"}[item.supported]
        installed = "installed" if is_installed(host, item) else "-"
        rows.append((item.label, python, runs, installed, item.source, str(item.executable)))
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]) - 1)]
    for row in rows:
        cells = [cell.ljust(widths[i]) for i, cell in enumerate(row[:-1])]
        print("  ".join(cells + [row[-1]]).rstrip())
    return 0


def _brief(found: list) -> list[tuple[str, str, bool]]:
    """One row per DCC found: its name, its versions ("Maya 2027, 2025") and whether any of
    them can run Tik Manager."""
    rows: dict[str, list] = {}
    for item in found:
        rows.setdefault(item.dcc, []).append(item)
    out = []
    for dcc, items in rows.items():
        label = items[0].label
        if len(items) > 1:
            label += ", " + ", ".join(i.version for i in items[1:] if i.version)
        out.append((dcc, label, any(i.supported is not False for i in items)))
    return out


def _pick(found: list, ask=input) -> list[str]:
    """Show the DCCs found, numbered, and ask which to install into. Enter takes the ones
    that can run Tik Manager; "none" takes nothing."""
    rows = _brief(found)
    if not rows:
        return []
    print("DCCs found on this computer:")
    for number, (_dcc, label, runs) in enumerate(rows, 1):
        print(f"  {number}. {label}" + ("" if runs else "  (too old for Tik Manager)"))
    default = [dcc for dcc, _label, runs in rows if runs]
    while True:
        answer = ask("Install into which? Numbers like 1 3, Enter for all, none to skip: ")
        answer = answer.strip().lower()
        if not answer or answer == "all":
            return default
        if answer in ("none", "n", "0"):
            return []
        try:
            picked = [rows[int(token) - 1][0] for token in answer.replace(",", " ").split()]
        except (ValueError, IndexError):
            print(f"Type numbers from 1 to {len(rows)}, Enter or none.")
            continue
        return list(dict.fromkeys(picked))


def run_install(args: argparse.Namespace, host: Host | None = None, ask=input) -> int:
    host = host or Host.current()
    names = [n.lower() for n in args.names]
    unknown = [n for n in names if n not in DCCS]
    if unknown:
        raise CommandError(f"unknown DCC {', '.join(unknown)}; expected any of {', '.join(DCCS)}")
    pick = getattr(args, "pick", False)
    if not names and not args.all and not pick:
        raise CommandError("name the DCCs to install into, or pass --all or --pick", code=2)
    found = detect(host)
    if pick and not names:
        names = _pick(found, ask)
        if not names:
            print("Nothing installed. Run tik dcc install --pick again any time.")
            return 0
    if args.uninstall:
        dccs = names or list(DCCS)
        try:
            bridge = find_bridge(dict(host.env))
        except LookupError:
            bridge = None
        actions = uninstall(host, dccs, found, bridge)
    else:
        try:
            bridge = find_bridge(dict(host.env))
        except LookupError as exc:
            raise CommandError(str(exc)) from exc
        dccs = names or [d for d in DCCS if any(i.dcc == d for i in found)]
        actions = install(host, dccs, found, bridge, engine_path_for_dccs())
        if any(a.status == "installed" for a in actions):
            # Houdini and Nuke have no PySide6: their hub runs with this Python.
            record_hub_python()
    if args.json:
        print(json.dumps({"actions": [a.to_json() for a in actions]}, indent=2))
    elif not actions:
        print("No Maya, Houdini, Nuke, Blender, 3ds Max or Photoshop found; nothing to do.")
    else:
        for action in actions:
            detail = ", ".join(action.paths) if action.paths else action.note
            print(f"{action.label}: {action.status}" + (f" ({detail})" if detail else ""))
        if not args.uninstall and any(a.status == "installed" for a in actions):
            print("Restart the DCCs to load Tik Manager.")
    return 0 if all(a.ok for a in actions) else 1
