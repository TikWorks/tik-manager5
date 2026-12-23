"""A category's definition as the publish's workflow: its validations, then its
extracts, in its order (TM4's category definitions)."""

from __future__ import annotations

from tik_manager5.plugins import Extractor, PluginRegistry, ValidationResult, Validator
from tik_manager5.workflows import Step, Workflow, category_workflow, with_scene_fallback
from tik_manager5.workflows.model import check_structure


def _registry(*classes):
    registry = PluginRegistry()
    for cls in classes:
        registry.register(cls)
    return registry


def _validator(name, target="scene", enabled=True, dcc="maya"):
    def check(self, context):
        return ValidationResult.ok()

    attrs = {"name": name, "dcc": dcc, "target": target, "enabled_by_default": enabled}
    return type(name.title(), (Validator,), dict(attrs, check=check))


def _extractor(name, dcc="maya"):
    return type(name.title(), (Extractor,), {"name": name, "dcc": dcc, "extract": None})


def _steps(workflow):
    return [(s.kind, s.plugin) for s in workflow.steps]


def test_listed_plugins_in_the_categorys_order():
    registry = _registry(
        _validator("ngons"),
        _validator("turtle", enabled=False),
        _validator("unlisted"),
        _validator("abc_check", target="package"),
        _extractor("alembic"),
        _extractor("source"),
        _extractor("fbx"),
    )
    definition = {"validations": ["turtle", "ngons", "gone"], "extracts": ["source", "alembic"]}
    workflow = category_workflow(registry, "maya", "Model", definition)
    assert workflow.name == "category" and workflow.label == "Model category"
    assert _steps(workflow) == [
        ("validator", "turtle"),
        ("validator", "ngons"),
        ("extractor", "source"),
        ("extractor", "alembic"),
        ("validator", "abc_check"),
    ]


def test_listed_package_validators_run_in_order_even_when_off_by_default():
    registry = _registry(
        _validator("pkg_off", target="package", enabled=False),
        _validator("pkg_b", target="package"),
        _validator("pkg_a", target="package"),
        _validator("ngons"),
        _extractor("source"),
    )
    definition = {"validations": ["pkg_off", "ngons", "pkg_a"], "extracts": ["source"]}
    workflow = category_workflow(registry, "maya", "Model", definition)
    assert _steps(workflow) == [
        ("validator", "ngons"),
        ("extractor", "source"),
        ("validator", "pkg_off"),
        ("validator", "pkg_a"),
        ("validator", "pkg_b"),
    ]


def test_the_scene_is_published_when_no_listed_extract_runs_here():
    registry = _registry(_extractor("source"), _extractor("fbx"))
    workflow = category_workflow(registry, "maya", "LookDev", {"extracts": ["archive"]})
    assert _steps(workflow) == [("extractor", "source")]
    registry = _registry(_extractor("abc"), _extractor("fbx"))
    workflow = category_workflow(registry, "maya", "LookDev", {"extracts": ["archive"]})
    assert _steps(workflow) == [("extractor", "abc"), ("extractor", "fbx")]


def test_a_definition_without_lists_is_no_workflow():
    assert category_workflow(_registry(), "maya", "Groom", {"type": "asset"}) is None


def _look(**changes):
    """A workflow file whose extracts are Maya's."""
    steps = (
        Step(id="ngons", plugin="ngons", kind="validator"),
        Step(id="archive", plugin="archive", kind="extractor"),
        Step(id="texture_bundle", plugin="texture_bundle", kind="extractor", after=("ngons",)),
    )
    return Workflow(**dict({"name": "look", "steps": steps}, **changes))


def _houdini(*extractors):
    return _registry(
        _validator("ngons", dcc="houdini"), *(_extractor(n, dcc="houdini") for n in extractors)
    )


def test_a_workflow_file_publishes_the_scene_when_none_of_its_extracts_is_here():
    workflow = _look()
    out, notes = with_scene_fallback(workflow, _houdini("scene", "source"), "houdini")
    assert out.steps[:-1] == workflow.steps
    assert [(s.id, s.kind, s.after) for s in out.steps[-1:]] == [
        ("source", "extractor", ("ngons",))
    ]
    assert notes == [
        "None of this workflow's extracts is available in houdini: the scene file is published."
    ]
    out, _notes = with_scene_fallback(workflow, _houdini("scene"), "houdini")
    assert out.steps[-1].plugin == "scene"


def test_no_fallback_when_one_extract_is_here_or_no_scene_extractor_is():
    workflow = _look()
    assert with_scene_fallback(workflow, _houdini("archive", "source"), "houdini") == (workflow, [])
    assert with_scene_fallback(workflow, _houdini(), "houdini") == (workflow, [])


def test_no_fallback_for_a_built_in_workflow_or_one_without_extracts():
    registry = _houdini("source")
    builtin = _look(builtin=True)
    assert with_scene_fallback(builtin, registry, "houdini") == (builtin, [])
    checks = _look(steps=(Step(id="ngons", plugin="ngons", kind="validator"),))
    assert with_scene_fallback(checks, registry, "houdini") == (checks, [])


def test_a_step_without_a_kind_counts_as_an_extract_when_one_by_its_name_is_here():
    workflow = _look(steps=(*_look().steps, Step(id="fbx", plugin="fbx")))
    registry = _houdini("fbx", "source")
    assert with_scene_fallback(workflow, registry, "houdini") == (workflow, [])


def test_the_scene_step_waits_for_what_every_missing_extract_waited_for():
    steps = (
        Step(id="source", plugin="ngons", kind="validator"),
        Step(id="units", plugin="ngons", kind="validator", after=()),
        Step(id="archive", plugin="archive", kind="extractor", after=("units",)),
        Step(id="bundle", plugin="bundle", kind="extractor", after=("source", "units")),
    )
    out, _notes = with_scene_fallback(_look(steps=steps), _houdini("source"), "houdini")
    assert out.steps[-1].after == ("units", "source")
    assert (out.steps[-1].id, out.steps[-1].plugin) == ("source-2", "source")


def test_a_step_after_a_missing_extract_waits_for_the_scene_step():
    steps = (
        Step(id="ngons", plugin="ngons", kind="validator"),
        Step(id="archive", plugin="archive", kind="extractor"),
        Step(id="texture_bundle", plugin="texture_bundle", kind="extractor"),
        Step(id="package_check", plugin="package_check", kind="validator"),
    )
    registry = _registry(
        _validator("ngons"), _validator("package_check", target="package"), _extractor("source")
    )
    out, _notes = with_scene_fallback(_look(steps=steps), registry, "maya")
    assert out.step("package_check").after == ("texture_bundle", "source")
    assert out.steps[:3] == steps[:3]
    assert (out.steps[-1].id, out.steps[-1].after) == ("source", ("ngons", "archive"))
    order = [s.id for s in out.order()]
    assert order.index("source") < order.index("package_check")
    assert check_structure(out) == []


def test_a_step_the_scene_step_waits_for_does_not_wait_for_it():
    """A step between two missing extracts stays as it is: waiting would be a cycle."""
    steps = (
        Step(id="archive", plugin="archive", kind="extractor"),
        Step(id="units", plugin="units", kind="validator"),
        Step(id="ngons", plugin="ngons", kind="validator"),
        Step(id="texture_bundle", plugin="texture_bundle", kind="extractor"),
        Step(id="package_check", plugin="package_check", kind="validator"),
    )
    out, _notes = with_scene_fallback(_look(steps=steps), _houdini("source"), "houdini")
    assert out.steps[:4] == steps[:4]
    assert out.step("package_check").after == ("texture_bundle", "source")
    assert check_structure(out) == []
