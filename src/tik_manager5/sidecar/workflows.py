"""``workflows.*`` sidecar methods: read, check, save and delete a project's publish workflows.

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is imported.
Workflows are files: a TD edits them in the hub's graph editor, by hand or with ``tik
workflow``. Saving and deleting need ``manage_settings`` on the project, as its settings
do, and go through ``WorkflowLibrary``. Running a workflow needs the DCC's scene, so it
stays in the DCC (decision 0006).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from tik_manager5.core import canonical
from tik_manager5.core.records import Record
from tik_manager5.engine import Engine
from tik_manager5.engine.errors import WrongKind
from tik_manager5.plugins import PluginRegistry
from tik_manager5.sidecar.api import HANDLE, Param, SidecarApi, _engine, method
from tik_manager5.sidecar.errors import InvalidParams
from tik_manager5.workflows import (
    DEFAULT_NAME,
    Problem,
    Workflow,
    WorkflowConflict,
    WorkflowError,
    WorkflowLibrary,
    check_workflow,
    library_for,
    parse_workflow,
)
from tik_manager5.workflows.model import check_structure, valid_name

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
        _check_name(name)
        return _document(library, name)


def _check_name(name: Any) -> None:
    if not valid_name(name):
        raise InvalidParams(f"{name!r} is not a workflow name")


def _document(library: WorkflowLibrary, name: str) -> dict[str, Any]:
    """``WorkflowDocument`` of the file ``<name>.json``."""
    workflow, problems = library.read(name)
    errors = any(x.is_error for x in problems)
    return {
        "name": name,
        "builtin": False,
        "path": str(library.path(name)),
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


def _authorize_write(engine: Engine) -> None:
    """The check a project-scope ``settings.set`` makes before it writes."""
    project_id = engine.ctx.project_id()
    if project_id is None:
        raise WrongKind("this store has no project record to hold workflows")
    engine.refresh()  # a grant given or taken on another machine counts
    engine.authorize("manage_settings", project_id)


def _parsed(document: dict[str, Any]) -> Workflow:
    """The workflow in an editor's document. Raises on any error in it."""
    _check_name(document.get("name"))
    workflow, problems = parse_workflow(document)
    if workflow is not None and not any(x.is_error for x in problems):
        problems = problems + check_structure(workflow)
    if workflow is None or any(x.is_error for x in problems):
        raise WorkflowError(f"workflow {document['name']!r} is not valid", problems)
    return workflow


def _content(workflow: Workflow) -> str:
    """The hash of everything but the version. Not ``==``: steps leave their settings out
    of it, and Python's 1 equals True."""
    return canonical.content_hash(replace(workflow, version=1).to_dict())


def _next_version(
    library: WorkflowLibrary, workflow: Workflow, expected_hash: str | None, overwrite: bool
) -> int | None:
    """The version to write ``workflow`` with; None when the file already says the same.
    Raises when the file is not the one the editor opened."""
    name = workflow.name
    if not library.exists(name):
        if expected_hash is not None:
            raise WorkflowError(f"workflow {name!r} was deleted since you opened it")
        return workflow.version
    current, problems = library.read(name)
    readable = current is not None and not any(x.is_error for x in problems)
    if not overwrite:
        if expected_hash is None:
            raise WorkflowError(f"workflow {name!r} already exists")
        disk_hash = current.hash if readable else None
        if expected_hash != disk_hash:
            raise WorkflowConflict(
                f"workflow {name!r} was changed by someone else since you opened it", disk_hash
            )
    if current is None:
        return workflow.version
    # A file with errors is always written over: parsing it left steps out.
    if readable and _content(current) == _content(workflow):
        return None
    return current.version + 1


@method(
    "workflows.save",
    "Write a workflow (the file's JSON) and its layout. Needs manage_settings on the "
    "project. expected_hash is the hash workflows.get gave when the workflow was opened, "
    "null for a new one: a file that is not the one opened is refused unless overwrite is "
    "set. A change raises the version by one, whatever version the document carries; the "
    "same workflow again writes nothing (saved: false). A layout alone never changes the "
    "version.",
    (
        HANDLE,
        Param("workflow", "object", description="The file's JSON; its name is the file's name."),
        Param(
            "layout",
            "object",
            required=False,
            nullable=True,
            description="Where the editor draws each step; null leaves the stored one.",
        ),
        Param(
            "expected_hash",
            "string",
            required=False,
            nullable=True,
            description="The hash of the file the editor opened; null for a new workflow.",
        ),
        Param(
            "overwrite",
            "boolean",
            required=False,
            default=False,
            description="Save over the file even when someone else changed or made it.",
        ),
    ),
    result="WorkflowSaved",
)
def _workflows_save(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        _authorize_write(engine)
        workflow = _parsed(p["workflow"])
        name, layout = workflow.name, p["layout"]
        library = library_for(engine)
        version = _next_version(library, workflow, p["expected_hash"], p["overwrite"])
        if version is not None:
            library.write(replace(workflow, version=version), overwrite=True)
        if layout is not None and layout != library.read_layout(name):
            library.write_layout(name, layout)
        document = _document(library, name)
        return dict(document, saved=version is not None, version=document["workflow"]["version"])


def _workflow_users(engine: Engine, name: str) -> list[dict[str, Any]]:
    """The places whose metadata selects ``name``."""
    return []  # Task 4: replaced by workflow_users


def _place(user: dict[str, Any]) -> str:
    where = user.get("path") or user.get("label") or "the project"
    category = user.get("category", "*")
    return where if category == "*" else f"{where} ({category})"


@method(
    "workflows.delete",
    "Delete a workflow: its file and layout move to the workflows folder's _deleted "
    "folder, from where they can be put back. Needs manage_settings on the project. Fails "
    "with WorkflowError naming the places that still select it, unless force is set. "
    "Deleting 'default' brings the built-in default back.",
    (
        HANDLE,
        NAME,
        Param(
            "force",
            "boolean",
            required=False,
            default=False,
            description="Delete it although publishes still select it.",
        ),
    ),
    result="WorkflowDeleted",
)
def _workflows_delete(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    name = p["name"]
    with project.lock:
        _authorize_write(engine)
        _check_name(name)
        library = library_for(engine)
        users = _workflow_users(engine, name)
        if users and not p["force"] and library.exists(name):
            places = ", ".join(_place(u) for u in users)
            raise WorkflowError(f"workflow {name!r} is still used by {places}")
        moved_to = library.remove(name)
        return {"deleted": True, "moved_to": str(moved_to), "users": users}
