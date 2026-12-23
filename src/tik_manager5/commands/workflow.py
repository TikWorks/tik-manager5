"""``tik workflow``: publish workflows for pipeline TDs (decision 0006).

Workflows are JSON files in ``<metadata root>/workflows/``, one per workflow::

    tik workflow list ROOT
    tik workflow init ROOT anim --dcc maya            # a starter from the installed plugins
    tik workflow show ROOT anim
    tik workflow check ROOT [anim ...] [--dcc maya] [--plugins DIR]
    tik workflow format ROOT [anim ...]               # rewrite in canonical formatting
    tik workflow run ROOT anim --dcc maya --dry-run --category Animation
    tik workflow run ROOT anim --dcc standalone --output DIR
    tik workflow select ROOT anim [--path Shots/SQ010] [--category Animation]
    tik workflow which ROOT Shots/SQ010/SH0010/anim/Animation

Plugins come from installed entry points (``tik_manager5.plugins``) and ``--plugins`` folders.
``check`` exits 1 when a workflow has an error; ``run`` exits 1 when the run failed.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from tik_manager5.commands._common import CommandError, add_project_arguments, metadata_root
from tik_manager5.core.errors import TikError
from tik_manager5.core.metadata import parse_text
from tik_manager5.plugins import PluginRegistry
from tik_manager5.workflows import (
    DEFAULT_NAME,
    WORKFLOW_KEY,
    Problem,
    Workflow,
    WorkflowError,
    WorkflowLibrary,
    WorkflowRunner,
    check_workflow,
    default_workflow,
)

PROJECT_PATHS = ("", "/", ".")


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "workflow",
        help="publish workflows: list, show, check, init, run, select",
        description="Publish workflows: which validators and extractors a publish runs, in "
        "what order. One JSON file per workflow in <metadata root>/workflows/.",
    )
    actions = parser.add_subparsers(dest="action", metavar="<action>", required=True)

    list_ = actions.add_parser("list", help="the project's workflows")
    add_project_arguments(list_)
    list_.add_argument("--json", action="store_true", help="print JSON")
    list_.set_defaults(func=run_list)

    show = actions.add_parser("show", help="a workflow's steps in run order")
    add_project_arguments(show)
    show.add_argument("name", help="workflow name (default: the built-in default)")
    _plugin_arguments(show)
    show.add_argument("--json", action="store_true", help="print the workflow file as JSON")
    show.set_defaults(func=run_show)

    check = actions.add_parser("check", help="validate workflows: graph, plugins, wiring")
    add_project_arguments(check)
    check.add_argument("names", nargs="*", help="workflows to check (default: all)")
    _plugin_arguments(check)
    check.add_argument(
        "--structure-only",
        action="store_true",
        help="check the files alone, without looking up plugins",
    )
    check.add_argument("--json", action="store_true", help="print JSON")
    check.set_defaults(func=run_check)

    init = actions.add_parser("init", help="write a starter workflow")
    add_project_arguments(init)
    init.add_argument("name", help="workflow name: lowercase letters, digits, _ and -")
    _plugin_arguments(init)
    init.add_argument("--label", default="", help="a human name")
    init.add_argument(
        "--empty", action="store_true", help="write no steps instead of the installed plugins"
    )
    init.add_argument("--force", action="store_true", help="replace an existing file")
    init.set_defaults(func=run_init)

    fmt = actions.add_parser("format", help="rewrite workflow files in canonical formatting")
    add_project_arguments(fmt)
    fmt.add_argument("names", nargs="*", help="workflows to rewrite (default: all)")
    fmt.set_defaults(func=run_format)

    run = actions.add_parser("run", help="run a workflow outside a publish, or plan it")
    add_project_arguments(run)
    run.add_argument("name", help="workflow name (default: the built-in default)")
    _plugin_arguments(run)
    mode = run.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="list what would run; run nothing")
    mode.add_argument("--output", metavar="DIR", help="run for real, writing files into DIR")
    run.add_argument("--category", default="", help="the category to run as (e.g. Animation)")
    run.add_argument("--work-name", default="", help="the base name for output files")
    run.add_argument(
        "--metadata",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="a metadata value the plugins see (repeatable)",
    )
    run.add_argument("--run-dir", metavar="DIR", help="resume from (and record into) DIR")
    run.add_argument("--scene-hash", default=None, help="content hash of the scene, for resume")
    run.add_argument("--json", action="store_true", help="print JSON")
    run.set_defaults(func=run_run)

    select = actions.add_parser(
        "select", help="make a project, subproject or task (or one category in it) use a workflow"
    )
    add_project_arguments(select)
    select.add_argument("name", help="workflow name, or 'default'")
    select.add_argument("--path", default="/", help="/ (the project) or e.g. Shots/SQ010")
    select.add_argument("--category", help="only for this category name (e.g. Model)")
    select.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    select.set_defaults(func=run_select)

    which = actions.add_parser("which", help="the workflow a category's publishes use")
    add_project_arguments(which)
    which.add_argument("path", help="a category, e.g. Shots/SQ010/SH0010/anim/Animation")
    which.add_argument("--user", help="principal id to read as (default: $TIK_USER or login)")
    which.set_defaults(func=run_which)


def _plugin_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dcc", help="the DCC whose plugins to use (maya, houdini, ...)")
    parser.add_argument(
        "--plugins",
        action="append",
        default=[],
        metavar="DIR",
        help="a folder of plugin .py files to load (repeatable)",
    )
    parser.add_argument(
        "--no-entry-points",
        action="store_true",
        help="do not load plugins from installed packages",
    )


# Helpers ------------------------------------------------------------------------


def _library(args: argparse.Namespace) -> WorkflowLibrary:
    return WorkflowLibrary.for_metadata_root(metadata_root(args))


def _registry(args: argparse.Namespace) -> PluginRegistry:
    registry = PluginRegistry()
    if not args.no_entry_points:
        registry.load_entry_points()
    for folder in args.plugins:
        registry.load_directory(folder)
    for error in registry.errors:
        print(f"warning: plugin {error.source} did not load: {error.message}")
    return registry


def _workflow(args: argparse.Namespace, registry: PluginRegistry | None) -> Workflow:
    library = _library(args)
    if args.name == DEFAULT_NAME and not library.exists(DEFAULT_NAME):
        if registry is None:
            raise CommandError("the built-in default is made from plugins; give --dcc")
        return default_workflow(registry, args.dcc)
    try:
        return library.load(args.name)
    except WorkflowError as exc:
        raise CommandError(str(exc)) from None


def _print_problems(problems: list[Problem], indent: str = "  ") -> None:
    for problem in problems:
        print(f"{indent}{problem.severity}: {problem}")


def _describe_step(workflow: Workflow, step_id: str, edges: dict[str, tuple[str, ...]]) -> str:
    step = workflow.step(step_id)
    parts = [f"{step.id}: {step.kind + ' ' if step.kind else ''}{step.plugin}"]
    if step.after is not None:
        parts.append("after " + (", ".join(edges[step.id]) or "nothing (starts a branch)"))
    if step.when is not None:
        parts.append(f"when {step.when.describe()}")
    if step.requires:
        parts.append("requires " + ", ".join(step.requires))
    if step.produces is not None:
        parts.append("produces " + (", ".join(step.produces) or "nothing"))
    if step.settings:
        parts.append("settings " + json.dumps(dict(step.settings), sort_keys=True))
    return "; ".join(parts)


# Commands -----------------------------------------------------------------------


def run_list(args: argparse.Namespace) -> int:
    library = _library(args)
    rows = []
    for name in library.names():
        workflow, problems = library.read(name)
        errors = [p for p in problems if p.is_error]
        rows.append(
            {
                "name": name,
                "label": workflow.label if workflow else "",
                "version": workflow.version if workflow else None,
                "steps": len(workflow.steps) if workflow else None,
                "hash": workflow.hash if workflow and not errors else None,
                "errors": len(errors),
                "path": str(library.file_path(name)),
            }
        )
    has_default = DEFAULT_NAME in library.names()
    if args.json:
        print(json.dumps({"directory": str(library.directory), "workflows": rows}, indent=2))
        return 0
    print(f"Workflows in {library.directory}")
    if not rows:
        print("  (none; publishes use the built-in default)")
    for row in rows:
        if row["errors"]:
            state = f"{row['errors']} error(s); run `tik workflow check`"
        else:
            state = f"v{row['version']}, {row['steps']} step(s), {row['hash'][:19]}"
        label = f" ({row['label']})" if row["label"] else ""
        print(f"  {row['name']}{label}: {state}")
    if rows and not has_default:
        print("  default: built-in (every validator, then every extractor)")
    return 0


def run_show(args: argparse.Namespace) -> int:
    registry = _registry(args) if args.dcc or args.plugins else None
    workflow = _workflow(args, registry)
    if args.json:
        print(workflow.dumps(), end="")
        return 0
    title = f"{workflow.name} v{workflow.version}"
    if workflow.label:
        title += f" ({workflow.label})"
    if workflow.builtin:
        title += f", built-in for {workflow.dcc}"
    print(title)
    print(f"  hash {workflow.hash}")
    if workflow.dcc not in ("", "*") and not workflow.builtin:
        print(f"  for {workflow.dcc}")
    if workflow.description:
        print(f"  {workflow.description}")
    try:
        order = workflow.order()
    except WorkflowError as exc:
        _print_problems(exc.problems)
        return 1
    edges = workflow.edges()
    for number, step in enumerate(order, 1):
        print(f"  {number}. {_describe_step(workflow, step.id, edges)}")
    return 0


def run_check(args: argparse.Namespace) -> int:
    library = _library(args)
    names = args.names or library.names()
    if not names:
        print(f"No workflows in {library.directory}; publishes use the built-in default.")
        return 0
    registry = None if args.structure_only else _registry(args)
    report = []
    failed = False
    for name in names:
        workflow, problems = library.read(name)
        if workflow is not None and not any(p.is_error for p in problems):
            problems = [p for p in problems if p.code == "not_canonical"] + check_workflow(
                workflow, registry, args.dcc
            )
        errors = any(p.is_error for p in problems)
        failed = failed or errors
        report.append({"name": name, "ok": not errors, "problems": [p.to_dict() for p in problems]})
        if not args.json:
            print(f"{name}: {'errors' if errors else 'ok'}")
            _print_problems(problems)
    if args.json:
        print(json.dumps({"ok": not failed, "workflows": report}, indent=2))
    return 1 if failed else 0


def run_init(args: argparse.Namespace) -> int:
    library = _library(args)
    if not metadata_root(args).is_dir():
        raise CommandError(f"{metadata_root(args)} does not exist; run `tik init` first")
    if args.empty:
        steps: tuple = ()
    else:
        registry = _registry(args)
        steps = default_workflow(registry, args.dcc).steps
        if not steps:
            where = f" for {args.dcc}" if args.dcc else ""
            raise CommandError(
                f"no plugins found{where}; give --plugins DIR or --dcc, or --empty for no steps"
            )
    workflow = Workflow(
        name=args.name,
        steps=steps,
        label=args.label,
        dcc=args.dcc or "*",
        description="Starter workflow: every validator, then every extractor." if steps else "",
    )
    try:
        path = library.write(workflow, overwrite=args.force)
    except WorkflowError as exc:
        raise CommandError(str(exc)) from None
    print(f"Wrote {path} ({len(steps)} step(s)).")
    print(f"Use it with: tik workflow select {args.project_root} {args.name}")
    return 0


def run_format(args: argparse.Namespace) -> int:
    library = _library(args)
    failed = False
    for name in args.names or library.names():
        workflow, problems = library.read(name)
        if workflow is None or any(p.is_error for p in problems):
            print(f"{name}: not rewritten")
            _print_problems([p for p in problems if p.is_error])
            failed = True
            continue
        before = library.path(name).read_text(encoding="utf-8")
        if before == workflow.dumps():
            print(f"{name}: already canonical")
            continue
        library.write(workflow, overwrite=True)
        print(f"{name}: rewritten")
    return 1 if failed else 0


def _metadata_pairs(pairs: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for pair in pairs:
        key, sep, text = pair.partition("=")
        if not sep or not key.strip():
            raise CommandError(f"--metadata needs KEY=VALUE, got {pair!r}")
        try:
            out[key.strip()] = parse_text(key.strip(), text)
        except (TikError, ValueError) as exc:
            raise CommandError(str(exc)) from None
    return out


def run_run(args: argparse.Namespace) -> int:
    if not args.dcc:
        raise CommandError("give --dcc: the DCC whose plugins run the workflow")
    registry = _registry(args)
    workflow = _workflow(args, registry)
    runner = WorkflowRunner(registry, args.dcc)
    context = runner.context(
        category=args.category, name=args.work_name, metadata=_metadata_pairs(args.metadata)
    )
    try:
        if args.dry_run:
            plan = runner.plan(workflow, context)
        else:
            result = runner.run_workflow(
                workflow,
                context,
                output_dir=Path(args.output),
                run_dir=args.run_dir,
                scene_hash=args.scene_hash,
            )
    except WorkflowError as exc:
        raise CommandError(str(exc)) from None
    if args.dry_run:
        if args.json:
            print(json.dumps({"steps": [p.to_dict() for p in plan]}, indent=2))
            return 0
        print(f"{workflow.name} v{workflow.version} for {args.dcc} (dry run; nothing runs)")
        for number, p in enumerate(plan, 1):
            after = ", ".join(p.after) or "-"
            what = " ".join(part for part in (p.kind, p.plugin, p.version) if part)
            line = f"  {number}. {p.step}: {what} (after {after})"
            if p.condition:
                line += f" when {p.condition}"
            if p.left_out:
                line += f": {p.reason}"
            elif not p.will_run:
                line += f": skipped, {p.reason}"
            print(line)
        return 0
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, default=str))
        return 0 if result.ok else 1
    print(f"{workflow.name} v{workflow.version} for {args.dcc} into {args.output}")
    for r in result.steps:
        cached = " (reused)" if r.cached else ""
        message = f": {r.message}" if r.message else ""
        print(f"  {r.step}: {r.state}{cached}{message}")
    for warning in result.warnings:
        print(f"  warning: {warning}")
    print("OK" if result.ok else "FAILED")
    return 0 if result.ok else 1


def _open_engine(args: argparse.Namespace):
    from tik_manager5.commands.create import _open

    return _open(args)


def _record(engine, project, path: str):
    from tik_manager5.commands.edit import _find

    if path.strip() in PROJECT_PATHS:
        return project
    record = _find(engine, project, path, want_deleted=False)
    if engine.is_deleted(record.id):
        raise CommandError(f"{record.kind} {engine.label(record.id)!r} is deleted")
    return record


def run_select(args: argparse.Namespace) -> int:
    library = _library(args)
    if args.name != DEFAULT_NAME and not library.exists(args.name):
        raise CommandError(f"no workflow {args.name!r} in {library.directory}")
    engine, project = _open_engine(args)
    record = _record(engine, project, args.path)
    if record.kind not in ("project", "subproject", "task"):
        raise CommandError("select on the project, a subproject or a task; use --category")
    value: Any = args.name
    if args.category:
        # Start from the record's own value, or else the one it inherits: the key resolves
        # nearest-wins as a whole, so the other categories must keep what they had.
        item = engine.metadata(record.id).item(WORKFLOW_KEY)
        base = item.value if item is not None else None
        if isinstance(base, str):
            base = {"*": base} if base else {}
        value = dict(base) if isinstance(base, dict) else {}
        value[args.category] = args.name
    try:
        engine.set_metadata(record.id, WORKFLOW_KEY, value)
    except (TikError, ValueError) as exc:
        raise CommandError(str(exc)) from None
    where = f"{record.kind} {engine.label(record.id)!r}"
    scope = f"category {args.category}" if args.category else "every category"
    print(f"Set {WORKFLOW_KEY} on {where}: {scope} publishes with {args.name!r}")
    return 0


def run_which(args: argparse.Namespace) -> int:
    engine, project = _open_engine(args)
    record = _record(engine, project, args.path)
    if record.kind != "category":
        raise CommandError(f"{args.path!r} is a {record.kind}; give a category's path")
    category = engine.label(record.id)
    metadata = engine.metadata(record.id).values
    try:
        choice = _library(args).select(metadata, category)
    except WorkflowError as exc:
        raise CommandError(str(exc)) from None
    kind = "built-in default" if choice.builtin else str(_library(args).path(choice.name))
    print(f"{category} publishes with {choice.name!r} ({kind}): {choice.reason}")
    return 0
