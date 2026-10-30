"""``workflows.*`` sidecar methods: read and check a project's publish workflows.

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is imported.
Read-only: workflows are files a TD edits (or ``tik workflow``); the hub lists them,
shows them and checks them. Running a workflow needs the DCC's scene, so it stays in
the DCC (decision 0006).
"""

from __future__ import annotations

from typing import Any

from tik_manager5.core.records import Record
from tik_manager5.engine import Engine
from tik_manager5.engine.errors import WrongKind
from tik_manager5.plugins import PluginRegistry
from tik_manager5.sidecar.api import HANDLE, Param, SidecarApi, _engine, method
from tik_manager5.sidecar.errors import InvalidParams
from tik_manager5.workflows import (
    DEFAULT_NAME,
    Problem,
    WorkflowError,
    WorkflowLibrary,
    check_workflow,
    library_for,
    parse_workflow,
)
from tik_manager5.workflows.model import check_structure

NAME = Param("name", "string", description="Workflow name (the file is <name>.json).")
DCC = Param(
    "dcc",
    "string",
    required=False,
    nullable=True,
    description="Also look the steps' plugins up among the plugins installed for this DCC "
    "(entry points of the sidecar's Python). Null checks the file alone.",
)

#: Record kinds whose publishes a workflow selection applies to, and how to reach the
#: category from them.
_UNDER_CATEGORY = ("category", "work", "work_version", "publish", "publish_version")


def _problems(problems: list[Problem]) -> list[dict[str, Any]]:
    return [p.to_dict() for p in problems]


def _registry(dcc: str | None) -> PluginRegistry | None:
    if dcc is None:
        return None
    registry = PluginRegistry()
    registry.load_entry_points()
    return registry


def _summary(library: WorkflowLibrary, name: str) -> dict[str, Any]:
    workflow, problems = library.read(name)
    errors = [p for p in problems if p.is_error]
    return {
        "name": name,
        "label": workflow.label if workflow else "",
        "version": workflow.version if workflow else None,
        "dcc": workflow.dcc if workflow else "*",
        "steps": len(workflow.steps) if workflow else 0,
        "hash": workflow.hash if workflow is not None and not errors else None,
        "errors": len(errors),
        "warnings": len(problems) - len(errors),
        "path": str(library.file_path(name)),
    }


@method(
    "workflows.list",
    "The project's publish workflows (<metadata root>/workflows/*.json) with their version, "
    "content hash and how many errors and warnings reading them found, and whether the "
    "default is the built-in one.",
    (HANDLE,),
    result="WorkflowList",
)
def _workflows_list(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        library = library_for(engine)
        names = library.names()
        return {
            "directory": str(library.directory),
            "workflows": [_summary(library, n) for n in names],
            "default_builtin": DEFAULT_NAME not in names,
        }


@method(
    "workflows.get",
    "One workflow: the file's JSON, its content hash, its layout file (or null) and the "
    "problems reading it found. 'default' without a default.json is the built-in default "
    "(builtin: true, workflow: null): it is made from the DCC's installed plugins.",
    (HANDLE, NAME),
    result="WorkflowDocument",
)
def _workflows_get(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    name = p["name"]
    with project.lock:
        library = library_for(engine)
        if name == DEFAULT_NAME and not library.exists(DEFAULT_NAME):
            return {
                "name": name,
                "builtin": True,
                "path": None,
                "workflow": None,
                "hash": None,
                "layout": None,
                "problems": [],
            }
        try:
            path = library.path(name)
        except WorkflowError as exc:
            raise InvalidParams(str(exc)) from None
        workflow, problems = library.read(name)
        errors = any(x.is_error for x in problems)
        return {
            "name": name,
            "builtin": False,
            "path": str(path),
            "workflow": workflow.to_dict() if workflow is not None else None,
            "hash": workflow.hash if workflow is not None and not errors else None,
            "layout": library.read_layout(name),
            "problems": _problems(problems),
        }


@method(
    "workflows.check",
    "Validate a workflow before it runs: a saved one by name, or an unsaved document "
    "(workflow, the file's JSON) from an editor. Reports duplicate step ids, unknown or "
    "cyclic after edges, conditions that are not one comparison, and steps requiring a "
    "role no earlier step produces; with dcc, also plugins not installed for that DCC.",
    (
        HANDLE,
        Param("name", "string", required=False, nullable=True),
        Param("workflow", "object", required=False, nullable=True),
        DCC,
    ),
    result="WorkflowCheck",
)
def _workflows_check(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    if (p["name"] is None) == (p["workflow"] is None):
        raise InvalidParams("workflows.check needs exactly one of name and workflow")
    project, engine = _engine(api, p)
    with project.lock:
        if p["workflow"] is not None:
            workflow, problems = parse_workflow(p["workflow"])
            if workflow is not None and not problems:
                problems = check_structure(workflow)
        else:
            library = library_for(engine)
            try:
                workflow, problems = library.read(p["name"])
            except WorkflowError as exc:
                raise InvalidParams(str(exc)) from None
    if workflow is not None and not any(x.is_error for x in problems):
        kept = [x for x in problems if x.code == "not_canonical"]
        problems = kept + check_workflow(workflow, _registry(p["dcc"]), p["dcc"])
    return {
        "ok": not any(x.is_error for x in problems),
        "hash": workflow.hash if workflow is not None else None,
        "problems": _problems(problems),
    }


def _category_of(engine: Engine, record: Record) -> Record:
    if record.kind not in _UNDER_CATEGORY:
        raise WrongKind(f"{record.kind} records have no category; give a category or below it")
    if record.kind == "category":
        return record
    for ancestor in engine.index.ancestors(record.id):
        if ancestor.kind == "category":
            return ancestor
    raise WrongKind(f"{record.kind} {record.id} is not under a category")


@method(
    "workflows.selected",
    "Which workflow publishes in a category use (a category, or a work, work version, "
    "publish or publish version in it): from the publish_workflow metadata key as the "
    "category's task sees it. Fails with WorkflowError when the selected file is missing.",
    (HANDLE, Param("record_id", "id")),
    result="WorkflowSelection",
)
def _workflows_selected(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        category = _category_of(engine, engine.get(p["record_id"]))
        label = engine.label(category.id)
        metadata = engine.metadata(category.id).values
        choice = library_for(engine).select(metadata, label)
        return dict(choice.to_dict(), category_id=category.id, category=label)
