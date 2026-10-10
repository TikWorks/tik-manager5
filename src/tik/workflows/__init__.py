"""Publish workflows: which validators and extractors a publish runs, in what order.

A workflow is an ordered list of steps in a JSON file in the project's metadata
folder (``<metadata root>/workflows/<name>.json``). Each step runs one plugin;
the workflow says what and in what order, the plugin's Python says how. See
``docs/decisions/0006-publish-workflows.md``.

- :mod:`tik.workflows.model`: the file format, parsing, the graph and its checks.
- :mod:`tik.workflows.bind`: binding steps to installed plugins; the built-in default.
- :mod:`tik.workflows.library`: workflow files in a project, and selection.
- :mod:`tik.workflows.runner`: :class:`WorkflowRunner`, the one runner.
- :mod:`tik.workflows.runs`: run directories, for resuming a failed publish.

Standard library only, and Python 3.9 syntax: the DCC bridge imports it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tik.workflows.bind import (
    BoundStep,
    BoundWorkflow,
    bind_workflow,
    check_workflow,
    default_workflow,
)
from tik.workflows.library import (
    LAYOUT_SUFFIX,
    WORKFLOW_KEY,
    WORKFLOWS_DIR,
    Selection,
    WorkflowLibrary,
    select_name,
)
from tik.workflows.model import (
    DEFAULT_NAME,
    SCHEMA_VERSION,
    Condition,
    Problem,
    Step,
    Workflow,
    WorkflowError,
    loads_workflow,
    parse_workflow,
)
from tik.workflows.runner import (
    InProcessHost,
    PlannedStep,
    StepResult,
    WorkflowRunner,
    WorkflowRunResult,
)
from tik.workflows.runs import RUNS_ENV, RunDir, default_runs_root

__all__ = [
    "SCHEMA_VERSION",
    "DEFAULT_NAME",
    "WORKFLOW_KEY",
    "WORKFLOWS_DIR",
    "LAYOUT_SUFFIX",
    "RUNS_ENV",
    "Problem",
    "WorkflowError",
    "Condition",
    "Step",
    "Workflow",
    "parse_workflow",
    "loads_workflow",
    "BoundStep",
    "BoundWorkflow",
    "default_workflow",
    "check_workflow",
    "bind_workflow",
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
