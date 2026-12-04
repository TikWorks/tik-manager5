"""Workflow files in the metadata folder, layouts, and selection by metadata."""

from __future__ import annotations

import json

import pytest

from tik_manager5.workflows import (
    Step,
    Workflow,
    WorkflowError,
    WorkflowLibrary,
    select_name,
)


@pytest.fixture
def library(tmp_path):
    return WorkflowLibrary.for_metadata_root(tmp_path / ".tik")


MODEL = Workflow(
    name="model",
    version=2,
    label="Model publish",
    steps=(Step("ngons", "ngons", kind="validator"), Step("source", "source", kind="extractor")),
)


def test_write_read_and_list(library):
    assert library.names() == []
    path = library.write(MODEL)
    assert path == library.directory / "model.json"
    assert path.read_text(encoding="utf-8") == MODEL.dumps()
    assert library.load("model") == MODEL
    library.write_layout("model", {"positions": {"ngons": [0, 0], "source": [200, 0]}})
    (library.directory / "notes.txt").write_text("not a workflow")
    assert library.names() == ["model"]
    assert library.read_layout("model")["positions"]["source"] == [200, 0]
    assert library.read_layout("missing") is None
    with pytest.raises(WorkflowError, match="already exists"):
        library.write(MODEL)
    library.write(Workflow(**{**MODEL.__dict__, "version": 3}), overwrite=True)
    assert library.load("model").version == 3


def test_read_reports_problems(library):
    library.directory.mkdir(parents=True)
    (library.directory / "rig.json").write_text(
        json.dumps({"name": "model", "steps": [{"id": "a", "plugin": "a", "after": ["a"]}]})
    )
    workflow, problems = library.read("rig")
    assert [p.code for p in problems] == ["name_mismatch", "cycle"]
    with pytest.raises(WorkflowError, match="cannot be used"):
        library.load("rig")
    # Valid but hand-formatted: a warning, and it still loads.
    (library.directory / "loose.json").write_text(
        '{"name": "loose", "steps": [{"id": "a", "plugin": "a"}]}'
    )
    workflow, problems = library.read("loose")
    assert [(p.code, p.severity) for p in problems] == [("not_canonical", "warning")]
    assert library.load("loose").name == "loose"
    _, problems = library.read("nope")
    assert [p.code for p in problems] == ["not_found"]
    with pytest.raises(WorkflowError, match="not a workflow name"):
        library.path("../escape")


def test_a_misnamed_file_is_listed_as_invalid_not_raised(library):
    library.write(MODEL)
    # Misnamed (capital R). Never Model.json: on macOS and Windows that is model.json.
    (library.directory / "Rig.json").write_text("{}")
    (library.directory / "backup.old.json").write_text("{}")
    assert library.names() == ["Rig", "backup.old", "model"]
    for name in ("Rig", "backup.old"):
        workflow, problems = library.read(name)
        assert workflow is None and [p.code for p in problems] == ["invalid_name"]
        assert f"{name}.json is not a valid workflow file name" in problems[0].message
    assert library.read("model")[1] == []


def test_refuses_to_write_a_broken_graph(library):
    broken = Workflow(name="x", steps=(Step("a", "a"), Step("a", "b")))
    with pytest.raises(WorkflowError, match="used twice"):
        library.write(broken)


@pytest.mark.parametrize(
    "value, category, expected",
    [
        (None, "Model", "default"),
        ("", "Model", "default"),
        ("model", "Rig", "model"),
        ({"Model": "model", "*": "other"}, "Model", "model"),
        ({"model": "model"}, "Model", "model"),
        ({"Model": "model", "*": "other"}, "Rig", "other"),
        ({"Model": "model"}, "Rig", "default"),
    ],
)
def test_select_name(value, category, expected):
    metadata = {} if value is None else {"publish_workflow": value}
    assert select_name(metadata, category)[0] == expected


def test_select_name_refuses_other_values():
    with pytest.raises(WorkflowError, match="publish_workflow must be"):
        select_name({"publish_workflow": 3}, "Model")


def test_select_resolves_files(library):
    choice = library.select({}, "Model")
    assert choice.name == "default" and choice.builtin
    with pytest.raises(WorkflowError, match="'model' is selected"):
        library.select({"publish_workflow": "model"}, "Model")
    library.write(MODEL)
    choice = library.select({"publish_workflow": {"Model": "model"}}, "Model")
    assert (choice.name, choice.builtin) == ("model", False)
    assert "names it for Model" in choice.reason
    # A project's own default.json replaces the built-in default.
    library.write(Workflow(name="default", steps=MODEL.steps))
    assert library.select({}, "Rig").builtin is False
