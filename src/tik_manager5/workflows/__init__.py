"""Publish workflows: which validators and extractors a publish runs, in what order.

A workflow is an ordered list of steps in a JSON file in the project's metadata
folder (``<metadata root>/workflows/<name>.json``). Each step runs one plugin;
the workflow says what and in what order, the plugin's Python says how. See
``docs/decisions/0006-publish-workflows.md``.

- :mod:`tik_manager5.workflows.model`: the file format, parsing, the graph and its checks.
- :mod:`tik_manager5.workflows.bind`: binding steps to installed plugins; the built-in default.
- :mod:`tik_manager5.workflows.convert`: a category's lists as a workflow file.
- :mod:`tik_manager5.workflows.library`: workflow files in a project, and selection.
- :mod:`tik_manager5.workflows.selection`: choosing a workflow, and who uses one (engine side,
  so not imported here).
- :mod:`tik_manager5.workflows.runner`: :class:`WorkflowRunner`, the one runner.
- :mod:`tik_manager5.workflows.preview`: what a workflow does in one DCC, without running it.
- :mod:`tik_manager5.workflows.runs`: run directories, for resuming a failed publish.

Standard library only, and Python 3.9 syntax: the DCC bridge imports it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tik_manager5.workflows.bind import (
    CATEGORY_WORKFLOW,
    BoundStep,
    BoundWorkflow,
    LeftOut,
    bind_workflow,
    category_workflow,
    check_workflow,
    default_workflow,
    plugin_produces,
    with_hooks,
    with_scene_fallback,
)
from tik_manager5.workflows.convert import workflow_from_category
from tik_manager5.workflows.library import (
    LAYOUT_SUFFIX,
    WORKFLOW_KEY,
    WORKFLOWS_DIR,
    Selection,
    WorkflowLibrary,
    select_name,
)
from tik_manager5.workflows.model import (
    DEFAULT_NAME,
    SCHEMA_VERSION,
    Condition,
    Problem,
    Step,
    Workflow,
    WorkflowConflict,
    WorkflowError,
    loads_workflow,
    parse_workflow,
)
from tik_manager5.workflows.preview import WorkflowPreview, preview_workflow
from tik_manager5.workflows.runner import (
    InProcessHost,
    PlannedStep,
    StepResult,
    WorkflowRunner,
    WorkflowRunResult,
    run_action,
    step_reason,
)
from tik_manager5.workflows.runs import RUNS_ENV, RunDir, default_runs_root

__all__ = [
    "SCHEMA_VERSION",
    "DEFAULT_NAME",
    "WORKFLOW_KEY",
    "WORKFLOWS_DIR",
    "LAYOUT_SUFFIX",
    "RUNS_ENV",
    "Problem",
    "WorkflowError",
    "WorkflowConflict",
    "Condition",
    "Step",
    "Workflow",
    "parse_workflow",
    "loads_workflow",
    "BoundStep",
    "BoundWorkflow",
    "LeftOut",
    "CATEGORY_WORKFLOW",
    "category_workflow",
    "workflow_from_category",
    "default_workflow",
    "check_workflow",
    "bind_workflow",
    "plugin_produces",
    "WorkflowPreview",
    "preview_workflow",
    "Selection",
    "WorkflowLibrary",
    "select_name",
    "library_for",
    "StepResult",
    "PlannedStep",
    "WorkflowRunResult",
    "InProcessHost",
    "WorkflowRunner",
    "RunDir",
    "default_runs_root",
    "with_hooks",
    "with_scene_fallback",
    "run_action",
    "step_reason",
]


def library_for(engine: Any) -> WorkflowLibrary:
    """The workflow folder of an engine's project: ``<metadata root>/workflows``.

    The metadata root is the store's folder (``FileStore.root``), else
    ``<project root>/.tik``.
    """
    root = getattr(engine.store, "root", None)
    if root is None:
        root = Path(engine.project_root) / ".tik"
    return WorkflowLibrary.for_metadata_root(root)
