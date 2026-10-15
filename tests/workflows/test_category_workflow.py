"""A category's definition as the publish's workflow: its validations, then its
extracts, in its order (TM4's category definitions)."""

from __future__ import annotations

from tik_manager5.plugins import Extractor, PluginRegistry, ValidationResult, Validator
from tik_manager5.workflows import category_workflow


def _registry(*classes):
    registry = PluginRegistry()
    for cls in classes:
        registry.register(cls)
    return registry


def _validator(name, target="scene", enabled=True):
    def check(self, context):
        return ValidationResult.ok()

    attrs = {"name": name, "dcc": "maya", "target": target, "enabled_by_default": enabled}
    return type(name.title(), (Validator,), dict(attrs, check=check))


def _extractor(name):
    return type(name.title(), (Extractor,), {"name": name, "dcc": "maya", "extract": None})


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


def test_the_scene_is_published_when_no_listed_extract_runs_here():
    registry = _registry(_extractor("source"), _extractor("fbx"))
    workflow = category_workflow(registry, "maya", "LookDev", {"extracts": ["archive"]})
    assert _steps(workflow) == [("extractor", "source")]
    registry = _registry(_extractor("abc"), _extractor("fbx"))
    workflow = category_workflow(registry, "maya", "LookDev", {"extracts": ["archive"]})
    assert _steps(workflow) == [("extractor", "abc"), ("extractor", "fbx")]


def test_a_definition_without_lists_is_no_workflow():
    assert category_workflow(_registry(), "maya", "Groom", {"type": "asset"}) is None
