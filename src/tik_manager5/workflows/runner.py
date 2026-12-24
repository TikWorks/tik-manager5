"""Run a publish workflow: one runner, steps executed by a host.

:class:`WorkflowRunner` is a :class:`~tik_manager5.plugins.PublishRunner` that runs a
workflow's steps in order. The in-process host (:class:`InProcessHost`) is the
only host in Phase 2; a host that runs each step in its own process (a farm)
implements the same ``run_step`` and gets the same gating, caching and
reporting from the runner.

A step that was left out when the workflow was bound (its plugin is not loaded for this
DCC, or it is switched off for this publish) never runs; its result is recorded before the
first step runs, and steps that only run after it still do.

Rules, in the order the runner applies them to each step:

1. **Stopped.** With ``stop_on_failed``, the first failed validator stops the
   validators after it that check the same target (the scene, or the package),
   as before workflows.
2. **Blocked.** A validation failure the artist has not ignored blocks every step
   after it, except validators of the same target: those still run, so the artist
   sees every problem at once. A failed extractor blocks nothing; a step that
   requires its role fails instead (rule 4).
3. **Condition.** A step whose ``when`` does not hold is skipped.
4. **Inputs.** A step whose required role no earlier step wrote in this run is skipped when
   every step that would have written it was left out or skipped on purpose (its condition,
   or a skip that travelled to it), so the skip travels on to every step that needs the
   missing file. Otherwise it fails: also when such a step ran and wrote nothing, or said
   while it ran that it does not apply (``PluginSkipped``).
5. **Output.** The first step that writes or reads the package asks for the output
   folder: ``output_dir``, or ``prepare()``, which the bridge uses to claim the
   publish version number only once the scene validators passed.
6. **Resume.** With a run directory, a step whose inputs hash matches its last
   successful run is not run again: its validation result, or its files (copied
   from where they were written, after checking their hashes), are reused.

Artists never see the graph: a failure is the plugin's message, with its select
and fix actions; the step id is diagnostic metadata on :class:`StepResult`.

Python 3.9 syntax: the DCC bridge imports this package.
"""

from __future__ import annotations

import json
import logging
import platform
import shutil
import sys
import traceback
import warnings
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from tik_manager5 import __version__
from tik_manager5.core import canonical
from tik_manager5.plugins.api import (
    ExtractedElement,
    HookEvent,
    Plugin,
    PluginContext,
    ValidationResult,
    ValidationState,
    Veto,
)
from tik_manager5.plugins.hooks import run_pre
from tik_manager5.plugins.registry import PluginRegistry
from tik_manager5.plugins.runner import (
    ExtractionOutcome,
    PublishRunner,
    ValidationReport,
    extract_with,
)
from tik_manager5.plugins.settings import (
    METADATA,
    ResolvedPluginSettings,
    SettingsWarning,
    resolve_settings,
)
from tik_manager5.workflows.bind import (
    BoundStep,
    BoundWorkflow,
    LeftOut,
    bind_workflow,
    default_workflow,
)
from tik_manager5.workflows.model import Condition, Workflow, WorkflowError
from tik_manager5.workflows.runs import RunDir, hash_path

_log = logging.getLogger(__name__)

__all__ = [
    "StepResult",
    "PlannedStep",
    "WorkflowRunResult",
    "InProcessHost",
    "WorkflowRunner",
    "run_action",
    "step_reason",
]

_VALIDATION_STATES = {
    ValidationState.OK: "ok",
    ValidationState.WARNING: "warning",
    ValidationState.FAILED: "failed",
}

#: ``prepare()`` returns the output folder, or ``(folder, publish version number)``.
Prepared = Any


def step_reason(state: str, message: str) -> str:
    """A step's message for a line that already says its state: a skipped step's without the
    "Skipped: " it may start with, any other step's whole."""
    return message.removeprefix("Skipped: ") if state == "skipped" else message


@dataclass
class StepResult:
    """What one step did. ``validation`` is the validator's result (with its fix and
    select actions), ``elements`` what an extractor wrote. ``cached`` means it was
    reused from an earlier run instead of run again."""

    step: str
    plugin: str
    kind: str
    target: str = ""
    #: What became of the step: "ok", "warning", "failed", "skipped", "blocked" or
    #: "unavailable" (this DCC does not have its plugin).
    state: str = "ok"
    message: str = ""
    detail: str = ""
    validation: ValidationResult | None = None
    elements: list[ExtractedElement] = field(default_factory=list)
    cached: bool = False
    inputs_hash: str | None = None
    ignored: bool = False
    #: The settings the step ran with and where each came from (TM5-169):
    #: ``ResolvedPluginSettings.to_dict()``; None when it never started.
    settings: dict[str, Any] | None = None

    @property
    def blocks(self) -> bool:
        """A validation failure the artist did not ignore, or a hook's veto (an ``action``
        step that failed, TM5-170): later steps wait for it."""
        if self.kind == "action":
            return self.state == "failed"
        return self.kind == "validator" and self.state == "failed" and not self.ignored

    @property
    def reason(self) -> str:
        """``message`` for a line that already says the state (:func:`step_reason`)."""
        return step_reason(self.state, self.message)

    @property
    def vetoed(self) -> bool:
        """A hook stopped the publish here."""
        return self.kind == "action" and self.state == "failed"

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "step": self.step,
            "plugin": self.plugin,
            "kind": self.kind,
            "target": self.target,
            "state": self.state,
            "message": self.message,
            "cached": self.cached,
            "ignored": self.ignored,
            "elements": [{"role": e.role, "path": str(e.path)} for e in self.elements],
        }
        if self.validation is not None:
            out["items"] = list(self.validation.items)
        return out


@dataclass(frozen=True)
class PlannedStep:
    """One line of a dry run: what would run, after what, and whether its condition holds."""

    step: str
    plugin: str
    kind: str
    target: str
    version: str
    after: tuple[str, ...]
    requires: tuple[str, ...]
    produces: tuple[str, ...]
    condition: str
    will_run: bool
    reason: str = ""
    #: Why the step is left out (``LeftOut.reason``), "" when it is not.
    left_out: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "plugin": self.plugin,
            "kind": self.kind,
            "target": self.target,
            "version": self.version,
            "after": list(self.after),
            "requires": list(self.requires),
            "produces": list(self.produces),
            "condition": self.condition,
            "will_run": self.will_run,
            "reason": self.reason,
            "left_out": self.left_out,
        }


@dataclass
class WorkflowRunResult:
    """Every step's result, plus the views the publish flow had before workflows."""

    workflow: BoundWorkflow
    steps: list[StepResult] = field(default_factory=list)
    ignore: frozenset[str] = frozenset()
    warnings: list[str] = field(default_factory=list)
    output_dir: Path | None = None
    publish_version: int | None = None
    manifest: dict[str, Any] | None = None

    def result(self, step_id: str) -> StepResult:
        for r in self.steps:
            if r.step == step_id:
                return r
        raise KeyError(step_id)

    def _report(self, target: str) -> ValidationReport:
        checks = [
            r
            for r in self.steps
            if r.kind == "validator" and r.target == target and r.validation is not None
        ]
        return ValidationReport(
            results=[r.validation for r in checks if r.validation is not None],
            ignored=self.ignore,
            ignored_at=frozenset(
                i
                for i, r in enumerate(checks)
                if _named(r.step, r.plugin, self.ignore, self.workflow)
            ),
        )

    @property
    def report(self) -> ValidationReport:
        """The scene validators' results, as ``PublishRunner.validate`` gives them."""
        return self._report("scene")

    @property
    def package_report(self) -> ValidationReport:
        return self._report("package")

    @property
    def extractions(self) -> list[ExtractionOutcome]:
        """The extractors that ran, were skipped or are not available in this DCC."""
        return [
            ExtractionOutcome(r.plugin, r.state, list(r.elements), r.message, r.detail)
            for r in self.steps
            if r.kind == "extractor" and r.state != "blocked"
        ]

    @property
    def elements(self) -> list[tuple[str, Path]]:
        """``[(role, path)]`` for the engine to commit."""
        return [(e.role, Path(e.path)) for r in self.steps for e in r.elements]

    @property
    def blocking(self) -> list[StepResult]:
        return [r for r in self.steps if r.blocks]

    @property
    def veto(self) -> StepResult | None:
        """The action step whose hook stopped the publish, if one did."""
        return next((r for r in self.steps if r.vetoed), None)

    @property
    def failed(self) -> list[StepResult]:
        return [r for r in self.steps if r.state == "failed" and not r.ignored]

    @property
    def ok(self) -> bool:
        """No failure left standing, and something was written."""
        return not self.failed and bool(self.elements)

    def provenance(self) -> dict[str, Any]:
        """What a publish version records: the workflow's name, version and content
        hash, and every step's plugin pinned by version and source hash (a left-out
        step's too, when its plugin is loaded). A step that was skipped or is unavailable
        keeps its ``message``, which says why."""
        states = {r.step: r for r in self.steps}
        by_id: dict[str, BoundStep | LeftOut] = {s.id: s for s in self.workflow.steps}
        by_id.update((s.id, s) for s in self.workflow.left_out)
        steps = []
        for step in self.workflow.workflow.order():
            bound = by_id[step.id]
            entry = bound.identity()
            entry.pop("source", None)
            result = states.get(bound.id)
            entry["state"] = result.state if result is not None else "blocked"
            if result is not None and result.state in ("skipped", "unavailable") and result.message:
                entry["message"] = result.message
            if result is not None and result.cached:
                entry["cached"] = True
            if result is not None and result.settings and result.settings.get("sources"):
                # Values somebody set (studio, project, category, metadata, the artist),
                # each with its source; the rest are the plugin's defaults.
                entry["settings"] = {
                    key: {"value": _dotted(result.settings["values"], key), **source}
                    for key, source in sorted(result.settings["sources"].items())
                }
            steps.append(entry)
        workflow = self.workflow.workflow
        return {
            "name": workflow.name,
            "version": workflow.version,
            "hash": workflow.hash,
            "builtin": workflow.builtin,
            "steps": steps,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "workflow": self.provenance(),
            "ok": self.ok,
            "output_dir": None if self.output_dir is None else str(self.output_dir),
            "publish_version": self.publish_version,
            "steps": [r.to_dict() for r in self.steps],
            "warnings": list(self.warnings),
        }


class InProcessHost:
    """Runs each step's plugin in this process (inside the DCC for the bridge).

    A host implements ``run_step(step, plugin, context) -> StepResult``. A host that
    runs steps elsewhere would rebuild the plugin from ``step.identity()`` there and
    send back the result; validators' fix and select actions only exist in process.
    """

    name = "in_process"

    def run_step(self, step: BoundStep, plugin: Plugin, context: PluginContext) -> StepResult:
        if step.kind == "action":
            return run_action(step, context)
        if step.kind == "validator":
            result = plugin.run(context)  # type: ignore[attr-defined]
            return StepResult(
                step=step.id,
                plugin=plugin.name,
                kind="validator",
                target=step.target,
                state=_VALIDATION_STATES[result.state],
                message=result.message,
                detail=result.detail,
                validation=result,
            )
        assert context.output_dir is not None
        outcome = extract_with(plugin, context.output_dir, context)  # type: ignore[arg-type]
        return StepResult(
            step=step.id,
            plugin=plugin.name,
            kind="extractor",
            state=outcome.state,
            message=outcome.message,
            detail=outcome.detail,
            elements=list(outcome.elements) if outcome.state == "ok" else [],
        )


def run_action(step: BoundStep, context: PluginContext, dcc: str = "") -> StepResult:
    """Run an action step: its hook's ``pre`` with the publish so far (TM5-170). A veto, or
    a hook that cannot run, fails the step and blocks everything after it."""
    event = HookEvent(
        record_kind="publish_version",
        action="publish",
        phase="step",
        target_id=context.work_version_id,
        dcc=dcc or str(getattr(context.dcc, "name", "") or ""),
        info={
            "work": context.name,
            "category": context.category,
            "work_version_id": context.work_version_id,
            "number": context.publish_version,
            "step": step.id,
        },
        context=context,
    )
    try:
        run_pre(step.info, event)
    except Veto as veto:
        return StepResult(
            step.id, step.info.name, "action", "", "failed", str(veto), detail=veto.reason
        )
    return StepResult(step.id, step.info.name, "action", "", "ok")


def _dcc_label(dcc: str) -> str:
    """The DCC's name for a message, also when none is known (empty or ``*``)."""
    return dcc if dcc not in ("", "*") else "this DCC"


def _left_out_result(left: LeftOut, dcc: str) -> StepResult:
    if left.reason == "off":
        state, message = "skipped", "Switched off for this publish."
    else:
        state, message = "unavailable", f"Not available in {_dcc_label(dcc)}."
    return StepResult(left.id, left.step.plugin, left.kind, left.target, state, message)


def _named(step_id: str, plugin: str, ignore: frozenset[str], bound: BoundWorkflow) -> bool:
    """Whether ``ignore`` names this check. A name that is a check's step id means that step
    only, though the first step of a plugin usually has the plugin's own name."""
    return step_id in ignore or (
        plugin in ignore and not any(s.id == plugin for s in bound.steps if s.kind == "validator")
    )


def _skipped_writer(
    bound: BoundWorkflow,
    upstream: frozenset[str],
    missing: Iterable[str],
    on_purpose: set[str],
) -> str:
    """The label of the step whose skip explains the ``missing`` roles, or "" when a skip
    does not explain every one of them. Only a step in ``on_purpose`` (left out, or skipped
    before it ran) explains one; a step that ran, failed or was blocked does not."""
    first = ""
    for role in missing:
        writers = [(s.id, s.info.label) for s in bound.steps if role in s.produces]
        writers += [
            (s.id, s.info.label if s.info is not None else s.step.plugin)
            for s in bound.left_out
            if role in (s.produces or ())
        ]
        # What a step that is not loaded would have written may not be known: it may be
        # this role, unless the step is a validator, which writes nothing.
        writers += [
            (s.id, s.step.plugin)
            for s in bound.left_out
            if s.produces is None and s.kind != "validator"
        ]
        writers = [(step_id, label) for step_id, label in writers if step_id in upstream]
        if not writers or any(step_id not in on_purpose for step_id, _ in writers):
            return ""
        first = first or writers[0][1]
    return first


class _Output:
    """The output folder, asked for the first time a step needs it."""

    def __init__(self, directory, prepare, transport) -> None:
        self.directory: Path | None = Path(directory) if directory is not None else None
        self.number: int | None = None
        self.prepare = prepare
        self.transport = transport
        self.ready = False
        self.written: list[Path] = []
        self.flushed = False

    def get(self) -> tuple[Path, int | None]:
        if not self.ready:
            if self.directory is None:
                got = self.prepare()
                if isinstance(got, tuple):
                    self.directory, self.number = Path(got[0]), got[1]
                else:
                    self.directory = Path(got)
            assert self.directory is not None
            self.transport.before_write(self.directory)
            self.directory.mkdir(parents=True, exist_ok=True)
            self.ready = True
        assert self.directory is not None
        return self.directory, self.number

    def flush(self) -> None:
        if self.written and not self.flushed:
            self.transport.after_write(list(self.written))
        self.flushed = True


class WorkflowRunner(PublishRunner):
    """Run publish workflows for one DCC. Everything ``PublishRunner`` does still works.

    ``host`` runs each step (:class:`InProcessHost` by default).
    """

    def __init__(
        self,
        registry: PluginRegistry,
        dcc: str,
        *,
        host: InProcessHost | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(registry, dcc, **kwargs)
        self.host = host or InProcessHost()

    @classmethod
    def from_runner(cls, runner: PublishRunner) -> WorkflowRunner:
        """A workflow runner with the same plugins, DCC, transport and studio settings."""
        if isinstance(runner, WorkflowRunner):
            return runner
        return cls(
            runner.registry,
            runner.dcc,
            dcc_handler=runner.dcc_handler,
            transport=runner.transport,
            studio_settings=runner.studio_settings,
            plugin_settings=runner.plugin_settings,
        )

    # -- workflows ---------------------------------------------------------------

    def default_workflow(self) -> Workflow:
        """The built-in default for this DCC: today's validators-then-extractors order."""
        return default_workflow(self.registry, self.dcc)

    def bind(self, workflow: Workflow | BoundWorkflow | None = None) -> BoundWorkflow:
        """``workflow`` (the default when None) bound to this runner's plugins.
        Raises :class:`WorkflowError` when it would not run."""
        if isinstance(workflow, BoundWorkflow):
            return workflow
        return bind_workflow(workflow or self.default_workflow(), self.registry, self.dcc)

    def plan(
        self, workflow: Workflow | BoundWorkflow | None = None, context: PluginContext | None = None
    ) -> list[PlannedStep]:
        """A dry run: the steps in run order and whether each one's condition holds; a
        left-out step is listed as not running. Nothing runs and nothing is written."""
        bound = self.bind(workflow)
        context = context or self.context()
        edges = bound.workflow.edges()
        out = [self._planned_left_out(left, edges[left.id], bound.dcc) for left in bound.left_out]
        for step in bound.steps:
            condition = step.step.when
            will_run, reason = True, ""
            if condition is not None:
                try:
                    plugin = step.info.plugin()
                    settings = self._merged(
                        plugin, step, None, context, bound.workflow.builtin
                    ).values
                except Exception as exc:
                    will_run, reason = False, f"the plugin could not start: {exc}"
                else:
                    reason = self.unmet_condition(condition, context, settings)
                    will_run = not reason
            out.append(
                PlannedStep(
                    step=step.id,
                    plugin=step.info.name,
                    kind=step.kind,
                    target=step.target,
                    version=step.info.version,
                    after=edges[step.id],
                    requires=step.requires,
                    produces=step.produces,
                    condition=condition.describe() if condition is not None else "",
                    will_run=will_run,
                    reason=reason,
                )
            )
        position = {s.id: i for i, s in enumerate(bound.workflow.order())}
        return sorted(out, key=lambda planned: position[planned.step])

    @staticmethod
    def _planned_left_out(left: LeftOut, after: tuple[str, ...], dcc: str) -> PlannedStep:
        off = left.reason == "off"
        return PlannedStep(
            step=left.id,
            plugin=left.step.plugin,
            kind=left.kind,
            target=left.target,
            version=left.info.version if left.info is not None else "",
            after=after,
            requires=left.step.requires,
            produces=left.produces or (),
            condition=left.step.when.describe() if left.step.when is not None else "",
            will_run=False,
            reason="switched off for this publish"
            if off
            else f"not available in {_dcc_label(dcc)}",
            left_out=left.reason,
        )

    def run_workflow(
        self,
        workflow: Workflow | BoundWorkflow | None = None,
        context: PluginContext | None = None,
        *,
        output_dir: Path | str | None = None,
        prepare: Callable[[], Prepared] | None = None,
        ignore: Iterable[str] = (),
        stop_on_failed: bool = False,
        run_dir: RunDir | Path | str | None = None,
        scene_hash: str | None = None,
        progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> WorkflowRunResult:
        """Run ``workflow`` (the default when None) and return every step's result.

        ``progress`` hears ``{step, plugin, kind, state: "running"}`` before each step and
        the step's result (``StepResult.to_dict()`` plus ``detail``) after it, for a
        publish window's live rows; an exception it raises is logged and ignored. It hears
        a left-out step's result once, before the first step runs.

        ``ignore`` holds step ids or plugin names (every step of that plugin, unless a check
        has the name as its id) whose ignorable failures the artist chose to ignore.
        ``run_dir`` turns on resuming; ``scene_hash`` (the saved scene's content hash) lets
        steps that read the scene be reused, and without it they always run. Never raises
        for a plugin's sake; raises :class:`WorkflowError` when the workflow cannot run at all.
        """
        bound = self.bind(workflow)
        if output_dir is None and prepare is None and any(s.needs_output for s in bound.steps):
            raise WorkflowError(
                f"workflow {bound.workflow.name!r} writes a publish version; give an output folder"
            )
        context = context or self.context()
        ignore = frozenset(ignore)
        run = (
            RunDir(run_dir) if run_dir is not None and not isinstance(run_dir, RunDir) else run_dir
        )
        result = WorkflowRunResult(bound, ignore=ignore, warnings=[str(p) for p in bound.warnings])
        if run is not None:
            result.manifest = run.begin(self._manifest(bound, context, scene_hash))
        output = _Output(output_dir, prepare, self.transport)
        last_extractor = max(
            (i for i, s in enumerate(bound.steps) if s.kind == "extractor"), default=-1
        )
        produced: dict[str, list[ExtractedElement]] = {}
        hashes: dict[str, str] = {}
        by_id: dict[str, StepResult] = {}
        stopped: set[str] = set()
        #: The steps that did not run on purpose: only their skip travels (rule 4).
        on_purpose = {left.id for left in bound.left_out}

        def tell(event: dict[str, Any]) -> None:
            if progress is None:
                return
            try:
                progress(event)
            except Exception:  # noqa: BLE001 - a window's trouble never stops a publish
                _log.warning("publish progress listener failed", exc_info=True)

        for left in bound.left_out:
            outcome = _left_out_result(left, bound.dcc)
            by_id[left.id] = outcome
            result.steps.append(outcome)
            tell(dict(outcome.to_dict(), detail=outcome.detail))

        try:
            for index, step in enumerate(bound.steps):
                tell(
                    {
                        "step": step.id,
                        "plugin": step.info.name,
                        "kind": step.kind,
                        "state": "running",
                    }
                )
                outcome = self._step(
                    bound,
                    step,
                    context,
                    output,
                    produced,
                    hashes,
                    by_id,
                    stopped,
                    on_purpose,
                    ignore,
                    run,
                    scene_hash,
                    result.warnings,
                )
                if output.ready:
                    context = replace(
                        context,
                        output_dir=output.directory,
                        publish_version=(
                            output.number if output.number is not None else context.publish_version
                        ),
                    )
                by_id[step.id] = outcome
                result.steps.append(outcome)
                tell(dict(outcome.to_dict(), detail=outcome.detail))
                if outcome.kind == "extractor" and outcome.state == "ok":
                    produced[step.id] = list(outcome.elements)
                if stop_on_failed and outcome.kind == "validator" and outcome.state == "failed":
                    stopped.add(outcome.target)
                if index == last_extractor:
                    output.flush()
        finally:
            output.flush()
        result.output_dir = output.directory if output.ready else None
        result.publish_version = output.number
        return result

    # -- one step ------------------------------------------------------------------

    def _step(
        self,
        bound: BoundWorkflow,
        step: BoundStep,
        context: PluginContext,
        output: _Output,
        produced: Mapping[str, list[ExtractedElement]],
        hashes: dict[str, str],
        by_id: Mapping[str, StepResult],
        stopped: set[str],
        on_purpose: set[str],
        ignore: frozenset[str],
        run: RunDir | None,
        scene_hash: str | None,
        notes: list[str],
    ) -> StepResult:
        def result(state: str, message: str = "", **kwargs: Any) -> StepResult:
            return StepResult(
                step.id, step.info.name, step.kind, step.target, state, message, **kwargs
            )

        upstream = bound.ancestors[step.id]
        if step.kind == "validator" and step.target in stopped:
            return result("blocked", "Not run: validation stopped at the first failure.")
        blockers = [by_id[a] for a in upstream if by_id[a].blocks]
        if blockers and not (
            step.kind == "validator"
            and all(b.kind == "validator" and b.target == step.target for b in blockers)
        ):
            return result("blocked", f"Not run: {blockers[0].plugin} failed.")

        try:
            plugin = step.info.plugin()
            resolved = self._merged(plugin, step, notes, context, bound.workflow.builtin)
            settings = resolved.values
        except Exception as exc:
            message = f"{step.info.label} could not start: {exc}"
            detail = traceback.format_exc()
            validation = None
            if step.kind == "validator":
                validation = ValidationResult.failed(
                    message, plugin=step.info.name, detail=detail, ignorable=False
                )
            return result("failed", message, detail=detail, validation=validation)

        condition = step.step.when
        if condition is not None:
            reason = self.unmet_condition(condition, context, settings)
            if reason:
                on_purpose.add(step.id)
                return result("skipped", f"Skipped: {reason}.")

        available = [e for s in bound.steps if s.id in upstream for e in produced.get(s.id, ())]
        roles = {e.role for e in available}
        missing = [r for r in step.requires if r not in roles]
        if missing:
            writer = _skipped_writer(bound, upstream, missing, on_purpose)
            if writer:
                on_purpose.add(step.id)
                return result("skipped", f"Skipped: {writer} did not run.")
            message = "{} needs {}, which no earlier step wrote in this run.".format(
                step.info.label,
                ", ".join(repr(r) for r in missing),
            )
            validation = None
            if step.kind == "validator":
                validation = ValidationResult.failed(
                    message, plugin=step.info.name, ignorable=False
                )
            return result("failed", message, validation=validation)

        step_context = context.with_settings(settings)
        if step.needs_output:
            directory, number = output.get()
            step_context = replace(
                step_context,
                output_dir=directory,
                publish_version=number if number is not None else step_context.publish_version,
            )
        if step.target == "package" or step.kind == "action":
            elements = tuple(available)
        else:
            elements = tuple(e for e in available if e.role in step.requires)
        step_context = replace(step_context, elements=elements)

        inputs_hash = None
        if run is not None and step.kind != "action":  # a hook runs every time
            inputs_hash = self._inputs_hash(step, step_context, scene_hash, hashes, output)
            if inputs_hash is not None:
                reused = self._reuse(run, step, inputs_hash, output, hashes)
                if reused is not None:
                    reused.settings = resolved.to_dict()
                    return reused

        outcome = self.host.run_step(step, plugin, step_context)
        outcome.inputs_hash = inputs_hash
        outcome.settings = resolved.to_dict()
        if outcome.state == "failed" and outcome.validation is not None:
            outcome.ignored = outcome.validation.ignorable and _named(
                step.id, step.info.name, ignore, bound
            )
        if outcome.kind == "extractor":
            output.written.extend(Path(e.path) for e in outcome.elements)
        if run is not None:
            run.write_step(step.id, self._state(outcome, output, hashes))
        return outcome

    # -- settings and conditions -------------------------------------------------------

    def _merged(
        self,
        plugin: Plugin,
        step: BoundStep,
        notes: list[str] | None,
        context: PluginContext | None = None,
        builtin: bool = True,
    ) -> ResolvedPluginSettings:
        """The plugin's settings for this step, nearest last: its defaults, the studio's
        and the project's ``plugins`` settings, the step's own (the category's, or the
        workflow file's), the metadata bound to a setting, then what the artist set for
        this publish (TM5-169). Each value keeps its source."""
        layers = [
            *self.settings_layers(plugin.name),
            ("category" if builtin else "workflow", step.step.settings),
            (METADATA, None),
            ("artist", getattr(step.step, "run_settings", None)),
        ]
        resolved = resolve_settings(
            plugin.default_settings(),
            plugin.settings_schema(),
            layers,
            metadata=(context.metadata if context is not None else None),
            metadata_from=(context.metadata_from if context is not None else None),
        )
        for problem in resolved.warnings:
            warnings.warn(f"plugin {plugin.name!r}: {problem}", SettingsWarning, stacklevel=4)
            if notes is not None:
                notes.append(f"{plugin.name}: {problem}")
        return resolved

    def unmet_condition(
        self, condition: Condition, context: PluginContext, settings: Mapping[str, Any]
    ) -> str:
        """Why a step with this ``when`` does not run (``metadata mode is "anim"``), "" when
        the condition holds. ``settings`` are the step's resolved ones."""
        actual = self._condition_value(condition, context, settings)
        if condition.holds(actual):
            return ""
        return f"{_source(condition)} is {json.dumps(actual, default=str)}"

    def _condition_value(
        self, condition: Condition, context: PluginContext, settings: Mapping[str, Any]
    ) -> Any:
        if condition.source == "metadata":
            return (context.metadata or {}).get(condition.key)
        if condition.source == "setting":
            value: Any = settings
            for part in condition.key.split("."):
                if not isinstance(value, Mapping) or part not in value:
                    return None
                value = value[part]
            return value
        if condition.key == "dcc":
            return self.dcc
        return getattr(context, condition.key, None)

    # -- resuming ----------------------------------------------------------------------

    def _manifest(
        self, bound: BoundWorkflow, context: PluginContext, scene_hash: str | None
    ) -> dict[str, Any]:
        workflow = bound.workflow
        return {
            "schema_version": 1,
            "workflow": {
                "name": workflow.name,
                "version": workflow.version,
                "hash": workflow.hash,
                "builtin": workflow.builtin,
            },
            "dcc": self.dcc,
            "host": getattr(self.host, "name", type(self.host).__name__),
            "python": platform.python_version(),
            "platform": sys.platform,
            "tik_version": __version__,
            "context": {
                "category": context.category,
                "name": context.name,
                "metadata": _jsonable(dict(context.metadata or {})),
            },
            "scene_hash": scene_hash,
            "steps": [s.identity() for s in bound.steps],
        }

    def _inputs_hash(
        self,
        step: BoundStep,
        context: PluginContext,
        scene_hash: str | None,
        hashes: Mapping[str, str],
        output: _Output,
    ) -> str | None:
        """Everything the step can read, hashed; None when that cannot be pinned (no scene
        hash for a step that reads the scene, a plugin without a source file)."""
        if step.info.sha256 is None:
            return None
        if step.reads_scene and scene_hash is None:
            return None
        elements = []
        for e in context.elements:
            sha = hashes.get(str(Path(e.path)))
            if sha is None:
                return None
            elements.append([e.role, _relative(Path(e.path), output.directory), sha])
        data: dict[str, Any] = {
            "step": step.step.to_dict(),
            "plugin": {k: v for k, v in step.identity().items() if k not in ("origin", "source")},
            "settings": context.settings,
            "context": {
                "dcc": self.dcc,
                "category": context.category,
                "name": context.name,
                "metadata": dict(context.metadata or {}),
            },
            "scene": scene_hash if step.reads_scene else None,
            "elements": elements,
        }
        if step.needs_output and getattr(step.info.plugin, "uses_publish_version", True):
            data["publish_version"] = context.publish_version
        try:
            return canonical.content_hash(data)
        except (TypeError, ValueError):
            return None

    def _state(
        self, outcome: StepResult, output: _Output, hashes: dict[str, str]
    ) -> dict[str, Any]:
        state: dict[str, Any] = {
            "plugin": outcome.plugin,
            "kind": outcome.kind,
            "state": outcome.state,
            "message": outcome.message,
            "inputs_hash": outcome.inputs_hash,
        }
        if outcome.validation is not None:
            state["validation"] = outcome.validation.to_dict()
        elements = []
        for e in outcome.elements:
            path = Path(e.path)
            sha, size = hash_path(path)
            hashes[str(path)] = sha
            elements.append(
                {
                    "role": e.role,
                    "path": str(path.resolve()),
                    "rel": _relative(path, output.directory),
                    "sha256": sha,
                    "size": size,
                    "meta": _jsonable(dict(e.meta or {})),
                }
            )
        state["elements"] = elements
        return state

    def _reuse(
        self,
        run: RunDir,
        step: BoundStep,
        inputs_hash: str,
        output: _Output,
        hashes: dict[str, str],
    ) -> StepResult | None:
        """The step's last result when its inputs are unchanged and it succeeded."""
        saved = run.read_step(step.id)
        if not saved or saved.get("inputs_hash") != inputs_hash:
            return None
        if saved.get("state") not in ("ok", "warning"):
            return None
        if step.kind == "validator":
            raw = saved.get("validation") or {}
            state = ValidationState(raw.get("state", saved["state"]))
            validation = ValidationResult(
                state,
                str(raw.get("message", "")),
                tuple(raw.get("items", ())),
                plugin=step.info.name,
            )
            return StepResult(
                step.id,
                step.info.name,
                "validator",
                step.target,
                saved["state"],
                validation.message,
                validation=validation,
                cached=True,
                inputs_hash=inputs_hash,
            )
        directory = output.directory
        if directory is None:
            return None
        elements = []
        try:
            for item in saved.get("elements") or ():
                source = Path(item["path"])
                if not source.exists() or hash_path(source)[0] != item["sha256"]:
                    return None
                target = directory / item["rel"]
                if source.resolve() != target.resolve():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if source.is_dir():
                        shutil.copytree(str(source), str(target), dirs_exist_ok=True)
                    else:
                        shutil.copy2(str(source), str(target))
                hashes[str(target)] = item["sha256"]
                elements.append(
                    ExtractedElement(item["role"], target, dict(item.get("meta") or {}))
                )
        except (OSError, KeyError, TypeError, ValueError):
            return None
        if not elements:
            return None
        output.written.extend(Path(e.path) for e in elements)
        return StepResult(
            step.id,
            step.info.name,
            "extractor",
            "",
            "ok",
            "Reused from the last run: inputs unchanged.",
            elements=elements,
            cached=True,
            inputs_hash=inputs_hash,
        )


def _source(condition: Condition) -> str:
    return f"{condition.source} {condition.key}"


def _relative(path: Path, directory: Path | None) -> str:
    if directory is not None:
        try:
            return path.resolve().relative_to(directory.resolve()).as_posix()
        except ValueError:
            pass
    return path.name


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _dotted(values: Mapping[str, Any], key: str) -> Any:
    """``values["Animation"]["start_frame"]`` for ``"Animation.start_frame"``."""
    current: Any = values
    for part in key.split("."):
        if not isinstance(current, Mapping):
            return None
        current = current.get(part)
    return current
