"""Validators for a publish with no DCC: Publish Snapshot and Direct Publish (TM5-107).

TM4's snapshot publish ran no validation. Here the category's validators that work without
a DCC (written for ``standalone`` or for any DCC) run in the hub's process over the work
version's file, as inbox validation does (decision 0007): ``get_scene_file()`` names the
file and nothing is opened. A validator the category names that needs a DCC is recorded
as ``unavailable``, so the publish version says honestly what was and was not checked, and
the engine's gates decide. When the category's publishes run a workflow file, its validator
steps run instead of the category's list, with their own settings and conditions.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from tik_manager5.engine.gates import worst_per_validator
from tik_manager5.plugins.api import PluginContext, ValidationState, Validator
from tik_manager5.plugins.dcc import BaseDccHandler
from tik_manager5.plugins.registry import PluginRegistry
from tik_manager5.workflows import Workflow, WorkflowRunner

__all__ = [
    "STANDALONE",
    "SnapshotFile",
    "standalone_registry",
    "standalone_validations",
    "validate_file",
]

STANDALONE = "standalone"
_STATES = {
    ValidationState.OK: "ok",
    ValidationState.WARNING: "warning",
    ValidationState.FAILED: "failed",
}


class SnapshotFile(BaseDccHandler):
    """The work version's file or folder for validators; it cannot be opened or saved."""

    def __init__(self, dcc: str, path: Path, dcc_version: str = ""):
        self.name = dcc or STANDALONE
        self._path = path
        self._version = dcc_version

    def version(self) -> str:
        return self._version

    def get_scene_file(self) -> str | None:
        return str(self._path)


def standalone_registry(project_root: str | Path | None = None) -> PluginRegistry:
    """The plugins that run with no DCC: Tik Manager's, then the studio, project and user
    plugin folders'."""
    from tik_manager5.plugins import default_plugin_folders, load_plugins

    registry = PluginRegistry()
    load_plugins(registry, STANDALONE, folders=default_plugin_folders(project_root))
    return registry


def standalone_validations(
    engine: Any,
    work_version_id: str,
    registry: PluginRegistry | None = None,
) -> list[dict[str, Any]] | None:
    """The validators a publish must show (``Engine.required_validations``) run over the
    work version's file, as the engine records them. None when there are none."""
    work_version = engine.get(work_version_id)
    work = engine.get(work_version.parent_id)
    return validate_file(
        engine,
        work.parent_id,
        Path(engine.project_root) / work_version.body["scene_path"],
        dcc=str(work.body.get("dcc") or STANDALONE),
        name=str(work.body.get("name", "")),
        dcc_version=str(work_version.body.get("dcc_version") or ""),
        registry=registry,
    )


def validate_file(
    engine: Any,
    category_id: str,
    path: Path,
    dcc: str = STANDALONE,
    name: str = "",
    dcc_version: str = "",
    registry: PluginRegistry | None = None,
) -> list[dict[str, Any]] | None:
    """The validators the category ``category_id`` names, or the workflow file its
    publishes run, over ``path`` (a file or a folder, in the project or not yet copied in:
    Direct Publish checks before it copies). None when there are none."""
    workflow = engine.publish_workflow_of(category_id)
    if workflow is not None:
        if registry is None:
            registry = standalone_registry(engine.project_root)
        handler = SnapshotFile(dcc or STANDALONE, Path(path), dcc_version)
        runner = WorkflowRunner(registry, STANDALONE, dcc_handler=handler)
        context = runner.context(
            category=engine.label(category_id),
            name=name,
            metadata=dict(engine.metadata(category_id).values),
        )
        return _workflow_results(runner, context, workflow) or None
    definition = engine.category_definition_of(category_id)
    names = list(definition.get("validations") or [])
    if not names:
        return None
    if registry is None:
        registry = standalone_registry(engine.project_root)
    category = engine.get(category_id)
    context = PluginContext(
        dcc=SnapshotFile(dcc or STANDALONE, Path(path), dcc_version),
        category=str(category.body.get("name", "")),
        name=name,
        metadata=dict(engine.metadata(category_id).values),
    )
    overrides = definition.get("settings") or {}
    entries = []
    for validator in names:
        try:
            info = registry.get("validator", validator, STANDALONE)
        except KeyError:
            entries.append(
                _entry(validator, validator, "unavailable", "Needs a DCC; not run.", True)
            )
            continue
        plugin = info.plugin()
        assert isinstance(plugin, Validator)
        try:
            settings = dict(plugin.default_settings(), **dict(overrides.get(validator) or {}))
            result = plugin.run(context.with_settings(settings))
        except Exception as exc:  # noqa: BLE001 - the plugin's failure is its result
            message = f"{type(exc).__name__}: {exc}"
            entries.append(_entry(validator, info.label, "failed", message, False))
            continue
        state = _STATES.get(result.state, "failed")
        entries.append(_entry(validator, info.label, state, result.message, result.ignorable))
    return entries


def _workflow_results(
    runner: WorkflowRunner, context: PluginContext, workflow: Workflow
) -> list[dict[str, Any]]:
    """The validator steps of a workflow file, run with no DCC. Nothing is extracted, so a
    check of the extracted files is skipped."""
    steps, found = [], {}
    for step in workflow.steps:
        if step.kind != "validator":
            continue
        try:
            info = runner.registry.get("validator", step.plugin, STANDALONE)
        except KeyError:
            message = "Needs a DCC; not run."
            found[step.id] = _entry(step.plugin, step.plugin, "unavailable", message, True)
            continue
        message = "Checks extracted files; this publish extracts none."
        found[step.id] = _entry(step.plugin, info.label, "skipped", message, True)
        needs = step.requires or getattr(info.plugin, "requires", ())
        if getattr(info.plugin, "target", "scene") == "scene" and not needs:
            steps.append(replace(step, after=()))
    if steps:
        checks = replace(workflow, dcc="*", steps=tuple(steps))
        for result in runner.run_workflow(checks, context).steps:
            ignorable = result.validation is None or result.validation.ignorable
            found[result.step].update(
                state=result.state, message=result.message, ignorable=ignorable
            )
    return worst_per_validator(found.values())


def _entry(plugin: str, label: str, state: str, message: str, ignorable: bool) -> dict:
    return {
        "plugin": plugin,
        "label": label or plugin,
        "version": "",
        "target": "scene",
        "state": state,
        "message": message or "",
        "ignorable": bool(ignorable),
        "ignored": False,
    }
