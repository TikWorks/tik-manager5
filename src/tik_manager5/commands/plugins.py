"""``tik plugins``: the plugin kit for TDs (TM5-110).

::

    tik plugins list [--project ROOT] [--dcc DCC ...] [--kind KIND] [--json]
    tik plugins new KIND [NAME] [--dcc DCC] [--scope studio|project|user] [--project ROOT]
    tik plugins test PLUGIN SCENE [--kind KIND] [--dcc DCC] [--project ROOT] [--fix]
                     [--output DIR] [--python PATH] [--json]

``list`` shows every validator, extractor, ingestor and hook with its scope (builtin,
studio, project, user, package), version and DCCs, and every plugin that failed to load
with its error. ``new`` writes a commented template that works as it is into a plugin
folder scope. ``test`` runs one plugin on a scene headless, in the scene's DCC's batch
interpreter (``mayapy``, ``hython``...), and prints what it said: a validator's result
(``--fix`` runs its fix), an extractor's files, a hook's veto, an ingestor bringing the
file into an empty scene.
"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from pathlib import Path

from tik_manager5.commands._common import CommandError
from tik_manager5.headless import HeadlessError, batch_command, batch_python, run_batch
from tik_manager5.plugins.templates import TEMPLATE_KINDS, TemplateError, new_plugin

#: The DCC a scene file belongs to, by extension (``--dcc`` says it otherwise).
SCENE_DCCS = {
    ".ma": "maya",
    ".mb": "maya",
    ".hip": "houdini",
    ".hiplc": "houdini",
    ".hipnc": "houdini",
    ".nk": "nuke",
    ".blend": "blender",
    ".max": "3dsmax",
}


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "plugins",
        help="list, write and test validators, extractors, ingestors and hooks",
        description="The plugin kit: see every plugin and its scope, start a new one from a "
        "template, run one on a scene headless.",
    )
    actions = parser.add_subparsers(dest="plugins_action", metavar="ACTION")
    actions.required = True

    listing = actions.add_parser("list", help="every plugin, its scope, version and DCCs")
    listing.add_argument("--project", metavar="ROOT", help="also the project's plugins")
    listing.add_argument("--dcc", action="append", default=[], help="only these DCCs")
    listing.add_argument("--kind", choices=TEMPLATE_KINDS, help="only this kind")
    listing.add_argument(
        "--no-entry-points", action="store_true", help="skip installed packages' plugins"
    )
    listing.add_argument("--json", action="store_true", help="print it as JSON")
    listing.set_defaults(func=run_list)

    new = actions.add_parser("new", help="write a new plugin from a commented template")
    new.add_argument("kind", choices=TEMPLATE_KINDS)
    new.add_argument("name", nargs="?", help="its name (default: my_<kind>)")
    new.add_argument("--dcc", default="*", help="the DCC it runs in (default: any)")
    new.add_argument(
        "--scope",
        choices=("studio", "project", "user"),
        default="user",
        help="the plugin folder it goes in (default: user)",
    )
    new.add_argument("--project", metavar="ROOT", help="the project, for --scope project")
    new.add_argument("--folder", metavar="DIR", help="write it into this plugin folder instead")
    new.add_argument("--label", default="", help="what artists read")
    new.add_argument("--force", action="store_true", help="replace an existing file")
    new.set_defaults(func=run_new)

    test = actions.add_parser("test", help="run one plugin on a scene, headless")
    test.add_argument("plugin", help="the plugin's name")
    test.add_argument("scene", help="the scene (for an ingestor: the file to bring in)")
    test.add_argument("--kind", choices=TEMPLATE_KINDS, help="when names clash across kinds")
    test.add_argument("--dcc", help="the DCC (default: from the scene's extension)")
    test.add_argument("--project", metavar="ROOT", help="also load the project's plugins")
    test.add_argument("--fix", action="store_true", help="run a failed validator's fix")
    test.add_argument("--output", metavar="DIR", help="where an extractor writes")
    test.add_argument("--role", default="", help="an ingestor's element role")
    test.add_argument("--python", metavar="PATH", help="the batch interpreter to run")
    test.add_argument("--json", action="store_true", help="print the result as JSON")
    test.set_defaults(func=run_test)


def run_list(args: argparse.Namespace) -> int:
    from tik_manager5.plugins.overview import plugin_overview

    found = plugin_overview(args.project, args.dcc or None, entry_points=not args.no_entry_points)
    if args.kind:
        found["plugins"] = [p for p in found["plugins"] if p["kind"] == args.kind]
    if args.json:
        print(json.dumps(found, indent=2, default=str))
        return 0
    rows = [("KIND", "NAME", "SCOPE", "VERSION", "DCCS", "")]
    for p in found["plugins"]:
        note = f"replaced by {p['replaced_by']}" if p["replaced_by"] else ""
        if p.get("fast"):
            note = ("fast " + note).strip()
        rows.append((p["kind"], p["name"], p["scope"], p["version"], ",".join(p["dccs"]), note))
    widths = [max(len(r[i]) for r in rows) for i in range(5)]
    for row in rows:
        print("  ".join(row[i].ljust(widths[i]) for i in range(5)) + "  " + row[5])
    problems = [e for e in found["errors"] if not e["dcc_only"]]
    inside = [e for e in found["errors"] if e["dcc_only"]]
    if problems:
        print(f"\n{len(problems)} plugin(s) did not load:")
        for e in problems:
            print(f"  [{e['scope'] or '?'}] {e['source']}: {e['message']}")
    if inside:
        print(f"\n{len(inside)} plugin file(s) load only inside their DCC (not checked here).")
    print("\nFolders: " + ", ".join(f"{f['scope']}={f['path']}" for f in found["folders"]))
    return 1 if problems else 0


def run_new(args: argparse.Namespace) -> int:
    name = args.name or f"my_{args.kind}"
    try:
        path = new_plugin(
            args.kind,
            name,
            args.dcc,
            scope=args.scope,
            project_root=args.project,
            folder=args.folder,
            label=args.label,
            force=args.force,
        )
    except TemplateError as exc:
        raise CommandError(str(exc), code=2) from None
    print(f"Wrote {path}")
    scene = "path/to/scene" + {"maya": ".ma", "houdini": ".hip", "nuke": ".nk"}.get(
        args.dcc.lower(), ""
    )
    print(f"Edit it, then try it: tik plugins test {name} {scene}")
    return 0


def dcc_for_scene(scene: str, dcc: str | None = None) -> str:
    if dcc:
        return dcc.lower()
    return SCENE_DCCS.get(Path(scene).suffix.lower(), "standalone")


def run_test(args: argparse.Namespace) -> int:
    scene = Path(args.scene)
    if not scene.exists():
        raise CommandError(f"{scene} does not exist", code=2)
    dcc = dcc_for_scene(args.scene, args.dcc)
    batch_args = ["test", args.plugin, "--scene", str(scene.resolve()), "--dcc", dcc]
    if args.kind:
        batch_args += ["--kind", args.kind]
    if args.project:
        batch_args += ["--project", str(Path(args.project).resolve())]
    if args.fix:
        batch_args.append("--fix")
    if args.output:
        batch_args += ["--output", str(Path(args.output).resolve())]
    if args.role:
        batch_args += ["--role", args.role]
    try:
        python = batch_python(dcc, python=args.python)
        command = batch_command(dcc, batch_args, python)
    except (HeadlessError, LookupError) as exc:
        raise CommandError(str(exc), code=2) from None
    print(f"Running {args.plugin} in {Path(python).name} ({dcc})...", file=sys.stderr)
    try:
        done = run_batch(command, echo=lambda line: print(line, file=sys.stderr))
    except HeadlessError as exc:
        raise CommandError(str(exc), code=2) from None
    result = done.result
    if args.json:
        print(json.dumps({"returncode": done.returncode, **result}, indent=2, default=str))
    elif result:
        _print_test(result)
    else:
        print(done.message)
    if done.ok:
        return 0
    return 2 if done.returncode == 2 or not result else 1


def _print_test(result: dict) -> None:
    head = f"{result.get('label') or result.get('plugin')} ({result.get('kind')}"
    if result.get("version"):
        head += f" v{result['version']}, {result.get('scope') or 'registered'}"
    print(head + f"): {str(result.get('state', '')).upper()}")
    print(f"  {result.get('message') or ''}")
    for item in result.get("items") or ():
        print(f"    - {item}")
    if result.get("fixed"):
        print(f"  After the fix: {result['fixed']['state']}: {result['fixed']['message']}")
    for element in result.get("elements") or ():
        print(f"  wrote {element['role']}: {element['path']}")
    if result.get("detail") and not result.get("ok"):
        print("  " + result["detail"].strip().replace("\n", "\n  "))
    for error in result.get("errors") or ():
        print(f"  (did not load: {error['source']}: {error['message']})")
    if result.get("source"):
        print(f"  from {shlex.quote(str(result['source']))}")
