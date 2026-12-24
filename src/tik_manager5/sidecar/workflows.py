"""``workflows.*`` sidecar methods: read, check, edit and select a project's publish workflows.

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is imported.
Workflows are files: a TD edits them in the hub's graph editor, by hand or with ``tik
workflow``. Saving and deleting need ``manage_settings`` on the project, as its settings
do, and go through ``WorkflowLibrary``. Choosing who uses one writes metadata, with
metadata's own right. Running a workflow needs the DCC's scene, so it
stays in the DCC (decision 0006).
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

from tik_manager5.core import canonical
from tik_manager5.core import settings as st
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
    preview_workflow,
    workflow_from_category,
)
from tik_manager5.workflows.model import check_structure, valid_name
from tik_manager5.workflows.selection import select_workflow, workflow_users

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
    workflow, problems = _given(api, p, "workflows.check")
    if workflow is not None and not any(x.is_error for x in problems):
        kept = [x for x in problems if x.code == "not_canonical"]
        problems = kept + check_workflow(workflow, _registry(p["dcc"]), p["dcc"])
    return {
        "ok": not any(x.is_error for x in problems),
        "hash": workflow.hash if workflow is not None else None,
        "problems": _problems(problems),
    }


def _given(
    api: SidecarApi, p: dict[str, Any], method_name: str
) -> tuple[Workflow | None, list[Problem]]:
    """The workflow that ``name`` (a saved one) or ``workflow`` (a document) gives, and the
    problems reading it found."""
    if (p["name"] is None) == (p["workflow"] is None):
        raise InvalidParams(f"{method_name} needs exactly one of name and workflow")
    project, engine = _engine(api, p)
    if p["workflow"] is not None:
        workflow, problems = parse_workflow(p["workflow"])
        if workflow is not None and not problems:
            problems = check_structure(workflow)
        return workflow, problems
    with project.lock:
        return library_for(engine).read(p["name"])


#: Problems of looking a step's plugin up, not of how the steps are wired.
_LOOKUP = ("unknown_plugin", "ambiguous_plugin")


def _preview_problems(
    union: list[Problem], checks: dict[str, list[Problem]]
) -> tuple[list[Problem], list[dict[str, Any]]]:
    """The lookup problems, from ``union`` (the check with every DCC's plugins), and the
    wiring problems, from ``checks`` (the check in each DCC), each once with its ``dccs``.

    Plugins of different DCCs never run together, so the union says nothing about wiring,
    and a name is ambiguous only when a single DCC has it as both kinds.
    """
    # A DCC the file is not for would never run these steps.
    checks = {d: ps for d, ps in checks.items() if not any(x.code == "wrong_dcc" for x in ps)}
    ambiguous = {x.step for ps in checks.values() for x in ps if x.code == "ambiguous_plugin"}
    lookup = [
        x
        for x in union
        if x.code == "unknown_plugin" or (x.code == "ambiguous_plugin" and x.step in ambiguous)
    ]
    found: dict[Problem, list[str]] = {}
    for dcc, problems in checks.items():
        if any(x.code == "ambiguous_plugin" for x in problems):
            continue  # which plugin runs is not known, so neither is the wiring
        for problem in problems:
            if problem.code not in _LOOKUP:
                found.setdefault(problem, []).append(dcc)
    return lookup, [dict(problem.to_dict(), dccs=dccs) for problem, dccs in found.items()]


@method(
    "workflows.preview",
    "What a workflow does in each DCC without running it: the steps that DCC does not have, "
    "those skipped with them, and the scene file and hooks a publish adds. A saved workflow "
    "by name, or an unsaved document (workflow). A DCC the workflow cannot run in has an "
    "error instead. A step is unknown only when none of dccs has its plugin. The wiring is "
    "checked in each DCC with that DCC's plugins; a problem found there names its dccs.",
    (
        HANDLE,
        Param("workflow", "object", required=False, nullable=True),
        Param("name", "string", required=False, nullable=True),
        Param(
            "dccs",
            "array",
            required=False,
            nullable=True,
            description="Null: every DCC plugins.catalog lists.",
        ),
    ),
    result="WorkflowPreviews",
)
def _workflows_preview(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.sidecar.plugins import (  # it imports api, which imports us
        dcc_names,
        dcc_registries,
    )

    if p["name"] is not None:
        _check_name(p["name"])
    workflow, problems = _given(api, p, "workflows.preview")
    if workflow is None or any(x.is_error for x in problems):
        error = str(WorkflowError("the workflow is not valid", problems))
        dccs = dcc_names(p["dccs"])
        return {
            "dccs": dccs,
            "previews": {dcc: {"error": error} for dcc in dccs},
            "problems": _problems(problems),
            "unknown": [],
        }
    everywhere = PluginRegistry()
    previews: dict[str, Any] = {}
    checks: dict[str, list[Problem]] = {}
    for dcc, registry in dcc_registries(api, p["handle"], dccs=p["dccs"]):
        everywhere._replay(registry, registry.plugins(dcc=dcc))
        checks[dcc] = check_workflow(workflow, registry, dcc)
        try:
            preview = preview_workflow(workflow, registry, dcc)
        except WorkflowError as exc:
            previews[dcc] = {"error": str(exc)}
            continue
        previews[dcc] = preview.to_dict()
        if preview.fallback:  # the scene file is what gets written there
            checks[dcc] = [x for x in checks[dcc] if x.code != "no_extractor"]
    # For any DCC: a file for one DCC would look its plugins up in that one alone.
    union = check_workflow(replace(workflow, dcc="*"), everywhere)
    lookup, wiring = _preview_problems(union, checks)
    problems = problems + lookup
    return {
        "dccs": list(previews),
        "previews": previews,
        "problems": _problems(problems) + wiring,
        "unknown": [x.step for x in problems if x.code == "unknown_plugin"],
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


@method(
    "workflows.select",
    "Make a project, subproject or task publish with a workflow, as tik workflow select "
    "does: writes its publish_workflow metadata, with the right metadata needs. categories "
    "names the categories it is for, null every one; the others keep the workflow they "
    "have. name null removes the record's own choice for them. Returns the value the record "
    "now holds and every place that selects a workflow.",
    (
        HANDLE,
        Param("record_id", "id", description="A project, subproject or task."),
        Param(
            "name",
            "string",
            nullable=True,
            description="A workflow of the project, or default. Null removes the choice.",
        ),
        Param(
            "categories",
            "array",
            required=False,
            nullable=True,
            description="Category names, at least one; null for every category.",
        ),
    ),
    result="{value: string | {[category: string]: string} | null, users: WorkflowUser[]}",
)
def _workflows_select(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    name, categories = p["name"], p["categories"]
    if name is not None:
        _check_name(name)
    if categories is not None and not (
        categories and all(isinstance(c, str) and c for c in categories)
    ):
        raise InvalidParams("categories must be a list of category names, or null for all")
    with project.lock:
        library = library_for(engine)
        if name not in (None, DEFAULT_NAME) and not library.exists(name):
            raise WorkflowError(f"no workflow {name!r} in {library.directory}")
        value = select_workflow(engine, p["record_id"], name, categories or ())
        return {"value": value, "users": workflow_users(engine)}


@method(
    "workflows.users",
    "Every project, subproject and task whose own publish_workflow metadata selects a "
    "workflow, one entry for each category it names; with name, only those selecting that "
    "one. hidden counts the entries of places the caller may not read, which are left out "
    "of users.",
    (HANDLE, Param("name", "string", required=False, nullable=True)),
    result="{users: WorkflowUser[], hidden: number}",
)
def _workflows_users(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        rows = workflow_users(engine, p["name"], hidden=True)
    users = [u for u in rows if "hidden" not in u]
    return {"users": users, "hidden": len(rows) - len(users)}


#: File names Windows keeps for devices, with any extension.
_RESERVED = frozenset(
    ["con", "prn", "aux", "nul", *(f"{port}{n}" for port in ("com", "lpt") for n in range(1, 10))]
)


def _free_name(library: WorkflowLibrary, category: str) -> str:
    """An unused workflow name made from a category's. Never ``default``: that file is what
    every category without a workflow of its own publishes with. Nor one Windows reserves."""
    base = re.sub(r"[^a-z0-9_-]", "_", category.lower()).lstrip("_-")[:56] or "workflow"
    name, n = base, 2
    while name == DEFAULT_NAME or name in _RESERVED or library.exists(name):
        name = f"{base}_{n}"
        n += 1
    return name


def _project_selection(engine: Engine, library: WorkflowLibrary, category: str) -> str | None:
    """The workflow file ``category`` publishes with by the project's own metadata."""
    project_id = engine.ctx.project_id()
    if project_id is None:
        return None
    try:
        choice = library.select(engine.metadata(project_id).values, category)
    except WorkflowError:  # its file is missing, or the metadata is not a selection
        return None
    return None if choice.builtin else choice.name


@method(
    "workflows.from_category",
    "The workflow that publishes what a category's lists publish now, for every DCC at "
    "once, to start a graph from. Writes nothing. name is a free one made from the "
    "category's; existing is the workflow file the project already uses for the category, "
    "or null.",
    (
        HANDLE,
        Param("category", "string", description="The category's name in the settings."),
        Param(
            "definition",
            "object",
            required=False,
            nullable=True,
            description="The category's lists as an editor has them; null reads the stored ones.",
        ),
    ),
    result="{name: string, workflow: object, existing: string | null}",
)
def _workflows_from_category(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.sidecar.plugins import catalog_plugins  # it imports api, which imports us

    project, engine = _engine(api, p)
    category, definition = p["category"], p["definition"]
    if definition is not None:
        definition = st.check_value("categories", category, definition, "project")
    with project.lock:
        if definition is None:
            definition = engine.settings().section("categories").get(category) or {}
        library = library_for(engine)
        name = _free_name(library, category)
        existing = _project_selection(engine, library, category)
    plugins = catalog_plugins(api, p["handle"])["plugins"]
    workflow = workflow_from_category(name, category, definition, plugins)
    return {"name": name, "workflow": workflow.to_dict(), "existing": existing}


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


def _was_opened(library: WorkflowLibrary, name: str, expected_hash: str | None) -> bool:
    """Whether the file is the one ``expected_hash`` is of. One with errors never is."""
    return expected_hash is not None and expected_hash == _document(library, name)["hash"]


def _next_version(
    library: WorkflowLibrary, workflow: Workflow, expected_hash: str | None, overwrite: bool
) -> int | None:
    """The version to write ``workflow`` with; None when the file already says the same.
    Raises when the file is not the one the editor opened."""
    name = workflow.name
    if not library.exists(name):
        if expected_hash is not None:
            raise WorkflowError(
                f"workflow {name!r} was deleted since you opened it", reason="deleted"
            )
        return workflow.version
    current, problems = library.read(name)
    readable = current is not None and not any(x.is_error for x in problems)
    if not overwrite:
        if expected_hash is None:
            raise WorkflowError(f"workflow {name!r} already exists", reason="exists")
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
    "version. A refusal's data.reason is conflict, deleted or exists. A file saved over "
    "that is not the one opened is first copied to the _deleted folder.",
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
            if library.exists(name) and not _was_opened(library, name, p["expected_hash"]):
                library.keep_copy(name)
            library.write(replace(workflow, version=version), overwrite=True)
        if layout is not None and layout != library.read_layout(name):
            library.write_layout(name, layout)
        document = _document(library, name)
        return dict(document, saved=version is not None, version=document["workflow"]["version"])


def _place(user: dict[str, Any]) -> str:
    where, category = user["path"] or user["label"], user["category"]
    return where if category == "*" else f"{where} ({category})"


def _places(users: list[dict[str, Any]]) -> str:
    """The places in a sentence: "SEQ01, Assets/Hero (Model) and 2 places you may not see"."""
    shown = ", ".join(_place(u) for u in users if "hidden" not in u)
    n = sum("hidden" in u for u in users)
    unseen = f"{n} place{'' if n == 1 else 's'} you may not see" if n else ""
    return " and ".join(x for x in (shown, unseen) if x)


@method(
    "workflows.delete",
    "Delete a workflow: its file and layout move to the workflows folder's _deleted "
    "folder, from where they can be put back. Needs manage_settings on the project. Fails "
    "with WorkflowError naming the places that still select it (data.reason in_use, "
    "data.users), unless force is set; places the caller may not read count, without "
    "their name. Deleting 'default' brings the built-in default back, so places that "
    "select it do not stop that.",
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
        users = workflow_users(engine, name, hidden=True)
        # Without default.json its publishes go on with the built-in default.
        if users and name != DEFAULT_NAME and not p["force"] and library.exists(name):
            raise WorkflowError(
                f"workflow {name!r} is still used by {_places(users)}",
                reason="in_use",
                users=users,
            )
        moved_to = library.remove(name)
        return {"deleted": True, "moved_to": str(moved_to), "users": users}
