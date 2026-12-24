"""Bind a workflow's steps to plugin classes, and expand the built-in default.

Binding answers, before anything runs: is every plugin installed for this DCC,
is its kind clear, and does every step get the element roles it requires from a
step that runs before it? :func:`check_workflow` collects every problem;
:func:`bind_workflow` raises :class:`WorkflowError` when one is an error. A step
whose plugin this DCC does not have is a warning: it is left out (:class:`LeftOut`).

Python 3.9 syntax: the DCC bridge imports this package.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from tik_manager5.plugins.api import Hook
from tik_manager5.plugins.registry import PluginInfo, PluginRegistry
from tik_manager5.workflows.model import (
    DEFAULT_NAME,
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
    "LeftOut",
    "default_workflow",
    "category_workflow",
    "CATEGORY_WORKFLOW",
    "check_workflow",
    "bind_workflow",
    "plugin_produces",
    "runs_in_every_publish",
    "hook_stage",
    "with_hooks",
    "with_scene_fallback",
    "registry_kind",
]


def registry_kind(step_kind: str) -> str:
    """The registry's kind for a step kind: an ``action`` step runs a ``hook`` plugin."""
    return "hook" if step_kind == "action" else step_kind


def step_kind(plugin_kind: str) -> str:
    """The step kind a plugin kind runs as: a hook is an ``action`` step."""
    return "action" if plugin_kind == "hook" else plugin_kind


def _plugin_target(info: PluginInfo) -> str:
    """``scene`` or ``package`` for a validator plugin, ``""`` for any other."""
    if info.kind != "validator":
        return ""
    return str(getattr(info.plugin, "target", "scene") or "scene")


def _plugin_identity(step: Step, info: PluginInfo) -> dict[str, Any]:
    return {
        "id": step.id,
        "kind": step_kind(info.kind),
        "plugin": info.name,
        "dcc": info.dcc,
        "version": info.version,
        "api_version": info.api_version,
        "sha256": info.sha256,
        "origin": info.origin,
        "source": info.source,
    }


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
        """``validator``, ``extractor`` or ``action`` (a hook plugin, TM5-170)."""
        return step_kind(self.info.kind)

    @property
    def target(self) -> str:
        """``scene`` or ``package`` for a validator, ``""`` for an extractor."""
        return _plugin_target(self.info)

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
        return _plugin_identity(self.step, self.info)


@dataclass(frozen=True)
class LeftOut:
    """A step that does not run in this publish. ``reason`` is ``"unavailable"`` (this DCC
    does not have its plugin) or ``"off"`` (switched off for this publish). ``info`` is None
    when the plugin is not loaded; ``produces`` is None when what the step would have
    written is not known."""

    step: Step
    reason: str
    info: PluginInfo | None
    produces: tuple[str, ...] | None

    @property
    def id(self) -> str:
        return self.step.id

    @property
    def kind(self) -> str:
        """As :attr:`BoundStep.kind`; ``""`` when neither the plugin nor the step says."""
        return step_kind(self.info.kind) if self.info is not None else self.step.kind

    @property
    def target(self) -> str:
        """As :attr:`BoundStep.target`; ``""`` when the plugin is not loaded."""
        return _plugin_target(self.info) if self.info is not None else ""

    def identity(self) -> dict[str, Any]:
        """As :meth:`BoundStep.identity`, as far as it is known."""
        if self.info is not None:
            return _plugin_identity(self.step, self.info)
        return {"id": self.step.id, "kind": self.kind, "plugin": self.step.plugin}


@dataclass(frozen=True)
class BoundWorkflow:
    """A workflow ready to run: ``steps`` have a plugin and run, in run order; ``left_out``
    are the others, in the same order. ``ancestors`` covers both."""

    workflow: Workflow
    dcc: str
    steps: tuple[BoundStep, ...]
    ancestors: Mapping[str, frozenset[str]]
    warnings: tuple[Problem, ...] = ()
    left_out: tuple[LeftOut, ...] = ()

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

#: Extractors a publish falls back to when no extract of its category or workflow file runs
#: in this DCC.
SCENE_EXTRACTORS = ("source", "scene")


def category_workflow(
    registry: PluginRegistry, dcc: str | None, category: str, definition: Mapping[str, Any]
) -> Workflow | None:
    """The publish a category's definition describes (TM4's category definitions): its
    ``validations`` in order, then its ``extracts`` in order, then the package validators
    it lists (in its order), then every other package validator enabled by default, each
    with the category's ``settings`` for it on top of the project's. None when the
    definition lists neither.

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

    #: Package validators the category lists: they run after the extracts, in its order,
    #: whether or not they are enabled by default.
    listed_package: list[str] = []
    for name in validations or ():
        if not add("validator", str(name)) and _is_package_validator(registry, str(name), dcc):
            listed_package.append(str(name))
    added = [add("extractor", str(name)) for name in extracts or ()]
    if not any(added) and not any(add("extractor", name) for name in SCENE_EXTRACTORS):
        for info in registry.plugins("extractor", dcc):
            add("extractor", info.name)
    for name in listed_package:
        add("validator", name, "package")
    for info in registry.plugins("validator", dcc):
        if (
            getattr(info.plugin, "target", "scene") == "package"
            and getattr(info.plugin, "enabled_by_default", True)
            and info.name not in listed_package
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


def _is_package_validator(registry: PluginRegistry, name: str, dcc: str | None) -> bool:
    try:
        info = registry.get("validator", name, dcc)
    except KeyError:
        return False
    return getattr(info.plugin, "target", "scene") == "package"


def _resolve(
    step: Step, registry: PluginRegistry, dcc: str | None
) -> tuple[PluginInfo | None, Problem | None]:
    # Without a kind: a validator or an extractor, else a hook (an action step).
    kinds = (step.kind,) if step.kind else ("validator", "extractor")
    found = []
    for kind in kinds:
        try:
            found.append(registry.get(registry_kind(kind), step.plugin, dcc))
        except KeyError:
            continue
    if not found and not step.kind:
        try:
            found.append(registry.get("hook", step.plugin, dcc))
        except KeyError:
            pass
    if len(found) == 1:
        return found[0], None
    if len(found) > 1:
        return None, Problem(
            "ambiguous_plugin",
            f'both a validator and an extractor are called {step.plugin!r}; add "kind" to the step',
            step.id,
        )
    what = {"action": "hook"}.get(step.kind, step.kind) or "validator or extractor"
    where = f" for {dcc}" if dcc else ""
    return None, Problem(
        "unknown_plugin",
        f"no {what} named {step.plugin!r} is installed{where}",
        step.id,
        "warning",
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
    """The workflow with a plugin per step, in run order. A step switched off, or whose
    plugin this DCC does not have, goes in ``left_out``. Raises :class:`WorkflowError`
    listing every error when it would not run."""
    problems = check_workflow(workflow, registry, dcc)
    if any(p.is_error for p in problems):
        raise WorkflowError(f"workflow {workflow.name!r} cannot run", problems)
    run_dcc = dcc or (workflow.dcc if workflow.dcc not in ("", "*") else None)
    bound = []
    left_out = []
    for step in workflow.order():
        info, _problem = _resolve(step, registry, run_dcc)
        if step.off or info is None:
            produces = step.produces
            if produces is None and info is not None:
                produces = plugin_produces(info)
            left_out.append(LeftOut(step, "off" if step.off else "unavailable", info, produces))
            continue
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
        left_out=tuple(left_out),
    )


def with_scene_fallback(
    workflow: Workflow, registry: PluginRegistry, dcc: str | None
) -> tuple[Workflow, list[str]]:
    """``workflow`` with a step that publishes the scene (``source``, else ``scene``) when
    it is a workflow file and no extract step of it runs in this DCC, as a category's
    publish does (:func:`category_workflow`). Unchanged when no scene extractor is loaded.

    When none of the extracts it lists is loaded, the step waits for what those extracts
    waited for, and the steps right after one of them wait for it too, so a package
    validator sees the scene file. A step that the scene step itself waits for (one between
    two of the extracts, say) stays as it is: it cannot wait for it as well.

    When it lists no extract, every loaded package validator waits for the scene step, which
    waits for the end of every branch, leaving out the package validators and what runs
    after one.

    Returns the workflow and what was added, for the artist's details.
    """
    if workflow.builtin:
        return workflow, []
    extracts = [s for s in workflow.steps if _is_extractor(s, registry, dcc)]
    if any(_has_extractor(registry, s.plugin, dcc) for s in extracts):
        return workflow, []
    scene = next((n for n in SCENE_EXTRACTORS if _has_extractor(registry, n, dcc)), None)
    if scene is None:
        return workflow, []
    edges = workflow.edges()
    if extracts:
        missing = {s.id for s in extracts}
        after = [parent for s in extracts for parent in edges[s.id]]
        followers = {s.id for s in workflow.steps if missing.intersection(edges[s.id])} - missing
        note = (
            f"None of this workflow's extracts is available in {dcc}: the scene file is published."
        )
    else:
        followers = {s.id for s in workflow.steps if _checks_package(s, registry, dcc)}
        ancestors = workflow.ancestors()
        others = [
            s.id
            for s in workflow.steps
            if s.id not in followers and not followers.intersection(ancestors[s.id])
        ]
        followed = {parent for i in others for parent in edges[i]}
        after = [i for i in others if i not in followed]
        note = "This workflow lists no extract: the scene file is published."
    step = Step(
        id=step_id_for(scene, [s.id for s in workflow.steps]),
        plugin=scene,
        kind="extractor",
        after=tuple(dict.fromkeys(after)),
    )
    followers -= _upstream(edges, after)
    steps = [
        replace(s, after=(*edges[s.id], step.id)) if s.id in followers else s
        for s in workflow.steps
    ]
    return replace(workflow, steps=(*steps, step)), [note]


def _upstream(edges: Mapping[str, tuple[str, ...]], step_ids: Iterable[str]) -> set[str]:
    """``step_ids`` and every step they run after, directly or through others."""
    found: set[str] = set()
    pending = list(step_ids)
    while pending:
        step_id = pending.pop()
        if step_id not in found:
            found.add(step_id)
            pending.extend(edges.get(step_id, ()))
    return found


def _checks_package(step: Step, registry: PluginRegistry, dcc: str | None) -> bool:
    """Whether ``step`` runs a package validator that is loaded for this DCC."""
    info, _problem = _resolve(step, registry, dcc)
    return info is not None and _plugin_target(info) == "package"


def runs_in_every_publish(info: PluginInfo) -> bool:
    """Whether :func:`with_hooks` adds this hook plugin to a workflow that does not list it:
    it hears publishes and has a ``pre``."""
    plugin = info.plugin
    return plugin.subscribes("publish_version", "publish") and plugin.pre is not Hook.pre


def hook_stage(info: PluginInfo) -> str:
    """Where :func:`with_hooks` puts a hook plugin: ``before_extract`` or ``after_extract``."""
    stage = getattr(info.plugin, "stage", "before_extract")
    return "after_extract" if stage == "after_extract" else "before_extract"


def with_hooks(
    workflow: Workflow, registry: PluginRegistry, dcc: str | None
) -> tuple[Workflow, list[str]]:
    """``workflow`` with an ``action`` step for every pre-publish hook it does not list yet
    (TM5-170), so a studio's hook runs in every publish and is pinned in its provenance.

    In a built-in workflow (a plain chain) a hook goes where its ``stage`` says: before the
    first extractor, or after the last one. A workflow file gets the missing ones at its
    start (``before_extract``; every branch waits for them) or its end (``after_extract``;
    they wait for every branch).
    Returns the workflow and what was added, for the artist's details.
    """
    listed = {s.plugin for s in workflow.steps if registry_kind(s.kind) in ("", "hook")}
    missing = []
    for info in registry.plugins("hook", dcc):
        if info.name in listed or not runs_in_every_publish(info):
            continue
        listed.add(info.name)
        missing.append(info)
    if not missing:
        return workflow, []
    steps = list(workflow.steps)
    taken = [s.id for s in steps]
    extractors = [i for i, s in enumerate(steps) if _is_extractor(s, registry, dcc)]
    first = extractors[0] if extractors and workflow.builtin else 0
    last = extractors[-1] + 1 if extractors and workflow.builtin else len(steps)
    before, after = [], []
    for info in missing:
        step_id = step_id_for(info.name, taken)
        taken.append(step_id)
        step = Step(id=step_id, plugin=info.name, kind="action")
        if hook_stage(info) == "after_extract":
            after.append(step)
        else:
            before.append(step)
    if before and not workflow.builtin:
        # A step with its own ``after`` (``[]`` starts a branch) does not follow the hooks
        # put at the start; it waits for them too, so a veto stops every branch before a
        # number is claimed. The hooks are a plain chain: the last one follows them all.
        gate = before[-1].id
        steps = [s if s.after is None else replace(s, after=(gate, *s.after)) for s in steps]
    if after and not workflow.builtin:
        # The first hook at the end follows every branch's last step, so it sees every
        # element and waits for every branch; the others chain on it.
        parents = {p for ps in workflow.edges().values() for p in ps}
        sinks = tuple(s.id for s in workflow.steps if s.id not in parents)
        if sinks:
            after[0] = replace(after[0], after=sinks)
    steps = steps[:first] + before + steps[first:last] + after + steps[last:]
    added = [f"Hook {s.plugin} runs as step {s.id}." for s in before + after]
    return replace(workflow, steps=tuple(steps)), added


def _is_extractor(step: Step, registry: PluginRegistry, dcc: str | None) -> bool:
    if step.kind:
        return step.kind == "extractor"
    return _has_extractor(registry, step.plugin, dcc)


def _has_extractor(registry: PluginRegistry, name: str, dcc: str | None) -> bool:
    try:
        registry.get("extractor", name, dcc)
    except KeyError:
        return False
    return True
