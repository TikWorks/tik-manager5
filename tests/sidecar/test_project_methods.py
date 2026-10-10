"""project.check_new, project.create and tm4.* — the hub's New Project and Import TM4
Project, with no project open, against real folders and the file store."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest

from tik.engine import Principal
from tik.engine.errors import InvalidMetadata
from tik.engine.new_project import check_new_project, parse_project_metadata
from tik.sidecar.api import Dispatcher, SidecarApi
from tik.sidecar.errors import RpcError

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "tm4"


@pytest.fixture
def rpc():
    return Dispatcher(SidecarApi(Principal("arda", "Arda", "user"), host="ws1"))


def error_of(rpc, method, params):
    response = rpc.handle({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    assert "error" in response, response
    return response["error"]


# check_new_project ---------------------------------------------------------------
def test_check_names_the_folder_after_the_project(tmp_path):
    check = check_new_project(tmp_path, "  My Show  ")
    assert check.ok and check.name == "My Show"
    assert check.project_root == str(tmp_path / "My Show")
    assert not check.renamed


def test_check_makes_the_folder_name_safe(tmp_path):
    check = check_new_project(tmp_path, "Pilot: Ep 1?")
    assert check.ok and check.folder_name == "Pilot_ Ep 1_" and check.renamed
    assert check_new_project(tmp_path, "CON").folder_name == "CON_"


@pytest.mark.parametrize(
    ("parent", "name", "code", "words"),
    [
        ("{tmp}", "", "empty_name", "Enter a project name."),
        ("{tmp}", "...", "invalid_name", "cannot be used as a folder name"),
        ("", "Demo", "no_parent", "Choose the folder"),
        ("relative/jobs", "Demo", "parent_not_absolute", "not a full path"),
        ("{tmp}/nowhere", "Demo", "parent_missing", "does not exist"),
    ],
)
def test_check_refuses_in_plain_words(tmp_path, parent, name, code, words):
    check = check_new_project(parent.format(tmp=tmp_path), name)
    assert not check.ok and check.code == code
    assert words in check.problem


def test_check_refuses_a_project_a_tm4_project_and_a_full_folder(tmp_path, rpc):
    (tmp_path / "Busy").mkdir()
    (tmp_path / "Busy" / "notes.txt").write_text("hi")
    assert check_new_project(tmp_path, "Busy").code == "not_empty"
    shutil.copytree(FIXTURES / "clean", tmp_path / "Old")
    assert "Import TM4 Project" in check_new_project(tmp_path, "Old").problem
    rpc.call("project.create", {"parent_folder": str(tmp_path), "name": "Made"})
    made = check_new_project(tmp_path, "Made")
    assert made.code == "already_project" and "Open it instead" in made.problem
    (tmp_path / "Empty").mkdir()
    assert check_new_project(tmp_path, "Empty").ok  # an empty folder is fine


def test_metadata_text_is_typed_and_checked():
    assert parse_project_metadata(
        {"fps": "25", "resolution": "2048x858", "start_frame": "1001", "end_frame": " "}
    ) == {"fps": 25.0, "resolution": [2048, 858], "start_frame": 1001}
    with pytest.raises(InvalidMetadata, match="start_frame"):
        parse_project_metadata({"start_frame": "soon"})


# project.check_new / project.create -----------------------------------------------
def test_check_new_over_rpc(rpc, tmp_path):
    out = rpc.call("project.check_new", {"parent_folder": str(tmp_path), "name": "Demo"})
    assert out == {
        "ok": True,
        "name": "Demo",
        "folder_name": "Demo",
        "project_root": str(tmp_path / "Demo"),
        "renamed": False,
        "code": None,
        "problem": None,
    }


def test_create_writes_the_project_and_its_metadata_then_it_opens(rpc, tmp_path):
    out = rpc.call(
        "project.create",
        {
            "parent_folder": str(tmp_path),
            "name": "My Show",
            "metadata": {"fps": "25", "resolution": "1920x1080", "end_frame": ""},
        },
    )
    root = tmp_path / "My Show"
    assert out["project_root"] == str(root)
    assert out["metadata_root"] == str(root / ".tik")
    assert out["project"]["body"]["name"] == "My Show"
    assert out["project"]["created_by"] == "arda"
    assert [r["body"]["field"] for r in out["metadata"]] == ["metadata.fps", "metadata.resolution"]
    opened = rpc.call("project.open", {"project_root": str(root)})
    assert [p["id"] for p in opened["projects"]] == [out["project"]["id"]]
    seen = rpc.call("metadata.get", {"handle": opened["handle"], "record_id": out["project"]["id"]})
    values = {i["key"]: i["value"] for i in seen["items"]}
    assert values == {"fps": 25.0, "resolution": [1920, 1080]}
    tree = rpc.call("project.tree", {"handle": opened["handle"]})["nodes"]
    assert [n["kind"] for n in tree] == ["project"]  # empty: no template, no tasks


def test_create_refuses_before_writing_anything(rpc, tmp_path):
    err = error_of(rpc, "project.create", {"parent_folder": str(tmp_path), "name": " "})
    assert err["data"] == {"type": "ProjectNotCreated", "code": "empty_name"}
    assert err["message"] == "Enter a project name."
    err = error_of(
        rpc,
        "project.create",
        {"parent_folder": str(tmp_path), "name": "Demo", "metadata": {"fps": "fast"}},
    )
    assert "fps" in err["message"]
    assert not (tmp_path / "Demo").exists()  # a bad value is refused before the folder


# tm4.preview / tm4.import ----------------------------------------------------------
@pytest.fixture
def tm4(tmp_path):
    root = tmp_path / "TM4 Show"
    shutil.copytree(FIXTURES / "clean", root)
    return root


def wait_for(rpc, job):
    deadline = time.monotonic() + 30
    while True:
        status = rpc.call("tm4.import_status", {"job": job})
        if status["state"] != "running":
            return status
        assert time.monotonic() < deadline, status
        time.sleep(0.02)


def test_preview_counts_what_an_import_would_make_and_writes_nothing(rpc, tm4):
    before = sorted(p.relative_to(tm4) for p in tm4.rglob("*"))
    out = rpc.call("tm4.preview", {"tm4_path": str(tm4)})
    assert sorted(p.relative_to(tm4) for p in tm4.rglob("*")) == before
    assert out["project_root"] == str(tm4) and out["metadata_root"] == str(tm4 / ".tik")
    assert out["to_create"]["subproject"] == 7 and out["to_create"]["work_version"] == 6
    assert out["found"]["publish_version"] == 3
    assert out["problems"] == [] and out["errors"] == 0
    assert out["can_import"] and out["blocked"] is None and not out["already_imported"]


@pytest.mark.parametrize(
    ("path", "words"),
    [("", "Choose the TM4 project folder."), ("rel/tm4", "not a full path")],
)
def test_preview_refuses_in_plain_words(rpc, path, words):
    err = error_of(rpc, "tm4.preview", {"tm4_path": path})
    assert err["data"]["type"] == "NotATM4Project" and words in err["message"]


def test_preview_refuses_a_folder_that_is_not_tm4(rpc, tmp_path):
    err = error_of(rpc, "tm4.preview", {"tm4_path": str(tmp_path)})
    assert "not a Tik Manager 4 project" in err["message"]
    err = error_of(rpc, "tm4.preview", {"tm4_path": str(tmp_path / "gone")})
    assert "does not exist" in err["message"]


def test_import_runs_as_a_job_and_the_project_opens(rpc, tm4):
    started = rpc.call("tm4.import", {"tm4_path": str(tm4)})
    assert started["state"] in ("running", "done") and started["job"].startswith("j-")
    status = wait_for(rpc, started["job"])
    assert status["state"] == "done", status
    assert status["done"] == status["total"] > 0
    assert status["created"]["work_version"] == 6 and status["error"] is None
    opened = rpc.call("project.open", {"project_root": status["project_root"]})
    assert len(opened["projects"]) == 1
    labels = {n["label"] for n in rpc.call("project.tree", {"handle": opened["handle"]})["nodes"]}
    assert {"Assets", "Shots", "Bob"} <= labels

    # Again: nothing new, so the preview says so and an import skips everything.
    again = rpc.call("tm4.preview", {"tm4_path": str(tm4)})
    assert again["already_imported"] and not again["can_import"]
    assert again["blocked"] == "Everything in this TM4 project is already imported."


def test_import_refuses_a_folder_holding_a_project_it_did_not_make(rpc, tm4):
    shutil.rmtree(tm4 / "Shots")  # anything; the point is the .tik below
    other = Dispatcher(SidecarApi(Principal("arda", "Arda", "user"), host="ws1"))
    handle = other.call("project.open", {"project_root": str(tm4)})["handle"]
    other.call("create.project", {"handle": handle, "name": "Hand made"})
    preview = rpc.call("tm4.preview", {"tm4_path": str(tm4)})
    assert not preview["can_import"] and "Hand made" in preview["blocked"]
    err = error_of(rpc, "tm4.import", {"tm4_path": str(tm4)})
    assert "not imported from TM4" in err["message"]


def test_import_status_of_an_unknown_job(rpc):
    err = error_of(rpc, "tm4.import_status", {"job": "j-nope"})
    assert err["data"]["type"] == "InvalidParams"


def test_import_failure_is_reported_by_the_job(rpc, tm4, monkeypatch):
    from tik.importers.tm4 import TM4Importer

    def boom(self, store, principal, progress=None):
        raise RpcError("disk full")

    monkeypatch.setattr(TM4Importer, "apply", boom)
    status = wait_for(rpc, rpc.call("tm4.import", {"tm4_path": str(tm4)})["job"])
    assert status["state"] == "failed"
    assert status["error"] == {"message": "disk full", "type": "RpcError"}


def test_methods_need_no_handle():
    from tik.sidecar.api import REGISTRY

    for name in ("project.check_new", "project.create", "tm4.preview", "tm4.import"):
        assert "handle" not in {p.name for p in REGISTRY[name].params}


def test_progress_reaches_the_total(tm4):
    from tik.importers.tm4 import TM4Importer
    from tik.store.memory import MemoryStore

    seen = []
    TM4Importer(tm4).apply(MemoryStore("x"), "arda", lambda d, t: seen.append((d, t)))
    assert seen[-1][0] == seen[-1][1] and seen == sorted(seen)
