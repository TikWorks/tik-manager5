"""Workflow files in the metadata folder, layouts, and selection by metadata."""

from __future__ import annotations

import json
import os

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


def test_remove_moves_the_workflow_and_its_layout(library):
    library.write(MODEL)
    library.write_layout("model", {"positions": {}})
    moved = library.remove("model")
    stem = "model-" + MODEL.hash.split(":")[1][:8]
    assert moved == library.directory / "_deleted" / f"{stem}.json"
    assert moved.read_text(encoding="utf-8") == MODEL.dumps()
    assert sorted(p.name for p in moved.parent.iterdir()) == [f"{stem}.json", f"{stem}.layout.json"]
    assert not library.exists("model") and library.read_layout("model") is None
    with pytest.raises(WorkflowError, match="no workflow file"):
        library.remove("model")
    with pytest.raises(WorkflowError, match="not a workflow name"):
        library.remove("../escape")


def test_remove_replaces_an_older_copy(library):
    library.write(MODEL)
    first = library.remove("model")
    library.write(MODEL)
    assert library.remove("model") == first
    assert [p.name for p in first.parent.iterdir()] == [first.name]


def test_remove_never_loses_a_different_older_copy(library):
    """Broken files share one name, and one workflow can have had two layouts: the older
    copy makes room under a numbered name instead of being written over."""
    library.directory.mkdir(parents=True)
    for text in ("{ one", "{ two", "{ three"):
        library.path("model").write_text(text)
        moved = library.remove("model")
        assert moved.name == "model-broken.json" and moved.read_text() == text
    kept = {p.name: p.read_text() for p in moved.parent.iterdir()}
    assert kept == {
        "model-broken.json": "{ three",
        "model-broken-2.json": "{ one",
        "model-broken-3.json": "{ two",
    }

    library.write(MODEL)
    library.write_layout("model", {"positions": {"ngons": [0, 0]}})
    first = library.remove("model")
    library.write(MODEL)
    assert library.remove("model") == first
    # The layout stays with the copy it belonged to.
    assert not first.with_name(first.stem + ".layout.json").exists()
    assert first.with_name(first.stem + "-2.json").is_file()
    assert first.with_name(first.stem + "-2.layout.json").is_file()


def test_a_file_that_is_not_utf8_is_unreadable_not_a_crash(library):
    library.directory.mkdir(parents=True)
    text = '{"name": "model", "label": "caf\u00e9", "steps": []}'
    for encoding in ("latin-1", "utf-16"):
        library.path("model").write_bytes(text.encode(encoding))
        workflow, problems = library.read("model")
        assert workflow is None
        assert [(p.code, p.severity) for p in problems] == [("unreadable", "error")]
        assert "UTF-8" in problems[0].message
        moved = library.remove("model")
        assert moved.name == "model-broken.json"
        assert moved.read_bytes() == text.encode(encoding)


def test_remove_moves_the_layout_first(library, monkeypatch):
    """When the second move fails, no layout is left for the next workflow of that name."""
    library.write(MODEL)
    library.write_layout("model", {"positions": {}})
    replace, done = os.replace, []

    def one_move(source, target):
        if done:
            raise PermissionError("the file is open")
        done.append(source)
        replace(source, target)

    with monkeypatch.context() as patched:
        patched.setattr("tik_manager5.workflows.library.os.replace", one_move)
        with pytest.raises(PermissionError):
            library.remove("model")
    assert library.exists("model")
    assert not library.layout_path("model").exists()
    # Trying again deletes the workflow, and the layout moved before is still there.
    moved = library.remove("model")
    layouts = [p.name for p in moved.parent.iterdir() if p.name.endswith(".layout.json")]
    assert moved.is_file() and len(layouts) == 1


def test_keep_copy_leaves_the_workflow_and_keeps_older_copies(library):
    library.directory.mkdir(parents=True)
    library.write_layout("model", {"positions": {}})
    for text in ("{ one", "{ two", "{ two"):
        library.path("model").write_text(text)
        kept = library.keep_copy("model")
        assert library.path("model").read_text() == kept.read_text() == text
    assert library.read_layout("model") == {"positions": {}}
    assert sorted(p.name for p in kept.parent.iterdir()) == [
        "model-broken-2.json",
        "model-broken-2.layout.json",
        "model-broken.json",
        "model-broken.layout.json",
    ]


def test_names_ignore_the_deleted_folder(library):
    library.write(MODEL)
    library.write(Workflow(name="rig", steps=MODEL.steps))
    library.remove("model")
    assert library.names() == ["rig"]
