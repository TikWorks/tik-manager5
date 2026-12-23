"""``workflows.*``: list, get, check, selected, save and delete over JSON-RPC."""

from __future__ import annotations

import json

import pytest

from tests.grant_helper import grant
from tik_manager5.engine import Principal
from tik_manager5.sidecar.api import Dispatcher, SidecarApi
from tik_manager5.sidecar.errors import (
    INVALID_PARAMS,
    INVALID_VALUE,
    PERMISSION_DENIED,
    WORKFLOW_ERROR,
    error_for,
)
from tik_manager5.store.memory import MemoryStore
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


LAYOUT = {"positions": {"check": [0, 0], "abc": [200, 0]}}


def _files(library):
    """Every file under the workflows folder with its bytes, to see that nothing changed."""
    return {
        p.relative_to(library.directory).as_posix(): p.read_bytes()
        for p in library.directory.rglob("*")
        if p.is_file()
    }


def _changed(document, **settings):
    """``document`` with other settings on its first step."""
    first, *rest = document["steps"]
    return dict(document, steps=[dict(first, settings=settings), *rest])


def test_save_a_new_workflow(opened, library):
    c = opened["call"]
    saved = c("workflows.save", workflow=ANIM.to_dict(), layout=LAYOUT)
    assert saved["saved"] is True and saved["version"] == 2
    got = c("workflows.get", name="anim")
    assert got["workflow"] == ANIM.to_dict() and got["layout"] == LAYOUT
    assert saved == dict(got, saved=True, version=2)
    workflow, problems = library.read("anim")
    assert workflow == ANIM and problems == []

    unversioned = {"name": "fresh", "steps": ANIM.to_dict()["steps"]}
    saved = c("workflows.save", workflow=unversioned)
    assert saved["version"] == 1 and saved["layout"] is None


def test_save_bumps_the_version_only_on_a_change(opened, library):
    c = opened["call"]
    document = ANIM.to_dict()
    opened_hash = c("workflows.save", workflow=document)["hash"]
    path = library.path("anim")
    before = path.stat().st_mtime_ns
    # The version the document carries does not make it a change.
    for version in (2, 9):
        again = c(
            "workflows.save", workflow=dict(document, version=version), expected_hash=opened_hash
        )
        assert (again["saved"], again["version"], again["hash"]) == (False, 2, opened_hash)
        assert path.stat().st_mtime_ns == before

    changed = dict(_changed(document, limit=1), version=9)
    saved = c("workflows.save", workflow=changed, expected_hash=opened_hash)
    assert saved["saved"] is True and saved["version"] == 3
    assert library.load("anim").to_dict() == dict(changed, version=3)
    # 1 and true are equal in Python and different in the file.
    changed = _changed(document, limit=True)
    saved = c("workflows.save", workflow=changed, expected_hash=saved["hash"])
    assert saved["saved"] is True and saved["version"] == 4


def test_a_hand_written_file_is_not_rewritten(opened, library):
    c = opened["call"]
    library.directory.mkdir(parents=True)
    path = library.path("anim")
    path.write_text(json.dumps(ANIM.to_dict()))
    before = path.read_bytes()
    got = c("workflows.get", name="anim")
    saved = c("workflows.save", workflow=got["workflow"], expected_hash=got["hash"])
    assert saved["saved"] is False and path.read_bytes() == before


def test_save_refuses_a_stale_hash(opened, library):
    c = opened["call"]
    opened_hash = c("workflows.save", workflow=ANIM.to_dict())["hash"]
    theirs = Workflow(name="anim", version=5, steps=ANIM.steps[:1])
    library.write(theirs, overwrite=True)
    before = _files(library)
    mine = _changed(ANIM.to_dict(), limit=1)
    error = _error(c, "workflows.save", workflow=mine, layout=LAYOUT, expected_hash=opened_hash)
    assert error["code"] == WORKFLOW_ERROR and "changed by someone else" in error["message"]
    assert error["data"]["type"] == "WorkflowConflict"
    assert error["data"]["conflict"] is True and error["data"]["hash"] == theirs.hash
    assert _files(library) == before

    saved = c(
        "workflows.save", workflow=mine, layout=LAYOUT, expected_hash=opened_hash, overwrite=True
    )
    assert saved["saved"] is True and saved["version"] == 6 and saved["layout"] == LAYOUT


def test_save_refuses_a_taken_name_and_a_deleted_file(opened, library):
    c = opened["call"]
    error = _error(c, "workflows.save", workflow=ANIM.to_dict(), expected_hash=ANIM.hash)
    assert error["code"] == WORKFLOW_ERROR and "was deleted" in error["message"]
    assert not library.directory.exists()
    library.write(ANIM)
    before = _files(library)
    error = _error(c, "workflows.save", workflow=ANIM.to_dict())
    assert error["code"] == WORKFLOW_ERROR and "already exists" in error["message"]
    assert _files(library) == before


def test_save_over_a_broken_file(opened, library):
    """A file with errors has no hash to send: only ``overwrite`` replaces it, also when
    the steps that could be read are the document's."""
    c = opened["call"]
    broken = ANIM.to_dict()
    broken["steps"].append({"id": "Bad Id", "plugin": "x"})
    library.directory.mkdir(parents=True)
    library.path("anim").write_text(json.dumps(broken))
    assert c("workflows.get", name="anim")["hash"] is None
    error = _error(c, "workflows.save", workflow=ANIM.to_dict(), expected_hash=ANIM.hash)
    assert error["data"]["conflict"] is True and error["data"]["hash"] is None
    saved = c("workflows.save", workflow=ANIM.to_dict(), overwrite=True)
    assert (saved["saved"], saved["version"], saved["problems"]) == (True, 3, [])


def test_save_refuses_an_invalid_document_and_a_bad_name(opened, library):
    c = opened["call"]
    cycle = {
        "name": "draft",
        "steps": [
            {"id": "a", "plugin": "a", "after": ["b"]},
            {"id": "b", "plugin": "b", "after": ["a"]},
        ],
    }
    error = _error(c, "workflows.save", workflow=cycle, layout=LAYOUT)
    assert error["code"] == WORKFLOW_ERROR
    assert [p["code"] for p in error["data"]["problems"]] == ["cycle"]
    unreadable = {"name": "draft", "steps": [{"id": "a", "plugin": ""}]}
    error = _error(c, "workflows.save", workflow=unreadable)
    assert error["code"] == WORKFLOW_ERROR
    assert [p["code"] for p in error["data"]["problems"]] == ["invalid_step"]
    for name in ("../x", "Model", "", "anim\n", None):
        error = _error(c, "workflows.save", workflow=dict(ANIM.to_dict(), name=name))
        assert error["code"] == INVALID_PARAMS, name
    assert not library.directory.exists()


def test_save_needs_manage_settings(api, backend, tmp_path, opened, library):
    engine = api.project(opened["handle"]).engine
    project = opened["project"]["id"]
    engine.create_principal(project, "Jane Doe")
    grant(engine, project, "jane", project, ["read_meta"])
    dispatcher = Dispatcher(
        SidecarApi(
            Principal("jane", "Jane Doe"),
            store_factory=lambda root, actor: MemoryStore(actor, backend),
            host="ws2",
        )
    )
    opening = {"project_root": str(tmp_path), "policy": "grants"}
    handle = dispatcher.call("project.open", opening)["handle"]

    def call(method, **params):
        return dispatcher.call(method, {"handle": handle, **params})

    refused = _error(
        call, "settings.set", scope="project", section="preview", key="codec", value="h264"
    )
    assert refused["code"] == PERMISSION_DENIED
    # Asked before the document is read: an invalid one gets the same answer.
    for document in (ANIM.to_dict(), {"name": "../x"}):
        error = _error(call, "workflows.save", workflow=document, layout=LAYOUT)
        assert (error["code"], error["data"]["type"]) == (
            PERMISSION_DENIED,
            refused["data"]["type"],
        )
    assert not library.directory.exists()
    library.write(ANIM)
    before = _files(library)
    for name in ("anim", "../x", "missing"):
        assert _error(call, "workflows.delete", name=name)["code"] == PERMISSION_DENIED
    assert _files(library) == before
    # The right on the project is what opens it.
    grant(engine, project, "jane", project, ["manage_settings"])
    assert call("workflows.delete", name="anim")["deleted"] is True


def test_save_writes_the_layout_alone(opened, library):
    c = opened["call"]
    document = ANIM.to_dict()
    first = c("workflows.save", workflow=document, layout=LAYOUT)
    moved = {"positions": {"check": [10, 5], "abc": [200, 0]}}
    before = library.path("anim").stat().st_mtime_ns
    saved = c("workflows.save", workflow=document, layout=moved, expected_hash=first["hash"])
    assert (saved["saved"], saved["version"], saved["layout"]) == (False, 2, moved)
    assert library.read_layout("anim") == moved
    assert library.path("anim").stat().st_mtime_ns == before
    # The same layout, or none, leaves the layout file alone.
    before = library.layout_path("anim").stat().st_mtime_ns
    for layout in (moved, None):
        c("workflows.save", workflow=document, layout=layout, expected_hash=first["hash"])
        assert library.layout_path("anim").stat().st_mtime_ns == before
    assert library.read_layout("anim") == moved


def test_delete_moves_the_files_aside(opened, library):
    c = opened["call"]
    c("workflows.save", workflow=ANIM.to_dict(), layout=LAYOUT)
    text = library.path("anim").read_text(encoding="utf-8")
    deleted = c("workflows.delete", name="anim")
    stem = "anim-" + ANIM.hash.split(":")[1][:8]
    aside = library.directory / "_deleted"
    assert deleted == {"deleted": True, "moved_to": str(aside / f"{stem}.json"), "users": []}
    assert (aside / f"{stem}.json").read_text(encoding="utf-8") == text
    assert json.loads((aside / f"{stem}.layout.json").read_text(encoding="utf-8")) == LAYOUT
    assert c("workflows.list")["workflows"] == []
    got = c("workflows.get", name="anim")
    assert got["workflow"] is None and [p["code"] for p in got["problems"]] == ["not_found"]
    assert got["layout"] is None


def test_delete_refuses_a_bad_or_unknown_name(opened, library):
    c = opened["call"]
    library.write(ANIM)
    before = _files(library)
    for name in ("../x", "Model", "", "anim\n"):
        assert _error(c, "workflows.delete", name=name)["code"] == INVALID_PARAMS, name
    assert _error(c, "workflows.delete", name="missing")["code"] == WORKFLOW_ERROR
    # The built-in default is not a file; a project's own default.json is, and may go.
    assert _error(c, "workflows.delete", name="default")["code"] == WORKFLOW_ERROR
    assert _files(library) == before
    library.write(Workflow(name="default", steps=ANIM.steps))
    c("workflows.delete", name="default")
    assert c("workflows.get", name="default")["builtin"] is True


def test_delete_names_who_still_uses_it(opened, library, monkeypatch):
    c = opened["call"]
    users = [{"path": "SEQ01", "category": "Animation"}, {"path": "", "label": "Demo"}]
    monkeypatch.setattr("tik_manager5.sidecar.workflows._workflow_users", lambda *_: users)
    library.write(ANIM)
    before = _files(library)
    error = _error(c, "workflows.delete", name="anim")
    assert error["code"] == WORKFLOW_ERROR
    assert "SEQ01 (Animation), Demo" in error["message"]
    assert _files(library) == before
    deleted = c("workflows.delete", name="anim", force=True)
    assert deleted["deleted"] is True and deleted["users"] == users
