"""A category's lists turned into a workflow file that publishes the same (decision 0019)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from tik_manager5.plugins import Extractor, Hook, PluginRegistry, ValidationResult, Validator
from tik_manager5.workflows import (
    WorkflowRunner,
    category_workflow,
    default_workflow,
    loads_workflow,
    with_hooks,
    with_scene_fallback,
    workflow_from_category,
)
from tik_manager5.workflows.model import check_structure

CALLS: list[str] = []
FAILS: set[str] = set()


@pytest.fixture(autouse=True)
def _reset():
    CALLS.clear()
    FAILS.clear()
    yield
    CALLS.clear()
    FAILS.clear()


def _check(name, target="scene", enabled=True):
    def check(self, context):
        seen = ",".join(e.role for e in context.elements)
        CALLS.append(f"{name}({seen}) {context.settings.get('tag')}")
        if name in FAILS:
            return ValidationResult.failed(f"{name} says no.")
        return ValidationResult.ok()

    attrs = {"name": name, "target": target, "enabled_by_default": enabled, "check": check}
    return type(name.title(), (Validator,), dict(attrs, settings={"tag": "plugin"}))


def _extract(name):
    def extract(self, output_dir, context):
        CALLS.append(f"{name} {context.settings.get('tag')}")
        path = Path(output_dir) / f"scene.{name}"
        path.write_text(name)
        return [self.element(path)]

    attrs = {"name": name, "role": name, "extract": extract, "settings": {"tag": "plugin"}}
    return type(name.title(), (Extractor,), attrs)


PLUGINS = [
    _check("files_default", "package"),
    _check("ngons"),
    _check("files_listed", "package", enabled=False),
    _check("units"),
    _check("unlisted"),
    _check("off", enabled=False),
    _check("files_off", "package", enabled=False),
    _extract("usd"),
    _extract("alembic"),
    _extract("source"),
]
CATALOG = [
    {
        "kind": "validator",
        "name": p.name,
        "target": p.target,
        "enabled_by_default": p.enabled_by_default,
    }
    if issubclass(p, Validator)
    else {"kind": "extractor", "name": p.name}
    for p in PLUGINS
]
DEFINITION = {
    "type": "asset",
    "validations": ["files_listed", "units", "ngons"],
    "extracts": ["usd", "alembic"],
    "settings": {"units": {"tag": "category"}, "usd": {"tag": "category"}},
}


def _registry(*missing):
    registry = PluginRegistry()
    for plugin in PLUGINS:
        if plugin.name not in missing:
            registry.register(plugin)
    return registry


#: Maya has every plugin, Houdini lacks a validator and an extract, Nuke has no extract
#: the category lists, Blender lacks the last package validator, which is on by default.
REGISTRIES = {
    "maya": _registry,
    "houdini": lambda: _registry("units", "alembic"),
    "nuke": lambda: _registry("usd", "alembic"),
    "blender": lambda: _registry("files_default"),
}


def _steps(workflow):
    return [(s.id, s.plugin, s.kind) for s in workflow.steps]


# The conversion ----------------------------------------------------------------------


def test_the_steps_are_the_categorys_lists_as_a_plain_chain():
    workflow = workflow_from_category("model", "Model", DEFINITION, CATALOG)
    assert _steps(workflow) == [
        ("units", "units", "validator"),
        ("ngons", "ngons", "validator"),
        ("usd", "usd", "extractor"),
        ("alembic", "alembic", "extractor"),
        ("files_listed", "files_listed", "validator"),
        ("files_default", "files_default", "validator"),
    ]
    assert all(s.after is None for s in workflow.steps)
    assert (workflow.name, workflow.label) == ("model", "Model")
    assert (workflow.dcc, workflow.version, workflow.builtin) == ("*", 1, False)
    assert check_structure(workflow) == []
    assert loads_workflow(workflow.dumps()) == (workflow, [])


def test_package_validators_keep_the_categorys_order_then_the_catalogs():
    catalog = [
        {"kind": "validator", "name": n, "target": "package", "enabled_by_default": True}
        for n in ("a", "b", "c", "d")
    ]
    workflow = workflow_from_category("m", "M", {"validations": ["d", "b"]}, catalog)
    assert [s.plugin for s in workflow.steps] == ["d", "b", "a", "c"]


def test_a_steps_settings_are_the_categorys_for_its_plugin():
    workflow = workflow_from_category("model", "Model", DEFINITION, CATALOG)
    assert {s.id: s.settings for s in workflow.steps if s.settings} == DEFINITION["settings"]


def test_a_listed_name_the_catalog_does_not_know_is_kept():
    definition = {"validations": ["gone_check", "ngons"], "extracts": ["gone_extract"]}
    workflow = workflow_from_category("model", "Model", definition, CATALOG)
    assert _steps(workflow)[:3] == [
        ("gone_check", "gone_check", "validator"),
        ("ngons", "ngons", "validator"),
        ("gone_extract", "gone_extract", "extractor"),
    ]


def test_ids_are_valid_and_unique():
    definition = {"validations": ["USD"], "extracts": ["usd", "My Cache"]}
    workflow = workflow_from_category("model", "Model", definition, [])
    assert _steps(workflow) == [
        ("usd", "USD", "validator"),
        ("usd-2", "usd", "extractor"),
        ("my_cache", "My Cache", "extractor"),
    ]


def test_run_every_plugin_becomes_every_plugin_on_by_default():
    # The catalog may list a plugin once per DCC: it is one step.
    workflow = workflow_from_category(
        "rig", "Rig", {"settings": DEFINITION["settings"]}, iter(CATALOG + CATALOG)
    )
    assert _steps(workflow) == [
        ("ngons", "ngons", "validator"),
        ("units", "units", "validator"),
        ("unlisted", "unlisted", "validator"),
        ("usd", "usd", "extractor"),
        ("alembic", "alembic", "extractor"),
        ("source", "source", "extractor"),
        ("files_default", "files_default", "validator"),
    ]
    assert workflow.step("usd").settings == {"tag": "category"}


# The same publish --------------------------------------------------------------------


@dataclass
class Ran:
    calls: list
    elements: list
    ran_states: dict
    reports: tuple
    ok: bool


def run_and_record(runner, workflow, folder, **kwargs):
    CALLS.clear()
    folder.mkdir()
    result = runner.run_workflow(workflow, output_dir=folder, **kwargs)
    return Ran(
        calls=list(CALLS),
        elements=[(role, Path(path).name) for role, path in result.elements],
        ran_states={r.plugin: r.state for r in result.steps if r.state != "unavailable"},
        reports=(result.report.to_dict(), result.package_report.to_dict()),
        ok=result.ok,
    )


def _both(dcc, registry, definition=DEFINITION):
    by_category = category_workflow(registry, dcc, "Model", definition)
    by_file, _notes = with_scene_fallback(
        workflow_from_category("model", "Model", definition, CATALOG), registry, dcc
    )
    return by_category or default_workflow(registry, dcc), by_file


@pytest.mark.parametrize("dcc", list(REGISTRIES))
@pytest.mark.parametrize(
    ("fails", "options"),
    [
        ((), {}),
        (("ngons",), {}),
        (("ngons",), {"ignore": ["ngons"]}),
        (("units", "ngons"), {"stop_on_failed": True}),
        (("units", "files_listed"), {"stop_on_failed": True, "ignore": ["units"]}),
    ],
    ids=["passing", "failed", "ignored", "stopped", "stopped-ignored"],
)
def test_a_converted_category_publishes_like_the_category(tmp_path, dcc, fails, options):
    FAILS.update(fails)
    registry = REGISTRIES[dcc]()
    runner = WorkflowRunner(registry, dcc=dcc)
    by_category, by_file = _both(dcc, registry)
    first = run_and_record(runner, by_category, tmp_path / "a", **options)
    second = run_and_record(runner, by_file, tmp_path / "b", **options)
    assert first.calls
    assert second == first


@pytest.mark.parametrize("dcc", list(REGISTRIES))
@pytest.mark.parametrize("extracts", [{"extracts": []}, {}], ids=["empty", "missing"])
@pytest.mark.parametrize(
    ("fails", "options"),
    [((), {}), (("ngons",), {}), (("ngons",), {"stop_on_failed": True})],
    ids=["passing", "failed", "stopped"],
)
def test_a_converted_category_without_extracts_publishes_the_scene_too(
    tmp_path, dcc, extracts, fails, options
):
    FAILS.update(fails)
    definition = {k: v for k, v in DEFINITION.items() if k != "extracts"}
    definition.update(extracts)
    registry = REGISTRIES[dcc]()
    runner = WorkflowRunner(registry, dcc=dcc)
    by_category, by_file = _both(dcc, registry, definition)
    first = run_and_record(runner, by_category, tmp_path / "a", **options)
    second = run_and_record(runner, by_file, tmp_path / "b", **options)
    assert second == first
    if not fails:
        assert [role for role, _name in first.elements] == ["source"]
        assert first.ok


def test_the_comparison_sees_what_each_dcc_publishes(tmp_path):
    """What the comparison above compares: not two empty runs."""
    wrote = {}
    for dcc, registry in REGISTRIES.items():
        registry = registry()
        _category, by_file = _both(dcc, registry)
        ran = run_and_record(WorkflowRunner(registry, dcc=dcc), by_file, tmp_path / dcc)
        wrote[dcc] = [role for role, _name in ran.elements]
        assert ran.ok
    assert wrote == {
        "maya": ["usd", "alembic"],
        "houdini": ["usd"],
        "nuke": ["source"],
        "blender": ["usd", "alembic"],
    }


@pytest.mark.parametrize("dcc", list(REGISTRIES))
def test_a_converted_run_every_plugin_publishes_like_the_default(tmp_path, dcc):
    registry = REGISTRIES[dcc]()
    runner = WorkflowRunner(registry, dcc=dcc)
    by_category, by_file = _both(dcc, registry, {"type": "asset"})
    assert by_category.name == "default"
    first = run_and_record(runner, by_category, tmp_path / "a")
    assert run_and_record(runner, by_file, tmp_path / "b") == first


class Freeze(Hook):
    records = ("publish_version",)

    def pre(self, event):
        CALLS.append("freeze")


@pytest.mark.parametrize("dcc", list(REGISTRIES))
def test_only_the_place_of_an_unlisted_hook_differs(tmp_path, dcc):
    registry = REGISTRIES[dcc]()
    registry.register(Freeze)
    runner = WorkflowRunner(registry, dcc=dcc)
    by_category, by_file = (with_hooks(w, registry, dcc)[0] for w in _both(dcc, registry))
    first = run_and_record(runner, by_category, tmp_path / "a")
    second = run_and_record(runner, by_file, tmp_path / "b")
    checks = [c for c in first.calls if c.startswith(("units", "ngons"))]
    assert first.calls[: len(checks) + 1] == [*checks, "freeze"]
    assert second.calls[0] == "freeze"
    first.calls.remove("freeze")
    second.calls.remove("freeze")
    assert second == first
