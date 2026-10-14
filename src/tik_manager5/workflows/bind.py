"""Bind a workflow's steps to plugin classes, and expand the built-in default.

Binding answers, before anything runs: is every plugin installed for this DCC,
is its kind clear, and does every step get the element roles it requires from a
step that runs before it? :func:`check_workflow` collects every problem;
:func:`bind_workflow` raises :class:`WorkflowError` when one is an error.

Python 3.9 syntax: the DCC bridge imports this package.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from tik_manager5.plugins.registry import PluginInfo, PluginRegistry
from tik_manager5.workflows.model import (
    DEFAULT_NAME,
    STEP_KINDS,
    Problem,
    Step,
    Workflow,
    WorkflowError,
    check_structure,
    check_wiring,
    step_id_for,
)

__all__ = [
    "BoundStep",
    "BoundWorkflow",
    "default_workflow",
    "category_workflow",
    "CATEGORY_WORKFLOW",
    "check_workflow",
    "bind_workflow",
    "plugin_produces",
]


@dataclass(frozen=True)
class BoundStep:
    """A step and the installed plugin that runs it."""

    step: Step
    info: PluginInfo
    requires: tuple[str, ...]
    produces: tuple[str, ...]

    @property
    def id(self) -> str:
        return self.step.id

    @property
    def kind(self) -> str:
        return self.info.kind

    @property
    def target(self) -> str:
        """``scene`` or ``package`` for a validator, ``""`` for an extractor."""
        if self.info.kind != "validator":
            return ""
        return str(getattr(self.info.plugin, "target", "scene") or "scene")

    @property
    def reads_scene(self) -> bool:
        """Scene validators and extractors read the open scene."""
        return self.kind == "extractor" or self.target == "scene"

    @property
    def needs_output(self) -> bool:
        """Extractors write the package; package validators read it."""
        return self.kind == "extractor" or self.target == "package"

    def identity(self) -> dict[str, Any]:
        """What pins this step's plugin: enough to tell later exactly which code ran."""
        return {
            "id": self.step.id,
            "kind": self.info.kind,
            "plugin": self.info.name,
            "dcc": self.info.dcc,
            "version": self.info.version,
            "api_version": self.info.api_version,
            "sha256": self.info.sha256,
            "origin": self.info.origin,
            "source": self.info.source,
        }


@dataclass(frozen=True)
class BoundWorkflow:
    """A workflow whose every step has a plugin, in run order, ready to run."""

    workflow: Workflow
    dcc: str
    steps: tuple[BoundStep, ...]
    ancestors: Mapping[str, frozenset[str]]
    warnings: tuple[Problem, ...] = ()

    def step(self, step_id: str) -> BoundStep:
        for s in self.steps:
            if s.id == step_id:
                return s
        raise KeyError(step_id)


def plugin_produces(info: PluginInfo) -> tuple[str, ...]:
    """The roles a plugin declares it writes: ``produces``, else an extractor's ``role``."""
    declared = tuple(getattr(info.plugin, "produces", ()) or ())
    if declared:
        return declared
    if info.kind == "extractor":
        role = getattr(info.plugin, "role", "") or info.name
        return (str(role),)
    return ()


def default_workflow(registry: PluginRegistry, dcc: str | None) -> Workflow:
    """Today's behaviour as a workflow: every scene validator enabled by default, then
    every extractor, then every package validator enabled by default, in load order,
    one after the other.

    A plugin name loaded both for this DCC and for any DCC runs once, as the DCC's
    own (the one ``PluginRegistry.get`` picks).
    """
    steps: list[Step] = []
    taken: list[str] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, info: PluginInfo) -> None:
        if (kind, info.name) in seen:
            return
        seen.add((kind, info.name))
        if registry.get(kind, info.name, dcc).plugin is not info.plugin:
            info = registry.get(kind, info.name, dcc)
        step_id = step_id_for(info.name, taken)
        taken.append(step_id)
        steps.append(Step(id=step_id, plugin=info.name, kind=kind))

    validators = [
        i
        for i in registry.plugins("validator", dcc)
        if getattr(i.plugin, "enabled_by_default", True)
    ]
    for info in validators:
        if getattr(info.plugin, "target", "scene") == "scene":
            add("validator", info)
    for info in registry.plugins("extractor", dcc):
        add("extractor", info)
    for info in validators:
        if getattr(info.plugin, "target", "scene") == "package":
            add("validator", info)
    return Workflow(
        name=DEFAULT_NAME,
        steps=tuple(steps),
        label="Default",
        description="Every scene validator, then every extractor, then every package "
        "validator (the publish before workflows existed).",
        dcc=dcc or "*",
        builtin=True,
    )


#: The name of a workflow built from a category's definition.
CATEGORY_WORKFLOW = "category"

#: Extractors a category's publish falls back to when none it lists runs in this DCC.
SCENE_EXTRACTORS = ("source", "scene")


def category_workflow(
    registry: PluginRegistry, dcc: str | None, category: str, definition: Mapping[str, Any]
) -> Workflow | None:
    """The publish a category's definition describes (TM4's category definitions): its
    ``validations`` in order, then its ``extracts`` in order, then every package
    validator enabled by default, each with the category's ``settings`` for it on top of
    the project's. None when the definition lists neither.

    Plugins this DCC does not have are left out (the publish records a missing validator
    as unavailable). When none of the listed extracts runs here, the scene itself is
    published (``source``, else ``scene``), as TM4 always published the scene; with
    neither, every extractor loaded here runs.
    """
    validations = definition.get("validations")
    extracts = definition.get("extracts")
    if validations is None and extracts is None:
        return None
    steps: list[Step] = []
    taken: list[str] = []
    #: The category's own settings per plugin (an Fx alembic's frame range, say).
    overrides = definition.get("settings") or {}

    def add(kind: str, name: str, target: str = "scene") -> bool:
        try:
            info = registry.get(kind, name, dcc)
        except KeyError:
            return False
        if kind == "validator" and getattr(info.plugin, "target", "scene") != target:
            return False
        step_id = step_id_for(info.name, taken)
        taken.append(step_id)
        steps.append(
            Step(id=step_id, plugin=info.name, kind=kind, settings=dict(overrides.get(name) or {}))
        )
        return True

    for name in validations or ():
        add("validator", str(name))
    added = [add("extractor", str(name)) for name in extracts or ()]
    if not any(added) and not any(add("extractor", name) for name in SCENE_EXTRACTORS):
        for info in registry.plugins("extractor", dcc):
            add("extractor", info.name)
    for info in registry.plugins("validator", dcc):
        if getattr(info.plugin, "target", "scene") == "package" and getattr(
            info.plugin, "enabled_by_default", True
        ):
            add("validator", info.name, "package")
    return Workflow(
        name=CATEGORY_WORKFLOW,
        steps=tuple(steps),
        label=f"{category} category",
        description=f"The validations and extracts the {category} category lists.",
        dcc=dcc or "*",
        builtin=True,
    )


def _resolve(
    step: Step, registry: PluginRegistry, dcc: str | None
) -> tuple[PluginInfo | None, Problem | None]:
    kinds = (step.kind,) if step.kind else STEP_KINDS
    found = []
    for kind in kinds:
        try:
            found.append(registry.get(kind, step.plugin, dcc))
        except KeyError:
            continue
    if len(found) == 1:
        return found[0], None
    if len(found) > 1:
        return None, Problem(
            "ambiguous_plugin",
            f'both a validator and an extractor are called {step.plugin!r}; add "kind" to the step',
            step.id,
        )
    what = step.kind or "validator or extractor"
    where = f" for {dcc}" if dcc else ""
    return None, Problem(
        "unknown_plugin", f"no {what} named {step.plugin!r} is installed{where}", step.id
    )


def check_workflow(
    workflow: Workflow, registry: PluginRegistry | None = None, dcc: str | None = None
) -> list[Problem]:
    """Every problem with ``workflow``: its graph, and with a registry, its plugins and
    wiring. Without a registry only what the file itself says is checked."""
    problems = check_structure(workflow)
    if any(p.is_error for p in problems):
        return problems
    if dcc and workflow.dcc not in ("", "*") and workflow.dcc.lower() != dcc.lower():
        problems.append(Problem("wrong_dcc", f"the workflow is for {workflow.dcc}, not {dcc}"))
    if dcc is None and workflow.dcc not in ("", "*"):
        dcc = workflow.dcc
    produces: dict[str, tuple[str, ...] | None] = {}
    requires: dict[str, tuple[str, ...]] = {}
    extractors = 0
    for step in workflow.steps:
        info = None
        if registry is not None:
            info, problem = _resolve(step, registry, dcc)
            if problem is not None:
                problems.append(problem)
        if info is not None:
            extractors += info.kind == "extractor"
            declared = plugin_produces(info)
            needed = tuple(getattr(info.plugin, "requires", ()) or ())
        else:
            declared = None if step.kind != "validator" else ()
            needed = ()
        produces[step.id] = step.produces if step.produces is not None else declared
        requires[step.id] = tuple(dict.fromkeys(needed + step.requires))
    conditional = {s.id: s.when is not None for s in workflow.steps}
    problems.extend(check_wiring(workflow, produces, requires, conditional))
    if registry is not None and not extractors and not workflow.builtin:
        problems.append(
            Problem(
                "no_extractor",
                "no step writes files; a publish version needs at least one element",
                severity="warning",
            )
        )
    return problems


def bind_workflow(workflow: Workflow, registry: PluginRegistry, dcc: str | None) -> BoundWorkflow:
    """The workflow with a plugin per step, in run order. Raises :class:`WorkflowError`
    listing every error when it would not run."""
    problems = check_workflow(workflow, registry, dcc)
    if any(p.is_error for p in problems):
        raise WorkflowError(f"workflow {workflow.name!r} cannot run", problems)
    run_dcc = dcc or (workflow.dcc if workflow.dcc not in ("", "*") else None)
    bound = []
    for step in workflow.order():
        info, _problem = _resolve(step, registry, run_dcc)
        assert info is not None
        needed = tuple(getattr(info.plugin, "requires", ()) or ())
        bound.append(
            BoundStep(
                step=step,
                info=info,
                requires=tuple(dict.fromkeys(needed + step.requires)),
                produces=step.produces if step.produces is not None else plugin_produces(info),
            )
        )
    return BoundWorkflow(
        workflow=workflow,
        dcc=dcc or workflow.dcc,
        steps=tuple(bound),
        ancestors=workflow.ancestors(),
        warnings=tuple(p for p in problems if not p.is_error),
    )
