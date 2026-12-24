"""The workflow file format, its graph and its checks (no plugins involved)."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from tik_manager5.workflows import Step, Workflow, WorkflowError, loads_workflow, parse_workflow
from tik_manager5.workflows.bind import check_workflow
from tik_manager5.workflows.model import Condition, step_id_for, valid_step_id

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "tik_manager5" / "workflows"


def wf(*steps, **kwargs):
    return Workflow(name=kwargs.pop("name", "test"), steps=tuple(steps), **kwargs)


def codes(problems):
    return [p.code for p in problems]


def test_package_keeps_python_39_syntax():
    for path in PACKAGE.glob("*.py"):
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path), feature_version=(3, 9))


def test_round_trip_is_canonical_and_hash_is_stable():
    data = {
        "steps": [
            {"plugin": "ngons", "id": "ngons", "kind": "validator"},
            {
                "id": "abc",
                "plugin": "alembic",
                "after": ["ngons"],
                "when": {"context": "category", "equals": "Animation"},
                "settings": {"sub_steps": 2},
            },
        ],
        "version": 3,
        "name": "anim",
        "label": "Animation publish",
    }
    workflow, problems = parse_workflow(data)
    assert problems == []
    text = workflow.dumps()
    assert text.endswith("}\n") and text.index('"label"') < text.index('"name"')
    again, problems = loads_workflow(text)
    assert problems == [] and again == workflow and again.dumps() == text
    assert workflow.hash == again.hash and workflow.hash.startswith("sha256:")
    assert again.step("abc").when == Condition("context", "category", "equals", "Animation")
    # Defaults are not written, so absent and default hash alike.
    assert "after" not in json.loads(text)["steps"][0]
    changed = Workflow(**{**workflow.__dict__, "version": 4})
    assert changed.hash != workflow.hash


def test_parse_collects_every_problem():
    workflow, problems = parse_workflow(
        {
            "name": "x",
            "colour": "red",
            "steps": [
                {"id": "Bad Id", "plugin": "a"},
                {"id": "b", "plugin": "", "kind": "ingestor"},
                {"id": "c", "plugin": "c", "when": {"metadata": "mode", "in": ["a"]}},
                {"id": "d", "plugin": "d", "when": {"context": "shot", "equals": "x"}},
                {"id": "e", "plugin": "e", "when": {"metadata": "mode", "equals": [1]}},
                {"id": "f", "plugin": "f", "after": "b"},
                {"id": "ok", "plugin": "ok"},
            ],
        }
    )
    assert [s.id for s in workflow.steps] == ["ok"]
    assert codes(problems) == [
        "unknown_key",
        "invalid_step",
        "invalid_step",
        "invalid_step",
        "invalid_condition",
        "invalid_condition",
        "invalid_condition",
        "invalid_step",
    ]
    assert problems[2].step == "b"


def test_unusable_documents():
    assert parse_workflow([])[0] is None
    assert parse_workflow({"name": "Has Caps", "steps": []})[0] is None
    workflow, problems = parse_workflow({"name": "x", "schema_version": 9, "steps": []})
    assert workflow is None and codes(problems) == ["schema_too_new"]
    workflow, problems = loads_workflow("{nope")
    assert workflow is None and codes(problems) == ["invalid_json"]


def test_steps_run_after_the_one_before_unless_they_say_otherwise():
    workflow = wf(
        Step("check", "check"),
        Step("abc", "abc"),
        Step("thumb", "thumb", after=()),  # a branch of its own
        Step("usd", "usd", after=("check",)),  # fans out from check, beside abc
        Step("final", "final", after=("abc", "usd")),
    )
    assert workflow.edges() == {
        "check": (),
        "abc": ("check",),
        "thumb": (),
        "usd": ("check",),
        "final": ("abc", "usd"),
    }
    assert [s.id for s in workflow.order()] == ["check", "abc", "thumb", "usd", "final"]
    assert workflow.ancestors()["final"] == {"check", "abc", "usd"}
    assert workflow.ancestors()["thumb"] == frozenset()


def test_a_step_named_twice_in_after_is_one_parent():
    text = (
        '{"name": "test", "steps": [{"id": "a", "plugin": "a"},'
        ' {"id": "b", "plugin": "b", "after": ["a", "a"]}]}'
    )
    workflow, problems = loads_workflow(text)
    assert problems == []
    assert workflow.edges() == {"a": (), "b": ("a",)}
    assert [s.id for s in workflow.order()] == ["a", "b"]
    # The file and its hash stay as they were written.
    assert workflow.to_dict()["steps"][1]["after"] == ["a", "a"]
    assert workflow.hash != wf(Step("a", "a"), Step("b", "b", after=("a",))).hash


def test_a_step_id_is_one_line():
    assert valid_step_id("usd") and not valid_step_id("usd\n")


def test_forward_after_moves_a_step_down_only_as_needed():
    workflow = wf(Step("a", "a", after=("c",)), Step("b", "b", after=()), Step("c", "c", after=()))
    assert [s.id for s in workflow.order()] == ["b", "c", "a"]


@pytest.mark.parametrize(
    "steps, code",
    [
        ((Step("a", "a"), Step("a", "b")), "duplicate_step"),
        ((Step("a", "a"), Step("b", "b", after=("zz",))), "unknown_step"),
        ((Step("a", "a", after=("a",)),), "cycle"),
        ((Step("a", "a", after=("b",)), Step("b", "b", after=("a",))), "cycle"),
    ],
)
def test_broken_graphs_are_reported(steps, code):
    problems = check_workflow(wf(*steps))
    assert code in codes(problems)
    with pytest.raises(WorkflowError, match="not valid"):
        wf(*steps).order()


def test_wiring_without_plugins():
    workflow = wf(
        Step("check", "check", kind="validator"),
        Step("abc_check", "abc_check", kind="validator", requires=("alembic",)),
    )
    problems = check_workflow(workflow)
    assert codes(problems) == ["missing_input"]
    assert "requires 'alembic'" in problems[0].message
    # An extractor not installed here may produce it: not reported without plugins.
    workflow = wf(Step("abc", "abc"), Step("abc_check", "abc_check", requires=("alembic",)))
    assert check_workflow(workflow) == []
    # A declared producer in a parallel branch is named in the hint.
    workflow = wf(
        Step("abc", "abc", kind="extractor", produces=("alembic",), after=()),
        Step("abc_check", "abc_check", kind="validator", requires=("alembic",), after=()),
    )
    (problem,) = check_workflow(workflow)
    assert "'abc' produces it" in problem.message


def test_two_steps_writing_one_role():
    a = Step("a", "a", kind="extractor", produces=("alembic",))
    b = Step("b", "b", kind="extractor", produces=("alembic",))
    (problem,) = check_workflow(wf(a, b))
    assert problem.code == "duplicate_role" and problem.is_error
    b = Step(
        "b",
        "b",
        kind="extractor",
        produces=("alembic",),
        when=Condition("context", "category", "equals", "Rig"),
    )
    (problem,) = check_workflow(wf(a, b))
    assert problem.code == "duplicate_role" and problem.severity == "warning"


def test_conditions_compare_json_values():
    eq = Condition("metadata", "fps", "equals", 25)
    assert eq.holds(25) and eq.holds(25.0) and not eq.holds("25") and not eq.holds(None)
    assert not Condition("metadata", "x", "equals", 1).holds(True)
    ne = Condition("setting", "a.b", "not_equals", "x")
    assert ne.holds(None) and not ne.holds("x")
    assert eq.describe() == "metadata.fps == 25"


def test_step_ids_from_plugin_names():
    assert step_id_for("AbcExport") == "abcexport"
    assert step_id_for("my plugin!") == "my_plugin_"
    assert step_id_for("a", ["a", "a-2"]) == "a-3"
