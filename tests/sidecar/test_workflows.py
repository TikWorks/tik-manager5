"""``workflows.*``: list, get, check and selected over JSON-RPC."""

from __future__ import annotations

import json

import pytest

from tik_manager5.sidecar.errors import INVALID_PARAMS, INVALID_VALUE, WORKFLOW_ERROR, error_for
from tik_manager5.workflows import Step, Workflow, WorkflowLibrary


@pytest.fixture
def library(tmp_path):
    # The sidecar tests' MemoryStore has no folder: workflows live in <project>/.tik.
    return WorkflowLibrary.for_metadata_root(tmp_path / ".tik")


ANIM = Workflow(
    name="anim",
    version=2,
    label="Animation",
    steps=(Step("check", "check", kind="validator"), Step("abc", "abc", kind="extractor")),
)


def _error(call, method, **params):
    """The JSON-RPC error object the call turns into."""
    with pytest.raises(Exception) as caught:
        call(method, **params)
    return error_for(caught.value)


def test_list_and_get(opened, library):
    c = opened["call"]
    listed = c("workflows.list")
    assert listed == {
        "directory": str(library.directory),
        "workflows": [],
        "default_builtin": True,
    }
    library.write(ANIM)
    library.write_layout("anim", {"positions": {"check": [0, 0]}})
    (library.directory / "broken.json").write_text("{")
    # Misnamed (capital L): an error row, not a crash. Never Anim.json: on macOS and
    # Windows that is anim.json.
    (library.directory / "Layout.json").write_text("{}")
    listed = c("workflows.list")
    assert [(w["name"], w["errors"]) for w in listed["workflows"]] == [
        ("Layout", 1),
        ("anim", 0),
        ("broken", 1),
    ]
    assert listed["workflows"][0]["path"] == str(library.directory / "Layout.json")
    anim = next(w for w in listed["workflows"] if w["name"] == "anim")
    assert anim["hash"] == ANIM.hash and anim["version"] == 2 and anim["steps"] == 2

    got = c("workflows.get", name="anim")
    assert got["workflow"] == ANIM.to_dict() and got["hash"] == ANIM.hash
    assert got["layout"] == {"positions": {"check": [0, 0]}}
    assert got["problems"] == [] and got["builtin"] is False
    default = c("workflows.get", name="default")
    assert default["builtin"] is True and default["workflow"] is None
    broken = c("workflows.get", name="broken")
    assert broken["workflow"] is None and broken["problems"][0]["code"] == "invalid_json"
    assert _error(c, "workflows.get", name="../x")["code"] == INVALID_PARAMS


def test_check_saved_and_unsaved(opened, library):
    c = opened["call"]
    library.write(ANIM)
    checked = c("workflows.check", name="anim")
    assert checked == {"ok": True, "hash": ANIM.hash, "problems": []}
    draft = {
        "name": "draft",
        "steps": [
            {"id": "a", "plugin": "a", "after": ["b"]},
            {"id": "b", "plugin": "b", "after": ["a"]},
        ],
    }
    checked = c("workflows.check", workflow=draft)
    assert checked["ok"] is False and [p["code"] for p in checked["problems"]] == ["cycle"]
    draft = {
        "name": "draft",
        "steps": [{"id": "v", "plugin": "v", "kind": "validator", "requires": ["usd"]}],
    }
    checked = c("workflows.check", workflow=draft)
    assert checked["problems"] == [
        {
            "code": "missing_input",
            "message": "requires 'usd', but no step it runs after produces it",
            "step": "v",
            "severity": "error",
        }
    ]
    # With a DCC the plugins are looked up too (none are installed in the test Python).
    checked = c("workflows.check", name="anim", dcc="maya")
    # A plugin the DCC does not have leaves its step out; it does not stop the workflow.
    unknown = {p["severity"] for p in checked["problems"] if p["code"] == "unknown_plugin"}
    assert unknown == {"warning"} and checked["ok"] is True
    assert _error(c, "workflows.check")["code"] == INVALID_PARAMS
    json.dumps(checked)


def test_selected(opened, library):
    c = opened["call"]
    category, work = opened["category"], opened["work"]
    assert c("workflows.selected", record_id=category["id"]) == {
        "name": "default",
        "reason": "publish_workflow is not set",
        "builtin": True,
        "category_id": category["id"],
        "category": "Animation",
    }
    c(
        "metadata.set",
        record_id=opened["seq"]["id"],
        key="publish_workflow",
        value={"Animation": "anim"},
    )
    error = _error(c, "workflows.selected", record_id=work["id"])
    assert error["code"] == WORKFLOW_ERROR and "'anim' is selected" in error["message"]
    assert error["data"]["type"] == "WorkflowError" and error["data"]["problems"] == []
    library.write(ANIM)
    selected = c("workflows.selected", record_id=work["id"])
    assert (selected["name"], selected["builtin"]) == ("anim", False)
    assert _error(c, "workflows.selected", record_id=opened["task"]["id"])["code"] == INVALID_VALUE
