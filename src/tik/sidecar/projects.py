"""Making a project before one is open: the hub's New Project and Import TM4 Project.

None of these methods takes a handle. ``project.create`` writes the project and returns
where it is; the caller opens it with ``project.open`` like any other project. A TM4
import can take a while, so ``tm4.import`` starts a job and returns at once; the caller
polls ``tm4.import_status`` for progress and the outcome.
"""

from __future__ import annotations

import secrets
import threading
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tik.engine import AllowAllPolicy, Engine
from tik.engine.new_project import check_new_project, is_tm4_project, parse_project_metadata
from tik.sidecar.api import Param, SidecarApi, method, parse_principal
from tik.sidecar.errors import INVALID_VALUE, InvalidParams, RpcError, error_for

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


# project.check_new / project.create ------------------------------------------------
@method(
    "project.check_new",
    "Where a new project named name would go in parent_folder (<parent>/<name made safe "
    "for the filesystem>) and whether it can: refused, in plain words, for an empty name, "
    "a folder that is already a TM5 or TM4 project, or a folder that is not empty. Writes "
    "nothing. Needs no open project.",
    (PARENT, NAME),
    result="NewProjectCheck",
)
def _project_check_new(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    return check_new_project(p["parent_folder"], p["name"]).to_dict()


@method(
    "project.create",
    "Make a new project: the folder <parent_folder>/<name made safe>, its .tik metadata "
    "and the project record, then one metadata.<key> annotation per metadata entry (TM4's "
    "project settings: fps, resolution, start_frame, end_frame... as typed text). Refused "
    "(ProjectNotCreated, data.code from project.check_new) before anything is written. "
    "Needs no open project; open the result with project.open.",
    (
        PARENT,
        NAME,
        Param(
            "metadata",
            "object",
            required=False,
            nullable=True,
            description='key -> typed text ("25", "1920x1080"); empty texts are skipped.',
        ),
        PRINCIPAL,
    ),
    result="{project_root, metadata_root, project: Record, metadata: Record[]}",
)
def _project_create(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    check = check_new_project(p["parent_folder"], p["name"])
    if not check.ok:
        raise ProjectNotCreated(
            check.problem or "cannot create the project", data={"code": check.code}
        )
    values = parse_project_metadata(p["metadata"])  # refuses a bad value before any write
    principal = parse_principal(p["principal"]) or api.principal
    root = Path(check.project_root or "")
    root.mkdir(exist_ok=True)
    actor = f"{principal.id}@{api.host}"
    store = api.store_factory(root, actor)
    engine = Engine(store, root, principal, AllowAllPolicy())
    project = engine.create_project(check.name)
    written = [engine.set_metadata(project.id, key, value) for key, value in values.items()]
    store_root = getattr(store, "root", None)
    return {
        "project_root": str(root),
        "metadata_root": None if store_root is None else str(store_root),
        "project": project.to_dict(),
        "metadata": [r.to_dict() for r in written],
    }


# tm4.preview ------------------------------------------------------------------------
def _importer(p: dict[str, Any]):
    from tik.importers.tm4 import TM4Importer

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
            }


def _run_import(job: ImportJob, importer, store, principal_id: str) -> None:
    def progress(done: int, total: int) -> None:
        with job.lock:
            job.done, job.total = done, total

    try:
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
    with job.lock:
        job.created = dict(result.created)
        job.skipped = dict(result.skipped)
        job.problems = [_problem_dict(x) for x in result.problems]
        job.state = "done"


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
    with api.jobs_lock:
        for other in api.jobs.values():
            if isinstance(other, ImportJob) and other.tm4_path == str(root):
                if other.to_dict()["state"] == "running":
                    raise NotATM4Project(f"An import of {root} is already running.")
        job = ImportJob("j-" + secrets.token_hex(8), str(root))
        api.jobs[job.id] = job
    thread = threading.Thread(
        target=_run_import,
        args=(job, importer, store, principal.id),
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
