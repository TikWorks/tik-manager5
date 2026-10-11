"""Validating a submission on a studio machine: the project's publish workflow, run over the
files a seat sent (decision 0006 and 0007).

The seat's machine ran its extractors already; the studio does not trust that run. On the
studio machine:

1. **The files.** Every held file must match the hash recorded when it arrived, the entry
   role must be one of them, the work version must still be the submitter's and live, and
   every input must be a publish version the submitter could see.
2. **The workflow.** The workflow the category's publishes use (``publish_workflow``
   metadata, decision 0006) runs with the plugins installed here. Validators run for real:
   scene validators get the submitted work version's scene file through the DCC handler's
   ``get_scene_file()`` (a standalone handler; nothing is opened), package validators get the
   submitted files. Extractors are not run again: each extractor step is satisfied by the
   submitted element of each role it produces, copied into a scratch folder, so a
   submission missing a role the workflow would have written fails that step.

The report is stored in the ``ingest`` annotation: ``validated`` when everything passed,
otherwise the submission stays ``quarantined`` with the report saying why. ``files`` in the
report pins the hashes it checked, so ``accept`` refuses files changed since.
"""

from __future__ import annotations

import shutil
import traceback
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tik_manager5.engine import Engine
from tik_manager5.engine.seats import seat_view
from tik_manager5.inbox.submissions import (
    Submission,
    _open_for_change,
    check_files,
    element_path,
    get_submission,
    submission_dir,
    write_state,
)
from tik_manager5.plugins.api import ExtractedElement, Plugin, PluginContext, ValidationState
from tik_manager5.plugins.dcc import BaseDccHandler
from tik_manager5.plugins.registry import PluginRegistry
from tik_manager5.workflows import (
    StepResult,
    WorkflowError,
    WorkflowRunner,
    library_for,
)
from tik_manager5.workflows.bind import BoundStep

__all__ = ["SubmittedScene", "SubmissionHost", "ValidationReport", "validate"]

VALIDATION_DIR = "validation"

_STATES = {ValidationState.OK: "ok", ValidationState.WARNING: "warning"}


class SubmittedScene(BaseDccHandler):
    """The submitted work version's scene, for scene validators: ``get_scene_file()`` is
    the file; nothing can be opened or saved."""

    def __init__(self, dcc: str, scene: Path | None, dcc_version: str = ""):
        self.name = dcc or "standalone"
        self._scene = scene
        self._version = dcc_version

    def version(self) -> str:
        return self._version

    def get_scene_file(self) -> str | None:
        return str(self._scene) if self._scene is not None else None


class SubmissionHost:
    """Runs validators in process and answers extractor steps from the submitted files."""

    name = "submission"

    def __init__(self, files: dict[str, Path]):
        self.files = dict(files)
        self.used: set[str] = set()

    def run_step(self, step: BoundStep, plugin: Plugin, context: PluginContext) -> StepResult:
        if step.kind == "validator":
            try:
                result = plugin.run(context)  # type: ignore[attr-defined]
            except Exception as exc:  # noqa: BLE001 - the plugin's failure is the report
                return StepResult(
                    step=step.id,
                    plugin=plugin.name,
                    kind="validator",
                    target=step.target,
                    state="failed",
                    message=f"{plugin.name} raised {type(exc).__name__}: {exc}",
                    detail=traceback.format_exc(),
                )
            state = _STATES.get(result.state, "failed")
            return StepResult(
                step=step.id,
                plugin=plugin.name,
                kind="validator",
                target=step.target,
                state=state,
                message=result.message,
                detail=result.detail,
                validation=result,
            )
        assert context.output_dir is not None
        missing = [role for role in step.produces if role not in self.files]
        if missing:
            return StepResult(
                step=step.id,
                plugin=plugin.name,
                kind="extractor",
                state="failed",
                message="The submission has no {} element, which {} writes.".format(
                    ", ".join(repr(r) for r in missing), plugin.name
                ),
            )
        elements = []
        for role in step.produces:
            source = self.files[role]
            target = Path(context.output_dir) / role / source.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            elements.append(ExtractedElement(role, target))
            self.used.add(role)
        return StepResult(
            step=step.id,
            plugin=plugin.name,
            kind="extractor",
            state="ok",
            message="Taken from the submission.",
            elements=elements,
        )


@dataclass
class ValidationReport:
    ok: bool = False
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    workflow: dict[str, Any] | None = None
    selection: dict[str, Any] | None = None
    files: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "problems": list(self.problems),
            "warnings": list(self.warnings),
            "steps": list(self.steps),
            "workflow": self.workflow,
            "selection": self.selection,
            "files": dict(self.files),
        }


def _check_submission(engine: Engine, submission: Submission, report: ValidationReport) -> None:
    record = submission.record
    index = engine.index
    report.problems.extend(check_files(engine, submission))
    elements = list(record.body.get("elements") or ())
    report.files = {str(e.get("role")): str(e.get("sha256")) for e in elements}
    if record.body.get("entry") not in report.files:
        report.problems.append(f"the entry role {record.body.get('entry')!r} has no file")
    work_version = index.find(submission.work_version_id)
    if work_version is None or work_version.kind != "work_version":
        report.problems.append("the work version it was made from is gone")
    else:
        if work_version.body.get("author") != submission.principal_id:
            report.problems.append("the work version is not the submitter's own")
        for record_id in index.lineage(work_version.id):
            if index.is_deleted(record_id):
                report.problems.append(
                    f"the {index.get(record_id).kind.replace('_', ' ')} "
                    f"{index.label(record_id)!r} is deleted"
                )
    principal = index.find(submission.principal_id)
    external = principal is not None and principal.body.get("principal_type") == "external"
    view = seat_view(index, submission.principal_id) if external else None
    for ref in record.body.get("inputs") or ():
        found = index.find(ref) if isinstance(ref, str) else None
        if found is None or found.kind != "publish_version":
            report.problems.append(f"input {ref} is not a publish version of this project")
        elif view is not None and not view.can_read_files(found.id):
            report.problems.append(f"input {ref} is not one the submitter may use")


def validate(
    engine: Engine,
    submission_id: str,
    *,
    registry: PluginRegistry | None = None,
    plugin_dirs: Iterable[str | Path] = (),
    entry_points: bool = True,
) -> tuple[Submission, ValidationReport]:
    """Check a submission's files and run the category's publish workflow over it; write
    the outcome (``validated``, or ``quarantined`` with the report). Returns the submission
    as it is now and the report.

    ``registry`` holds the plugins to run; by default the installed ones (entry points, when
    ``entry_points``) and those in ``plugin_dirs``.
    """
    submission = _open_for_change(engine, submission_id)
    record = submission.record
    report = ValidationReport()
    _check_submission(engine, submission, report)

    if registry is None:
        registry = PluginRegistry()
        if entry_points:
            registry.load_entry_points()
        for folder in plugin_dirs:
            registry.load_directory(folder)
        report.warnings.extend(
            f"plugin {e.source} did not load: {e.message}" for e in registry.errors
        )

    work_version = engine.index.find(submission.work_version_id)
    if work_version is not None and not report.problems:
        _run_workflow(engine, submission, work_version, registry, report)

    report.ok = not report.problems
    state = "validated" if report.ok else "quarantined"
    reason = "" if report.ok else report.problems[0]
    write_state(engine, record.id, state, reason=reason, validation=report.to_dict())
    return get_submission(engine, record.id), report


def _run_workflow(engine, submission, work_version, registry, report) -> None:
    record = submission.record
    work = engine.ctx.get(work_version.parent_id or "", "work")
    category = engine.ctx.get(work.parent_id or "", "category")
    category_name = engine.index.label(category.id)
    dcc = str(work.body.get("dcc", ""))
    metadata = engine.metadata(category.id).values
    library = library_for(engine)
    try:
        selection = library.select(metadata, category_name)
        workflow = None if selection.builtin else library.load(selection.name)
    except WorkflowError as exc:
        report.problems.append(str(exc))
        report.problems.extend(str(p) for p in exc.problems if p.is_error)
        return
    report.selection = selection.to_dict()

    files = {
        str(e["role"]): element_path(engine, record, e) for e in record.body.get("elements") or ()
    }
    scene = engine.ctx.abs_path(work_version.body.get("scene_path", ""))
    host = SubmissionHost(files)
    runner = WorkflowRunner(
        registry,
        dcc,
        host=host,
        dcc_handler=SubmittedScene(dcc, scene, str(work_version.body.get("dcc_version", ""))),
    )
    context = runner.context(
        category=category_name,
        name=str(work.body.get("name", "")),
        metadata=metadata,
    )
    scratch = submission_dir(engine, record.id) / VALIDATION_DIR
    shutil.rmtree(scratch, ignore_errors=True)
    try:
        result = runner.run_workflow(workflow, context, output_dir=scratch)
    except WorkflowError as exc:
        report.problems.append(str(exc))
        report.problems.extend(str(p) for p in exc.problems if p.is_error)
        return
    report.workflow = result.provenance()
    report.warnings.extend(result.warnings)
    for step in result.steps:
        report.steps.append(step.to_dict())
        if step.state == "failed" and not step.ignored:
            report.problems.append(f"{step.step} ({step.plugin}): {step.message}")
        elif step.state == "blocked":
            report.problems.append(f"{step.step} ({step.plugin}): {step.message}")
        elif step.state == "warning":
            report.warnings.append(f"{step.step} ({step.plugin}): {step.message}")
    extra = sorted(set(files) - host.used)
    if extra and any(s.kind == "extractor" for s in result.workflow.steps):
        report.warnings.append(
            "the workflow writes no {} element; it is published as the seat sent it".format(
                ", ".join(repr(r) for r in extra)
            )
        )
    shutil.rmtree(scratch, ignore_errors=True)
