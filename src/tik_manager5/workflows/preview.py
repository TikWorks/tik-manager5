"""What a workflow does in one DCC, worked out from the installed plugins without running it.

For the publish graph editor: picking a DCC greys out the steps that would not run there.
:func:`preview_workflow` describes the workflow a publish from that DCC would run, with the
scene fallback and the automatic hooks, and follows the runner's own rule for the skips that
travel (``docs/decisions/0019-publish-graph.md``).

Python 3.9 syntax: the DCC bridge imports this package.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from tik_manager5.plugins.registry import PluginRegistry
from tik_manager5.workflows.bind import bind_workflow, hook_stage, with_hooks, with_scene_fallback
from tik_manager5.workflows.model import Workflow
from tik_manager5.workflows.runner import _skipped_writer

__all__ = ["WorkflowPreview", "preview_workflow"]


@dataclass(frozen=True)
class WorkflowPreview:
    """What a workflow does in ``dcc``. ``unavailable`` and ``skipped`` name steps of the
    workflow as given, in run order; what a publish adds to it is in ``fallback`` and
    ``added``."""

    dcc: str
    #: Steps whose plugin this DCC does not have.
    unavailable: tuple[str, ...] = ()
    #: Steps a skip reaches down the wires.
    skipped: tuple[str, ...] = ()
    #: The scene extractor published because no extract of the workflow runs here, else "".
    fallback: str = ""
    #: The hooks a publish adds: ``{"plugin", "label", "stage"}`` each.
    added: tuple[dict[str, str], ...] = ()
    #: What :func:`with_scene_fallback` says it added.
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "dcc": self.dcc,
            "unavailable": list(self.unavailable),
            "skipped": list(self.skipped),
            "fallback": self.fallback,
            "added": [dict(hook) for hook in self.added],
            "notes": list(self.notes),
        }


def preview_workflow(workflow: Workflow, registry: PluginRegistry, dcc: str) -> WorkflowPreview:
    """What a publish from ``dcc`` that runs ``workflow`` does, without running anything.

    Conditions are not evaluated: a step with a ``when`` counts as running, and a running
    extractor counts as writing every role it declares. Raises :class:`WorkflowError` when
    the workflow cannot be bound, as :func:`bind_workflow` does.
    """
    with_scene, notes = with_scene_fallback(workflow, registry, dcc)
    complete, _hook_notes = with_hooks(with_scene, registry, dcc)
    bound = bind_workflow(complete, registry, dcc)

    own = {s.id for s in workflow.steps}
    with_scene_ids = {s.id for s in with_scene.steps}
    hooks = [
        registry.get("hook", s.plugin, dcc) for s in complete.steps if s.id not in with_scene_ids
    ]

    unavailable = {left.id for left in bound.left_out if left.reason == "unavailable"}
    # The runner's ``on_purpose``. Steps come in run order, so one pass carries a skip all
    # the way down.
    not_run = {left.id for left in bound.left_out}
    for step in bound.steps:
        upstream = bound.ancestors[step.id]
        written = {
            role
            for s in bound.steps
            if s.kind == "extractor" and s.id in upstream and s.id not in not_run
            for role in s.produces
        }
        missing = [role for role in step.requires if role not in written]
        if _skipped_writer(bound, upstream, missing, not_run):
            not_run.add(step.id)

    order = [s.id for s in complete.order() if s.id in own]
    return WorkflowPreview(
        dcc=dcc,
        unavailable=tuple(i for i in order if i in unavailable),
        skipped=tuple(i for i in order if i in not_run and i not in unavailable),
        fallback=next((s.plugin for s in with_scene.steps if s.id not in own), ""),
        added=tuple(
            {"plugin": info.name, "label": info.label, "stage": hook_stage(info)} for info in hooks
        ),
        notes=tuple(notes),
    )
