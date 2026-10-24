"""Making a project before one is open: the hub's New Project and Import TM4 Project.

Except ``project.save_template``, none of these methods needs a handle. ``templates.*`` is
the template manager (TM5-164).
``project.create`` writes the project and returns where it is; the caller opens it with
``project.open`` like any other project. A TM4 import can take a while, so ``tm4.import``
starts a job and returns at once; the caller polls ``tm4.import_status`` for progress and
the outcome.
"""

from __future__ import annotations

import secrets
import threading
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tik_manager5.engine import AllowAllPolicy, Engine
from tik_manager5.engine.errors import InvalidTemplate
from tik_manager5.engine.new_project import (
    check_adopt_folder,
    check_new_project,
    is_tm4_project,
    parse_project_metadata,
)
from tik_manager5.engine.templates import (
    DEFAULT_TEMPLATE,
    apply_template,
    delete_template_file,
    duplicate_template_file,
    editable_scope,
    find_templates,
    load_template_file,
    rename_template_file,
    save_template,
    studio_templates_dirs,
    template_folder,
    template_from_project,
    user_templates_dir,
)
from tik_manager5.sidecar.api import HANDLE, Param, SidecarApi, _engine, method, parse_principal
from tik_manager5.sidecar.errors import INVALID_VALUE, InvalidParams, RpcError, error_for

__all__ = ["ProjectNotCreated", "NotATM4Project", "ImportJob"]

#: The TM5 record kinds a TM4 import makes, in the order a person reads them.
PREVIEW_KINDS = (
    "subproject",
    "task",
    "category",
    "work",
    "work_version",
    "publish",
    "publish_version",
    "principal",
)


class ProjectNotCreated(RpcError):
    """``project.create`` refused: ``data.code`` is ``project.check_new``'s code."""

    code = INVALID_VALUE


class NotATM4Project(RpcError):
    """The folder given to ``tm4.preview`` / ``tm4.import`` cannot be imported."""

    code = INVALID_VALUE


PARENT = Param(
    "parent_folder", "string", description="Absolute path of the folder the project goes in."
)
NAME = Param("name", "string", description="The project's name; its folder is named after it.")
#: Make an existing folder a project instead (TM5-158): its files stay where they are.
ADOPT = Param(
    "folder",
    "string",
    required=False,
    nullable=True,
    description="An existing folder to make the project (its files stay); parent_folder is "
    "then ignored. Refused for a drive root, the home folder, a folder inside another "
    "project and a folder that already is a TM5 or TM4 project.",
)


def _check(p: dict[str, Any]):
    if p.get("folder"):
        return check_adopt_folder(p["folder"], p["name"])
    return check_new_project(p["parent_folder"], p["name"])


TM4_PATH = Param("tm4_path", "string", description="Absolute path of the TM4 project folder.")
DATABASE = Param(
    "database",
    "string",
    required=False,
    nullable=True,
    description="TM4's tikDatabase folder when it is not <tm4_path>/tikDatabase.",
)
COMMONS = Param(
    "commons",
    "string",
    required=False,
    nullable=True,
    description="TM4's commons folder (users.json), for the people who made the work.",
)
PRINCIPAL = Param(
    "principal",
    "principal",
    required=False,
    nullable=True,
    description="Who acts: a string id or {id, name, type}. Defaults to the sidecar's.",
)


def _tracker_source(spec: Any):
    """``(port, tracker project, spec)`` for project.create's ``tracker``, or None."""
    if spec is None:
        return None
    if not isinstance(spec, dict) or not all(
        isinstance(spec.get(k), str) and spec.get(k) for k in ("tracker", "url", "project_id")
    ):
        raise InvalidParams("tracker must be {tracker, url, project_id}")
    from tik_manager5.trackers import open_tracker

    port = open_tracker(spec["tracker"], spec["url"])
    port.connect()
    wanted = spec["project_id"]
    found = next((x for x in port.projects() if x.id == wanted), None)
    if found is None:
        found = port.project(wanted)
    return port, found, spec


# project.check_new / project.create ------------------------------------------------
@method(
    "project.check_new",
    "Where a new project named name would go in parent_folder (<parent>/<name made safe "
    "for the filesystem>) and whether it can: refused, in plain words, for an empty name, "
    "a folder that is already a TM5 or TM4 project, or a folder that is not empty. Writes "
    "nothing. Needs no open project.",
    (PARENT, NAME, ADOPT),
    result="NewProjectCheck",
)
def _project_check_new(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    return _check(p).to_dict()


@method(
    "project.templates",
    "The project structure templates New Project offers (TM4's Empty, Simple, Asset, "
    "Asset-Shot and Asset-Sequence, then the studio's and the user's own), each with a "
    "short description, its project metadata, a summary and a preview of the tree it "
    "makes; default is TM4's default choice. Template files that cannot be read are listed "
    "in problems. Needs no open project.",
    (),
    result="{templates: Template[], default: string, problems: [], user_folder, studio_folders}",
)
def _project_templates(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    found = find_templates()
    try:
        studio_folder = str(template_folder("studio"))
    except InvalidTemplate:
        studio_folder = None
    return {
        "templates": [dict(t.to_dict(), editable=_editable(t.source)) for t in found.templates],
        "default": DEFAULT_TEMPLATE,
        "problems": [x.to_dict() for x in found.problems],
        "user_folder": str(user_templates_dir()),
        "studio_folders": [str(x) for x in studio_templates_dirs()],
        "studio_folder": studio_folder,
    }


def _editable(source: str | None) -> str | None:
    """``user`` or ``studio`` when the template manager may change the file, else None."""
    if not source:
        return None
    try:
        return editable_scope(source)
    except InvalidTemplate:
        return None


def _may_write(api: SidecarApi, p: dict[str, Any], scope: str) -> None:
    """A studio template needs ``configure`` on the studio, as its settings do (TM5-164)."""
    if scope != "studio":
        return
    from tik_manager5.sidecar.settings import _studio

    studio = _studio(api, p)
    if studio is None:
        raise InvalidTemplate(
            "There is no studio folder. Pick one under Settings > User > General first."
        )
    studio.require()  # a studio made on purpose, and manage_settings there


@method(
    "project.create",
    "Make a new project: the folder <parent_folder>/<name made safe>, its .tik metadata "
    "and the project record; with template, the template's structure (project metadata, "
    "subprojects, tasks and TM4's main task with every category) through the normal create "
    "calls; then one metadata.<key> annotation per metadata entry (TM4's project settings: "
    "fps, resolution, start_frame, end_frame... as typed text), which replaces the "
    "template's value of that key (an empty text drops it). Refused (ProjectNotCreated, "
    "data.code from project.check_new; InvalidTemplate; InvalidMetadata) before anything is "
    "written. Needs no open project; open the result with project.open.",
    (
        PARENT,
        NAME,
        ADOPT,
        Param(
            "metadata",
            "object",
            required=False,
            nullable=True,
            description='key -> typed text ("25", "1920x1080"); an empty text sets nothing '
            "(and drops the template's value of that key).",
        ),
        Param(
            "template",
            "string",
            required=False,
            nullable=True,
            description="A template id or name from project.templates; null or absent: "
            "no structure (the project starts empty).",
        ),
        PRINCIPAL,
        Param(
            "personal",
            "boolean",
            required=False,
            default=False,
            description="Make a personal project (TM4's unrestricted): not bound to the "
            "studio. By default a new project is bound to the user's studio from both sides.",
        ),
        Param(
            "tracker",
            "object",
            required=False,
            nullable=True,
            description="Make it from a tracker project (TM4's create from Kitsu/ShotGrid): "
            "{tracker, url, project_id, push_on_publish?, publish_status?}. The project is "
            "linked to it and synced once (tracker.sync), categories defined for its task "
            "types. The tracker project is looked up before anything is written.",
        ),
    ),
    result="{project_root, metadata_root, project: Record, metadata: Record[], "
    "template: Template | null, structure: Record[], sync: SyncResult | null}",
)
def _project_create(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    check = _check(p)
    if not check.ok:
        raise ProjectNotCreated(
            check.problem or "cannot create the project", data={"code": check.code}
        )
    texts = dict(p["metadata"] or {})
    values = parse_project_metadata(texts)  # refuses a bad value before any write
    template = None
    if p["template"] is not None and p["template"].strip():
        template = find_templates().get(p["template"])  # InvalidTemplate before any write
    principal = parse_principal(p["principal"]) or api.principal
    source = _tracker_source(p["tracker"])  # refuses an unknown tracker project first
    root = Path(check.project_root or "")
    root.mkdir(exist_ok=True)
    actor = f"{principal.id}@{api.host}"
    store = api.store_factory(root, actor)
    engine = Engine(store, root, principal, AllowAllPolicy() if api.trusted else None)
    if not api.trusted:
        requested = p["principal"]
        api.resolve_identity(engine, parse_principal(requested).id if requested else None)
    settings = {} if template is None else {"template": {"id": template.id, "name": template.name}}
    project = engine.create_project(check.name, settings, personal=bool(p["personal"]))
    structure = []
    if template is not None:
        # The typed settings replace the template's; a key typed empty drops its value.
        dropped = {k: None for k in texts if k in template.metadata and k not in values}
        structure = apply_template(engine, project.id, template, {**dropped, **values})
        written = [r for r in structure if r.kind == "annotation" and r.parent_id == project.id]
        structure = [r for r in structure if r not in written]
    else:
        written = [engine.set_metadata(project.id, key, value) for key, value in values.items()]
    synced = None
    if source is not None:
        from tik_manager5.trackers.create import start_from_tracker

        port, found, spec = source
        synced = start_from_tracker(
            engine,
            port,
            found,
            push_on_publish=bool(spec.get("push_on_publish", True)),
            publish_status=str(spec.get("publish_status") or ""),
            drives_structure=bool(spec.get("drives_structure", False)),
        ).to_dict()
    store_root = getattr(store, "root", None)
    return {
        "sync": synced,
        "project_root": str(root),
        "metadata_root": None if store_root is None else str(store_root),
        "project": project.to_dict(),
        "metadata": [r.to_dict() for r in written],
        "template": None if template is None else template.to_dict(preview=False),
        "structure": [r.to_dict() for r in structure],
    }


@method(
    "project.save_template",
    "Save as Template (TM4's Set Project as A Structure Template, TM5-164): the open "
    "project's live subprojects (names, types, metadata), its tasks with their categories "
    "and metadata, its own metadata and its project settings, as one template file for "
    "Me (the user's templates folder) or the Studio (<studio folder>/templates, needs "
    "configure on the studio), offered by New Project from then on. keep_tasks false keeps "
    "only the structure, as TM4 did. Refused (InvalidTemplate) when a template of that "
    "name exists there, unless overwrite.",
    (
        HANDLE,
        Param("name", "string", description="The template's name, e.g. Studio Show."),
        Param("description", "string", required=False, default="", description="One line."),
        Param("overwrite", "boolean", required=False, default=False),
        Param("scope", "string", required=False, default="user", enum=("user", "studio")),
        Param("keep_tasks", "boolean", required=False, default=True),
        Param("keep_settings", "boolean", required=False, default=True),
    ),
    result="{path: string, scope: string, template: Template}",
)
def _project_save_template(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    folder = template_folder(p["scope"])
    _may_write(api, p, p["scope"])
    with project.lock:
        engine.refresh()
        roots = engine.index.records("project")
        if not roots:
            raise ProjectNotCreated("This folder holds no project.")
        template = template_from_project(
            engine,
            roots[0].id,
            p["name"],
            p["description"],
            keep_tasks=p["keep_tasks"],
            keep_settings=p["keep_settings"],
        )
    path = save_template(template, folder, overwrite=p["overwrite"])
    return {"path": str(path), "scope": p["scope"], "template": template.to_dict()}


_SOURCE = Param("source", "string", description="The template file (project.templates' source).")
_OPTIONAL_HANDLE = Param("handle", "string", required=False, nullable=True)


def _managed(path: str | Path) -> dict[str, Any]:
    (template,) = load_template_file(path, editable_scope(path))
    return dict(template.to_dict(), editable=template.origin)


@method(
    "templates.rename",
    "The template manager's Rename (TM5-164): give a user or studio template file a new "
    "name, and description when given; the file is renamed to match and the old one goes "
    "to the folder's .trash. A studio template needs configure on the studio.",
    (
        _OPTIONAL_HANDLE,
        _SOURCE,
        Param("name", "string"),
        Param("description", "string", required=False, nullable=True),
    ),
    result="{path: string, template: Template}",
)
def _templates_rename(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    _may_write(api, p, editable_scope(p["source"]))
    path = rename_template_file(p["source"], p["name"], p["description"])
    return {"path": str(path), "template": _managed(path)}


@method(
    "templates.delete",
    "The template manager's Delete: move a user or studio template file into its "
    "folder's .trash folder (never removed; put it back by hand). A studio template needs "
    "configure on the studio.",
    (_OPTIONAL_HANDLE, _SOURCE),
    result="{trashed: string}",
)
def _templates_delete(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    _may_write(api, p, editable_scope(p["source"]))
    return {"trashed": str(delete_template_file(p["source"]))}


@method(
    "templates.duplicate",
    "The template manager's Duplicate: copy any template (a file, or a built-in one by "
    "id) under a new name for Me or the Studio (needs configure on the studio).",
    (
        _OPTIONAL_HANDLE,
        _SOURCE,
        Param("name", "string"),
        Param("scope", "string", required=False, default="user", enum=("user", "studio")),
    ),
    result="{path: string, template: Template}",
)
def _templates_duplicate(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    _may_write(api, p, p["scope"])
    path = duplicate_template_file(p["source"], p["name"], p["scope"])
    return {"path": str(path), "template": _managed(path)}


# tm4.preview ------------------------------------------------------------------------
def _importer(p: dict[str, Any]):
    from tik_manager5.importers.tm4 import TM4Importer

    text = (p["tm4_path"] or "").strip().strip('"')
    if not text:
        raise NotATM4Project("Choose the TM4 project folder.")
    root = Path(text)
    if not root.is_absolute():
        raise NotATM4Project(f"“{text}” is not a full path. Choose the folder with Browse….")
    if not root.is_dir():
        raise NotATM4Project(f"The folder {text} does not exist.")
    if p["database"] is None and not is_tm4_project(root):
        raise NotATM4Project(
            f"{text} is not a Tik Manager 4 project: it has no tikDatabase/project_structure.json."
        )
    return root, TM4Importer(root, p["database"], commons=p["commons"])


def _target_store(api: SidecarApi, root: Path, principal_id: str):
    return api.store_factory(root, f"{principal_id}@{api.host}")


def _foreign_projects(store) -> list[str]:
    """Names of TM5 projects already in the store that no TM4 import made."""
    out = []
    for record in store.iter_records("project"):
        if (record.meta.get("tm4") or {}).get("key") != "project":
            out.append(str(record.body.get("name") or record.id))
    return out


def _problem_dict(problem) -> dict[str, Any]:
    return {
        "code": problem.code,
        "severity": problem.severity,
        "message": problem.message,
        "path": problem.path,
    }


@method(
    "tm4.preview",
    "The importer's dry run on a TM4 project folder: what it holds, the TM5 records an "
    "import would create (records an earlier import already made are left out and counted "
    "in skipped_existing), and every problem found. The TM5 project is the same folder: "
    "its records go to <tm4_path>/.tik and TM4's files are never changed. Writes nothing. "
    "Needs no open project.",
    (TM4_PATH, DATABASE, COMMONS),
    result="TM4Preview",
)
def _tm4_preview(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    root, importer = _importer(p)
    store = _target_store(api, root, api.principal.id)
    report = importer.plan(store)
    foreign = _foreign_projects(store)
    blocked = None
    if foreign:
        blocked = (
            f"{root} already holds a TM5 project ({', '.join(foreign)}) that was not "
            "imported from TM4. Open it instead."
        )
    elif not report.counts:
        blocked = "Everything in this TM4 project is already imported."
    errors = sum(1 for x in report.problems if x.severity == "error")
    warnings = sum(1 for x in report.problems if x.severity == "warning")
    store_root = getattr(store, "root", None)
    return {
        "tm4_path": str(root),
        "project_name": importer.model.name,
        "project_root": str(root),
        "metadata_root": None if store_root is None else str(store_root),
        "found": dict(sorted(report.tm4_counts.items())),
        "to_create": dict(sorted(report.counts.items())),
        "skipped_existing": report.skipped_existing,
        "already_imported": report.skipped_existing > 0,
        "problems": [_problem_dict(x) for x in report.problems],
        "errors": errors,
        "warnings": warnings,
        "can_import": blocked is None,
        "blocked": blocked,
    }


# tm4.import / tm4.import_status -----------------------------------------------------
@dataclass
class ImportJob:
    id: str
    tm4_path: str
    state: str = "running"  # running, done, failed
    done: int = 0
    total: int = 0
    created: dict[str, int] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)
    problems: list[dict[str, Any]] = field(default_factory=list)
    error: dict[str, Any] | None = None
    #: Which studio the imported project is bound to, as a sentence (TM5-126).
    studio: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def to_dict(self) -> dict[str, Any]:
        with self.lock:
            return {
                "job": self.id,
                "tm4_path": self.tm4_path,
                "project_root": self.tm4_path,
                "state": self.state,
                "done": self.done,
                "total": self.total,
                "created": dict(sorted(self.created.items())),
                "skipped": dict(sorted(self.skipped.items())),
                "problems": list(self.problems),
                "error": self.error,
                "studio": self.studio,
            }


def _run_import(job: ImportJob, importer, store, principal_id: str, resolve=None) -> None:
    """``resolve`` (an untrusted sidecar) returns the store and person id to write as."""

    def progress(done: int, total: int) -> None:
        with job.lock:
            job.done, job.total = done, total

    try:
        if resolve is not None:
            store, principal_id = resolve()
        result = importer.apply(store, principal_id, progress)
    except Exception as exc:  # noqa: BLE001 - the job reports every failure
        mapped = error_for(exc)
        if mapped is None:
            traceback.print_exc()
            mapped = {"message": f"the import stopped: {exc}", "data": {"type": "InternalError"}}
        with job.lock:
            job.state = "failed"
            job.error = {"message": mapped["message"], "type": mapped["data"]["type"]}
        return
    studio = _bind_import(job, importer, store, principal_id)
    with job.lock:
        job.created = dict(result.created)
        job.skipped = dict(result.skipped)
        job.problems = [_problem_dict(x) for x in result.problems]
        job.studio = studio
        job.state = "done"


def _bind_import(job: ImportJob, importer, store, principal_id: str) -> str:
    """Bind the import as TM4 had it: to the studio imported from its commons, or personal
    (TM5-126). A failure is a sentence, never a failed import."""
    from tik_manager5.engine import Engine, Principal
    from tik_manager5.engine.auth import AllowAllPolicy
    from tik_manager5.engine.tm4_commons import bind_imported_project

    try:
        engine = Engine(store, Path(job.tm4_path), Principal(principal_id), AllowAllPolicy())
        return bind_imported_project(engine, importer.model.settings)
    except Exception as exc:  # noqa: BLE001
        return f"not bound ({exc}); bind it in the hub's Settings > Studio"


@method(
    "tm4.import",
    "Start importing a TM4 project into <tm4_path>/.tik (one way; re-running brings over "
    "only what is new). Returns at once with a job id; poll tm4.import_status. Refused "
    "while an import of the same folder is running, and when the folder holds a TM5 "
    "project no TM4 import made. Needs no open project.",
    (TM4_PATH, DATABASE, COMMONS, PRINCIPAL),
    result="ImportStatus",
)
def _tm4_import(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    root, importer = _importer(p)
    principal = parse_principal(p["principal"]) or api.principal
    store = _target_store(api, root, principal.id)
    foreign = _foreign_projects(store)
    if foreign:
        raise NotATM4Project(
            f"{root} already holds a TM5 project ({', '.join(foreign)}) that was not "
            "imported from TM4. Open it instead."
        )
    resolve = None
    if not api.trusted:
        # As project.create: the RPC principal is only a request, and the import writes as
        # whoever this login is in the project's studio. Resolved in the job, since it reads
        # every record a re-import already brought over.
        requested = parse_principal(p["principal"])

        def resolve():
            engine = Engine(store, root, principal)
            api.resolve_identity(engine, requested.id if requested is not None else None)
            return engine.store, engine.principal.id

    with api.jobs_lock:
        for other in api.jobs.values():
            if isinstance(other, ImportJob) and other.tm4_path == str(root):
                if other.to_dict()["state"] == "running":
                    raise NotATM4Project(f"An import of {root} is already running.")
        job = ImportJob("j-" + secrets.token_hex(8), str(root))
        api.jobs[job.id] = job
    thread = threading.Thread(
        target=_run_import,
        args=(job, importer, store, principal.id, resolve),
        name=f"tm4-import-{job.id}",
        daemon=True,
    )
    thread.start()
    return job.to_dict()


@method(
    "tm4.import_status",
    "Progress and outcome of a tm4.import job: state running, done or failed; done of "
    "total planned records; what was created and skipped; problems; error (failed).",
    (Param("job", "string", description="The job id tm4.import returned."),),
    result="ImportStatus",
)
def _tm4_import_status(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    with api.jobs_lock:
        job = api.jobs.get(p["job"])
    if not isinstance(job, ImportJob):
        raise InvalidParams(f"no import job {p['job']!r} in this sidecar")
    return job.to_dict()
