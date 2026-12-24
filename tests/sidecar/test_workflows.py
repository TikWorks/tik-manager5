"""``workflows.*`` over JSON-RPC: reading, saving, converting, previewing, selecting."""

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
from tik_manager5.workflows import Step, Workflow, WorkflowLibrary, workflow_from_category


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
    assert error["data"]["reason"] == "conflict"
    assert _files(library) == before

    saved = c(
        "workflows.save", workflow=mine, layout=LAYOUT, expected_hash=opened_hash, overwrite=True
    )
    assert saved["saved"] is True and saved["version"] == 6 and saved["layout"] == LAYOUT


def test_save_refuses_a_taken_name_and_a_deleted_file(opened, library):
    c = opened["call"]
    error = _error(c, "workflows.save", workflow=ANIM.to_dict(), expected_hash=ANIM.hash)
    assert error["code"] == WORKFLOW_ERROR and "was deleted" in error["message"]
    assert error["data"]["reason"] == "deleted"
    # Saving over someone's file is not bringing back one they deleted.
    params = {"workflow": ANIM.to_dict(), "expected_hash": ANIM.hash, "overwrite": True}
    assert _error(c, "workflows.save", **params)["data"]["reason"] == "deleted"
    assert not library.directory.exists()
    library.write(ANIM)
    before = _files(library)
    error = _error(c, "workflows.save", workflow=ANIM.to_dict())
    assert error["code"] == WORKFLOW_ERROR and "already exists" in error["message"]
    assert error["data"]["reason"] == "exists" and "users" not in error["data"]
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


def test_overwrite_keeps_a_copy_of_what_was_not_opened(opened, library):
    c = opened["call"]
    document = ANIM.to_dict()
    opened_hash = c("workflows.save", workflow=document, layout=LAYOUT)["hash"]
    aside = library.directory / "_deleted"
    # The file the editor opened: what is in it was seen.
    mine = _changed(document, limit=1)
    c("workflows.save", workflow=mine, expected_hash=opened_hash, overwrite=True)
    assert not aside.exists()
    # Someone else's change, though the same steps again write nothing and copy nothing.
    c("workflows.save", workflow=mine, expected_hash=opened_hash, overwrite=True)
    assert not aside.exists()
    theirs = library.load("anim")
    c("workflows.save", workflow=document, expected_hash=opened_hash, overwrite=True)
    stem = "anim-" + theirs.hash.split(":")[1][:8]
    assert sorted(p.name for p in aside.iterdir()) == [f"{stem}.json", f"{stem}.layout.json"]
    assert (aside / f"{stem}.json").read_text(encoding="utf-8") == theirs.dumps()
    # A file with errors never has a hash to have been opened with.
    library.path("anim").write_text("{ by hand")
    c("workflows.save", workflow=document, overwrite=True)
    assert (aside / "anim-broken.json").read_text() == "{ by hand"
    assert library.read("anim")[1] == []


def test_a_file_that_is_not_utf8_is_a_row_with_an_error(opened, library):
    c = opened["call"]
    library.write(ANIM)
    text = '{"name": "latin", "label": "caf\u00e9", "steps": []}'.encode("latin-1")
    path = library.path("latin")
    path.write_bytes(text)
    rows = c("workflows.list")["workflows"]
    assert [(w["name"], w["errors"], w["hash"]) for w in rows] == [
        ("anim", 0, ANIM.hash),
        ("latin", 1, None),
    ]
    got = c("workflows.get", name="latin")
    assert got["workflow"] is None and [p["code"] for p in got["problems"]] == ["unreadable"]
    got = c("workflows.preview", name="latin", dccs=["maya"])
    assert [p["code"] for p in got["problems"]] == ["unreadable"]

    document = dict(ANIM.to_dict(), name="latin")
    error = _error(c, "workflows.save", workflow=document)
    assert error["data"]["reason"] == "exists"
    saved = c("workflows.save", workflow=document, overwrite=True)
    assert saved["saved"] is True and saved["problems"] == []
    kept = library.directory / "_deleted" / "latin-broken.json"
    assert kept.read_bytes() == text

    path.write_bytes(text)
    assert c("workflows.delete", name="latin")["moved_to"] == str(kept)
    assert kept.read_bytes() == text and not path.exists()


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


@pytest.fixture
def jane(api, backend, tmp_path, opened):
    """Jane Doe's calls into the project. She is external: she has only what ``grant`` gives."""
    engine = api.project(opened["handle"]).engine
    engine.create_principal(opened["project"]["id"], "Jane Doe", "external")
    dispatcher = Dispatcher(
        SidecarApi(
            Principal("jane", "Jane Doe", "external"),
            store_factory=lambda root, actor: MemoryStore(actor, backend),
            host="ws2",
        )
    )
    opening = {"project_root": str(tmp_path), "policy": "grants"}
    handle = dispatcher.call("project.open", opening)["handle"]

    def call(method, **params):
        return dispatcher.call(method, {"handle": handle, **params})

    return call


def test_save_needs_manage_settings(api, opened, library, jane):
    engine = api.project(opened["handle"]).engine
    project = opened["project"]["id"]
    grant(engine, project, "jane", project, ["read_meta"])
    call = jane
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
    # Reading needs no more; choosing a workflow needs the right metadata does.
    assert call("workflows.from_category", category="Model")["name"] == "model"
    refused = _error(call, "metadata.set", record_id=project, key="fps", value=25)
    error = _error(call, "workflows.select", record_id=project, name="anim")
    assert error["code"] == refused["code"] == PERMISSION_DENIED
    assert call("workflows.users") == {"users": [], "hidden": 0}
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


def test_delete_names_who_still_uses_it(opened, library):
    c = opened["call"]
    library.write(ANIM)
    shot = opened["shot"]["id"]
    c("workflows.select", record_id=shot, name="anim", categories=["Animation"])
    c("workflows.select", record_id=opened["project"]["id"], name="anim")
    before = _files(library)
    error = _error(c, "workflows.delete", name="anim")
    assert error["code"] == WORKFLOW_ERROR
    assert "used by Demo, SEQ01/SH010 (Animation)" in error["message"]
    assert error["data"]["reason"] == "in_use"
    assert error["data"]["users"] == c("workflows.users", name="anim")["users"]
    assert _files(library) == before
    deleted = c("workflows.delete", name="anim", force=True)
    assert deleted["deleted"] is True
    assert [u["path"] for u in deleted["users"]] == ["", "SEQ01/SH010"]


def test_delete_counts_places_the_caller_may_not_read(api, opened, library, jane):
    c = opened["call"]
    library.write(ANIM)
    engine = api.project(opened["handle"]).engine
    project, seq = opened["project"]["id"], opened["seq"]["id"]
    other = c("create.subproject", parent_id=project, name="SECRET", subproject_type="sequence")
    c("workflows.select", record_id=other["id"], name="anim", categories=["Model", "Rig"])
    grant(engine, project, "jane", project, ["manage_settings"])
    grant(engine, project, "jane", seq, ["read_meta"])
    hidden = [
        {"hidden": True, "kind": "subproject", "category": category, "name": "anim"}
        for category in ("Model", "Rig")
    ]

    assert jane("workflows.users", name="anim") == {"users": [], "hidden": 2}
    error = _error(jane, "workflows.delete", name="anim")
    assert error["message"].endswith("is still used by 2 places you may not see")
    assert (error["data"]["reason"], error["data"]["users"]) == ("in_use", hidden)
    c("workflows.select", record_id=seq, name="anim")
    (shown,) = jane("workflows.users", name="anim")["users"]
    error = _error(jane, "workflows.delete", name="anim")
    assert error["message"].endswith("used by SEQ01 and 2 places you may not see")
    assert error["data"]["users"] == [shown, *hidden]
    assert "SECRET" not in json.dumps(error) and other["id"] not in json.dumps(error)
    assert library.exists("anim")
    c("workflows.select", record_id=other["id"], name=None, categories=["Rig"])
    error = _error(jane, "workflows.delete", name="anim")
    assert error["message"].endswith("used by SEQ01 and 1 place you may not see")
    deleted = jane("workflows.delete", name="anim", force=True)
    assert deleted["users"] == [shown, hidden[0]]
    # Nothing is hidden from someone who may read everything.
    assert c("workflows.users", name="anim")["hidden"] == 0


def test_default_is_deleted_though_a_place_names_it(opened, library):
    """A publish there goes on with the built-in default."""
    c = opened["call"]
    library.write(Workflow(name="default", steps=ANIM.steps))
    c("workflows.select", record_id=opened["seq"]["id"], name="default")
    deleted = c("workflows.delete", name="default")
    assert [u["path"] for u in deleted["users"]] == ["SEQ01"]
    assert c("workflows.selected", record_id=opened["category"]["id"])["builtin"] is True


def test_select_then_users(opened, library):
    c = opened["call"]
    library.write(ANIM)
    library.write(Workflow(name="rig", steps=ANIM.steps))
    project, task = opened["project"]["id"], opened["task"]["id"]
    assert c("workflows.users") == {"users": [], "hidden": 0}
    selected = c("workflows.select", record_id=project, name="anim", categories=["Animation"])
    row = {
        "record_id": project,
        "kind": "project",
        "label": "Demo",
        "path": "",
        "category": "Animation",
        "name": "anim",
    }
    assert selected == {"value": {"Animation": "anim"}, "users": [row]}
    assert c("workflows.selected", record_id=opened["category"]["id"])["name"] == "anim"
    c("workflows.select", record_id=task, name="rig")
    assert c("workflows.users", name="anim") == {"users": [row], "hidden": 0}
    (rig,) = c("workflows.users", name="rig")["users"]
    assert (rig["path"], rig["category"]) == ("SEQ01/SH010/anim", "*")
    # Back to what the project selects.
    assert c("workflows.select", record_id=task, name=None) == {"value": None, "users": [row]}
    assert c("workflows.select", record_id=task, name="default")["value"] == "default"


def test_select_refuses_a_bad_name_place_or_category(opened, library):
    c = opened["call"]
    library.write(ANIM)
    project = opened["project"]["id"]
    for name in ("../x", "Model", "", "anim\n"):
        error = _error(c, "workflows.select", record_id=project, name=name)
        assert error["code"] == INVALID_PARAMS, name
    error = _error(c, "workflows.select", record_id=project, name="missing")
    assert error["code"] == WORKFLOW_ERROR and "missing" in error["message"]
    error = _error(c, "workflows.select", record_id=opened["category"]["id"], name="anim")
    assert error["code"] == INVALID_VALUE
    # No category ticked is not every category.
    for categories in ([], [""], [1]):
        error = _error(c, "workflows.select", record_id=project, name="anim", categories=categories)
        assert error["code"] == INVALID_PARAMS, categories
    assert c("workflows.users") == {"users": [], "hidden": 0}


def test_from_category(opened, library):
    c = opened["call"]
    definition = {
        "type": "asset",
        "validations": ["ngons", "studio_only"],
        "extracts": ["source"],
        "settings": {"ngons": {"limit": 3}},
    }
    c("settings.set", scope="project", section="categories", key="Model", value=definition)
    made = c("workflows.from_category", category="Model")
    plugins = c("plugins.catalog")["plugins"]
    expected = workflow_from_category("model", "Model", definition, plugins)
    assert made == {"name": "model", "workflow": expected.to_dict(), "existing": None}
    assert [s["plugin"] for s in made["workflow"]["steps"]][:3] == [
        "ngons",
        "studio_only",
        "source",
    ]
    assert not library.directory.exists()

    # The lists as they stand in the window, not as stored.
    window = {"validations": [], "extracts": ["alembic"]}
    made = c("workflows.from_category", category="Model", definition=window)
    expected = workflow_from_category("model", "Model", window, plugins)
    assert made["workflow"] == expected.to_dict()
    error = _error(
        c, "workflows.from_category", category="Model", definition={"validations": "ngons"}
    )
    assert error["code"] == INVALID_VALUE

    c("workflows.save", workflow=made["workflow"])
    again = c("workflows.from_category", category="Model")
    assert again["name"] == again["workflow"]["name"] == "model_2"
    assert again["existing"] is None
    project = opened["project"]["id"]
    c("workflows.select", record_id=project, name="model", categories=["Model"])
    assert c("workflows.from_category", category="Model")["existing"] == "model"
    assert c("workflows.from_category", category="Rig")["existing"] is None
    # A project's own default.json is what its other categories publish with.
    library.write(Workflow(name="default", steps=ANIM.steps))
    assert c("workflows.from_category", category="Rig")["existing"] == "default"
    # Selected, but its file is gone.
    c("workflows.delete", name="model", force=True)
    assert c("workflows.from_category", category="Model")["existing"] is None


def test_from_category_makes_a_valid_name(opened, library):
    c = opened["call"]
    lists = {"validations": [], "extracts": ["source"]}

    def name(category):
        made = c("workflows.from_category", category=category, definition=lists)
        assert made["workflow"]["label"] == category
        return made["name"]

    assert name("Look Dev") == "look_dev"
    # default.json is what every category without a selection publishes with.
    assert name("Default") == "default_2"
    # Windows has no file of these names, whatever the extension.
    assert [name(n) for n in ("Aux", "COM1", "Com")] == ["aux_2", "com1_2", "com"]
    long = "x" * 80
    first = name(long)
    library.write(Workflow(name=first, steps=ANIM.steps))
    assert name(long) != first


MAYA_ONLY = """
from tik_manager5.plugins import ValidationResult, Validator

class MayaOnly(Validator):
    name = "maya_only"
    dcc = "maya"

    def check(self, context):
        return ValidationResult.ok()
"""


@pytest.fixture
def maya_plugin(tmp_path, monkeypatch):
    commons = tmp_path / "commons"
    monkeypatch.setenv("TIK_STUDIO", str(commons))
    folder = commons / "plugins" / "maya"
    folder.mkdir(parents=True)
    (folder / "maya_only.py").write_text(MAYA_ONLY)


MIXED = {
    "name": "mixed",
    "steps": [
        {"id": "m", "plugin": "maya_only", "kind": "validator"},
        {"id": "typo", "plugin": "no_such_check", "kind": "validator"},
        {"id": "source", "plugin": "source", "kind": "extractor"},
    ],
}


def test_preview(opened, library, maya_plugin):
    c = opened["call"]
    dccs = ["maya", "houdini"]
    got = c("workflows.preview", workflow=MIXED, dccs=dccs)
    assert got["dccs"] == dccs and list(got["previews"]) == dccs
    assert got["unknown"] == ["typo"]
    assert [(p["code"], p["step"]) for p in got["problems"]] == [("unknown_plugin", "typo")]
    assert "dccs" not in got["problems"][0]
    assert got["previews"]["maya"]["unavailable"] == ["typo"]
    assert got["previews"]["houdini"]["unavailable"] == ["m", "typo"]
    assert got["previews"]["maya"]["dcc"] == "maya"

    c("workflows.save", workflow=MIXED)
    assert c("workflows.preview", name="mixed", dccs=dccs) == got
    # Without dccs: every DCC the catalog lists.
    assert c("workflows.preview", name="mixed")["dccs"] == c("plugins.catalog")["dccs"]

    assert _error(c, "workflows.preview")["code"] == INVALID_PARAMS
    both = _error(c, "workflows.preview", name="mixed", workflow=MIXED)
    assert both["code"] == INVALID_PARAMS
    assert _error(c, "workflows.preview", name="../x")["code"] == INVALID_PARAMS


def test_preview_of_a_workflow_for_one_dcc(opened, maya_plugin):
    """The other DCCs answer with why it does not run there; the call does not fail."""
    c = opened["call"]
    got = c("workflows.preview", workflow=dict(MIXED, dcc="maya"), dccs=["maya", "houdini"])
    assert got["previews"]["maya"]["unavailable"] == ["typo"]
    assert list(got["previews"]["houdini"]) == ["error"]
    assert "the workflow is for maya, not houdini" in got["previews"]["houdini"]["error"]
    assert got["unknown"] == ["typo"]
    assert [p["code"] for p in got["problems"]] == ["unknown_plugin"]


CACHE_EXTRACTOR = """
from tik_manager5.plugins import Extractor

class {cls}(Extractor):
    name = "{name}"
    dcc = "{dcc}"
    role = "cache"
"""


@pytest.fixture
def cache_plugins(tmp_path, monkeypatch):
    """Two Maya extractors and a Houdini one, all writing the role ``cache``."""
    commons = tmp_path / "commons"
    monkeypatch.setenv("TIK_STUDIO", str(commons))
    for name, dcc in (("m_cache", "maya"), ("m_other", "maya"), ("h_cache", "houdini")):
        folder = commons / "plugins" / dcc
        folder.mkdir(parents=True, exist_ok=True)
        text = CACHE_EXTRACTOR.format(cls=name.title().replace("_", ""), name=name, dcc=dcc)
        (folder / f"{name}.py").write_text(text)


def _extracts(*plugins):
    steps = [{"id": p, "plugin": p, "kind": "extractor"} for p in plugins]
    return {"name": "draft", "steps": steps}


def test_preview_checks_wiring_per_dcc(opened, cache_plugins):
    """Extractors of different DCCs never run together, so one role is no collision."""
    c = opened["call"]
    dccs = ["maya", "houdini"]
    got = c("workflows.preview", workflow=_extracts("source", "m_cache", "h_cache"), dccs=dccs)
    assert got["problems"] == [] and got["unknown"] == []
    assert got["previews"]["maya"]["unavailable"] == ["h_cache"]
    assert got["previews"]["houdini"]["unavailable"] == ["m_cache"]

    # Both in Maya: Maya cannot run it, and the problem says where.
    got = c("workflows.preview", workflow=_extracts("source", "m_cache", "m_other"), dccs=dccs)
    assert [(p["code"], p["step"], p["dccs"]) for p in got["problems"]] == [
        ("duplicate_role", "m_other", ["maya"])
    ]
    assert list(got["previews"]["maya"]) == ["error"]
    assert got["previews"]["houdini"]["unavailable"] == ["m_cache", "m_other"]

    # Houdini has none of the extracts, so it publishes the scene file: files are written.
    got = c("workflows.preview", workflow=_extracts("m_cache"), dccs=dccs)
    assert got["previews"]["houdini"]["fallback"] == "source"
    assert got["problems"] == []


def test_preview_says_when_no_step_writes_files(opened, cache_plugins, monkeypatch):
    """Without a scene extractor to fall back on, it is true, in the DCCs it is true for."""
    monkeypatch.setattr("tik_manager5.sidecar.plugins.builtin_folder", lambda: None)
    dccs = ["maya", "houdini"]
    got = opened["call"]("workflows.preview", workflow=_extracts("m_cache"), dccs=dccs)
    assert got["previews"]["houdini"]["fallback"] == ""
    assert [(p["code"], p["dccs"]) for p in got["problems"]] == [("no_extractor", ["houdini"])]


def test_preview_reports_a_problem_of_several_dccs_once(opened, cache_plugins):
    c = opened["call"]
    needs = {"id": "v", "plugin": "no_such_check", "kind": "validator", "requires": ["usd"]}
    draft = {"name": "draft", "steps": [{"id": "source", "plugin": "source"}, needs]}
    dccs = ["maya", "houdini"]
    got = c("workflows.preview", workflow=draft, dccs=dccs)
    assert got["unknown"] == ["v"]
    unknown, missing = got["problems"]
    assert unknown["code"] == "unknown_plugin" and "dccs" not in unknown
    assert missing["code"] == "missing_input" and missing["dccs"] == dccs
    # A DCC the file is not for says nothing about its wiring.
    got = c("workflows.preview", workflow=dict(draft, dcc="maya"), dccs=dccs)
    assert [p.get("dccs") for p in got["problems"]] == [None, ["maya"]]


SAME_NAME = """
from tik_manager5.plugins import Extractor, ValidationResult, Validator

class Same{base}({base}):
    name = "same"
    dcc = "{dcc}"

    def check(self, context):
        return ValidationResult.ok()
"""


def test_preview_ambiguous_plugin(opened, tmp_path, monkeypatch):
    """A name is ambiguous when one DCC has it as both kinds, not when two DCCs differ."""
    commons = tmp_path / "commons"
    monkeypatch.setenv("TIK_STUDIO", str(commons))

    def install(base, dcc):
        folder = commons / "plugins" / dcc
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"same_{base.lower()}.py").write_text(SAME_NAME.format(base=base, dcc=dcc))

    install("Validator", "maya")
    install("Extractor", "houdini")
    c = opened["call"]
    steps = [{"id": "source", "plugin": "source"}, {"id": "s", "plugin": "same"}]
    params = {"workflow": {"name": "draft", "steps": steps}, "dccs": ["maya", "houdini"]}
    assert c("workflows.preview", **params)["problems"] == []
    install("Extractor", "maya")
    got = c("workflows.preview", **params)
    assert [(p["code"], "dccs" in p) for p in got["problems"]] == [("ambiguous_plugin", False)]
    assert got["unknown"] == []
    # Maya may have an extractor here: it does not say that no step writes files.
    params["workflow"]["steps"] = steps[1:]
    got = c("workflows.preview", **params)
    assert [p["code"] for p in got["problems"]] == ["ambiguous_plugin"]


def test_preview_of_a_broken_workflow(opened, monkeypatch):
    c = opened["call"]
    # Nothing can be said of the plugins, so they are not loaded.
    monkeypatch.setattr("tik_manager5.sidecar.plugins.load_plugins", None)
    steps = [
        {"id": "a", "plugin": "source", "after": ["b"]},
        {"id": "b", "plugin": "ngons", "after": ["a"]},
    ]
    cases = [
        ({"workflow": {"name": "draft", "steps": steps}}, "cycle"),
        ({"workflow": {"name": "draft", "steps": [{"id": "a", "plugin": ""}]}}, "invalid_step"),
        ({"workflow": {"name": "draft"}}, "invalid"),
        ({"name": "missing"}, "not_found"),
    ]
    for params, code in cases:
        got = c("workflows.preview", dccs=["maya", "houdini"], **params)
        assert [p["code"] for p in got["problems"]] == [code]
        assert [list(x) for x in got["previews"].values()] == [["error"], ["error"]]
        assert got["unknown"] == []
