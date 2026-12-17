"""project.check_new, project.create and tm4.* — the hub's New Project and Import TM4
Project, with no project open, against real folders and the file store."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest

from tik_manager5.engine import Principal
from tik_manager5.engine.errors import InvalidMetadata
from tik_manager5.engine.new_project import check_new_project, parse_project_metadata
from tik_manager5.sidecar.api import Dispatcher, SidecarApi
from tik_manager5.sidecar.errors import RpcError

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
    # Locked to TM4 commons abc123, which no studio here came from (TM5-126).
    assert "import it first" in status["studio"]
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
    from tik_manager5.importers.tm4 import TM4Importer

    def boom(self, store, principal, progress=None):
        raise RpcError("disk full")

    monkeypatch.setattr(TM4Importer, "apply", boom)
    status = wait_for(rpc, rpc.call("tm4.import", {"tm4_path": str(tm4)})["job"])
    assert status["state"] == "failed"
    assert status["error"] == {"message": "disk full", "type": "RpcError"}


def _imported_records(tm4):
    from tik_manager5.sidecar.api import file_store_factory

    return list(file_store_factory(tm4, "reader@ws1").iter_records("work_version"))


def test_import_in_an_untrusted_sidecar_takes_the_principal_only_as_a_request(tm4):
    # Open mode honours it, but the records say the login was not the evidence.
    rpc = Dispatcher(SidecarApi(host="ws1"))
    job = rpc.call("tm4.import", {"tm4_path": str(tm4), "principal": "mallory"})["job"]
    status = wait_for(rpc, job)
    assert status["state"] == "done", status
    records = _imported_records(tm4)
    assert records
    assert all(r.meta["identity"]["source"] == "requested" for r in records)


def test_import_with_no_principal_acts_as_the_sidecars_request(tm4):
    # --principal on the sidecar: the import resolves who acts as project.open does.
    rpc = Dispatcher(SidecarApi(host="ws1", requested="mallory"))
    status = wait_for(rpc, rpc.call("tm4.import", {"tm4_path": str(tm4)})["job"])
    assert status["state"] == "done", status
    records = _imported_records(tm4)
    assert records  # created_by stays the TM4 author; meta.identity says who imported
    assert all(r.meta["identity"]["source"] == "requested" for r in records)


def test_import_in_an_untrusted_sidecar_refuses_a_principal_outside_open_mode(tm4, monkeypatch):
    monkeypatch.setattr("tik_manager5.engine.access.mode_for", lambda engine: "guardrails")
    rpc = Dispatcher(SidecarApi(host="ws1"))
    job = rpc.call("tm4.import", {"tm4_path": str(tm4), "principal": "mallory"})["job"]
    status = wait_for(rpc, job)
    assert status["state"] == "failed" and "mallory" in status["error"]["message"]
    assert _imported_records(tm4) == []


def test_methods_need_no_handle():
    from tik_manager5.sidecar.api import REGISTRY

    for name in ("project.check_new", "project.create", "tm4.preview", "tm4.import"):
        assert "handle" not in {p.name for p in REGISTRY[name].params}


def test_progress_reaches_the_total(tm4):
    from tik_manager5.importers.tm4 import TM4Importer
    from tik_manager5.store.memory import MemoryStore

    seen = []
    TM4Importer(tm4).apply(MemoryStore("x"), "arda", lambda d, t: seen.append((d, t)))
    assert seen[-1][0] == seen[-1][1] and seen == sorted(seen)


# project.templates / project.create with a template / project.save_template --------
def test_templates_lists_tm4s_with_a_preview_and_the_default(rpc, tmp_path, monkeypatch):
    user = tmp_path / "user"
    user.mkdir()
    (user / "broken.json").write_text("{")
    monkeypatch.setenv("TIK_USER_TEMPLATES", str(user))
    out = rpc.call("project.templates")
    assert out["default"] == "empty"
    assert [t["name"] for t in out["templates"]] == [
        "Empty Project",
        "Simple Project",
        "Asset Project",
        "Asset-Shot Project",
        "Asset-Sequence Project",
    ]
    shot = out["templates"][3]
    assert shot["id"] == "asset_shot" and shot["origin"] == "builtin" and shot["source"] is None
    assert shot["description"] == "Assets (Characters, Props, Environment, Vehicles) and Shots."
    assert shot["metadata"] == {"resolution": "1920x1080", "fps": "25", "mode": "global"}
    assert shot["summary"] == "6 subprojects, 1 task, 11 categories"
    assert shot["counts"] == {"subproject": 6, "task": 1, "category": 11}
    assert [(r["depth"], r["kind"], r["name"]) for r in shot["preview"]] == [
        (0, "subproject", "Assets"),
        (1, "subproject", "Characters"),
        (1, "subproject", "Props"),
        (1, "subproject", "Environment"),
        (1, "subproject", "Vehicles"),
        (0, "subproject", "Shots"),
        (0, "task", "main"),
    ]
    assert shot["preview"][5]["type"] == "shot" and shot["preview"][5]["metadata"] == {
        "mode": "shot"
    }
    assert shot["main_task"]["categories"][:4] == ["Model", "Assembly", "LookDev", "Rig"]
    assert out["problems"] == [
        {"source": str(user / "broken.json"), "message": f"{user / 'broken.json'}: is not valid JSON (line 1, column 2: Expecting property name enclosed in double quotes)"}  # noqa: E501
    ]  # fmt: skip
    assert out["user_folder"] == str(user) and out["studio_folders"] == []


def test_create_from_a_template_opens_with_its_tree(rpc, tmp_path):
    out = rpc.call(
        "project.create",
        {
            "parent_folder": str(tmp_path),
            "name": "Spring",
            "template": "asset_shot",
            "metadata": {"fps": "24", "resolution": "", "end_frame": "1100"},
        },
    )
    assert out["template"]["id"] == "asset_shot"
    assert out["project"]["body"]["settings"] == {
        "template": {"id": "asset_shot", "name": "Asset-Shot Project"}
    }
    # Project metadata: the template's, with the typed fps, resolution dropped, end_frame added.
    assert [(r["body"]["field"], r["body"]["value"]) for r in out["metadata"]] == [
        ("metadata.fps", 24.0),
        ("metadata.mode", "global"),
        ("metadata.end_frame", 1100),
    ]
    kinds = [r["kind"] for r in out["structure"]]
    assert (
        kinds.count("subproject") == 6
        and kinds.count("task") == 1
        and kinds.count("category") == 11
    )
    opened = rpc.call("project.open", {"project_root": out["project_root"]})
    nodes = rpc.call("project.tree", {"handle": opened["handle"]})["nodes"]
    by_id = {n["id"]: n for n in nodes}
    paths = sorted(
        "/".join(
            [by_id[a]["label"] for a in _ancestors(by_id, n) if by_id[a]["kind"] != "project"]
            + [n["label"]]
        )
        for n in nodes
        if n["kind"] in ("subproject", "task")
    )
    assert paths == [
        "Assets",
        "Assets/Characters",
        "Assets/Environment",
        "Assets/Props",
        "Assets/Vehicles",
        "Shots",
        "main",
    ]
    main = next(n for n in nodes if n["label"] == "main")
    assert [n["label"] for n in nodes if n.get("parent_id") == main["id"]] == [
        "Model", "Assembly", "LookDev", "Rig", "Animation", "Layout", "Lighting", "Fx", "Comp",
        "Temp", "Garbage",
    ]  # fmt: skip


def _ancestors(by_id, node):
    out = []
    parent = node.get("parent_id")
    while parent:
        out.insert(0, parent)
        parent = by_id[parent].get("parent_id")
    return out


def test_create_with_an_unknown_template_writes_nothing(rpc, tmp_path):
    error = error_of(
        rpc, "project.create", {"parent_folder": str(tmp_path), "name": "X", "template": "nope"}
    )
    assert error["data"]["type"] == "InvalidTemplate"
    assert error["message"].startswith("There is no template “nope”. The templates are: empty,")
    assert not (tmp_path / "X").exists()


def test_save_template_from_an_open_project(rpc, tmp_path, monkeypatch):
    user = tmp_path / "user"
    monkeypatch.setenv("TIK_USER_TEMPLATES", str(user))
    out = rpc.call(
        "project.create", {"parent_folder": str(tmp_path), "name": "A", "template": "asset_only"}
    )
    opened = rpc.call("project.open", {"project_root": out["project_root"]})
    saved = rpc.call("project.save_template", {"handle": opened["handle"], "name": "Our Assets"})
    assert saved["path"] == str(user / "our_assets.json")
    assert saved["template"]["origin"] == "user" and saved["template"]["summary"].startswith(
        "5 subprojects, 1 task"
    )
    names = [t["id"] for t in rpc.call("project.templates")["templates"]]
    assert names[-1] == "our_assets"
    error = error_of(
        rpc, "project.save_template", {"handle": opened["handle"], "name": "Our Assets"}
    )
    assert error["data"]["type"] == "InvalidTemplate" and "already exists" in error["message"]
    again = rpc.call(
        "project.save_template",
        {"handle": opened["handle"], "name": "Our Assets", "overwrite": True},
    )
    assert again["path"] == saved["path"]
    made = rpc.call(
        "project.create", {"parent_folder": str(tmp_path), "name": "B", "template": "Our Assets"}
    )
    assert [r["body"]["name"] for r in made["structure"] if r["kind"] == "subproject"] == [
        "Assets", "Characters", "Props", "Environment", "Vehicles",
    ]  # fmt: skip


# Make This Folder a Project (TM5-158) ---------------------------------------------------
def test_a_folder_with_files_becomes_a_project_in_place(rpc, tmp_path):
    folder = tmp_path / "old_show"
    (folder / "plates").mkdir(parents=True)
    (folder / "plates" / "a.exr").write_bytes(b"exr")
    checked = rpc.call(
        "project.check_new", {"parent_folder": "", "name": "Old Show", "folder": str(folder)}
    )
    assert checked["ok"] and checked["project_root"] == str(folder)
    made = rpc.call(
        "project.create",
        {"parent_folder": "", "name": "Old Show", "folder": str(folder), "template": "simple"},
    )
    assert made["project_root"] == str(folder) and made["structure"]
    assert (folder / ".tik").is_dir() and (folder / "plates" / "a.exr").read_bytes() == b"exr"
    again = rpc.call("project.check_new", {"parent_folder": "", "name": "X", "folder": str(folder)})
    assert again["code"] == "already_project"
    inner = folder / "plates"
    inside = rpc.call("project.check_new", {"parent_folder": "", "name": "X", "folder": str(inner)})
    assert inside["code"] == "inside_project" and "inside the project" in inside["problem"]
    nested = rpc.call("project.check_new", {"parent_folder": str(folder), "name": "Nested"})
    assert nested["code"] == "inside_project"


def test_a_drive_root_or_the_home_folder_never_becomes_a_project(tmp_path, monkeypatch):
    from tik_manager5.engine.new_project import check_adopt_folder

    assert check_adopt_folder(Path(tmp_path.anchor), "Root").code == "drive_root"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # where Windows looks for "~"
    assert check_adopt_folder(tmp_path, "Home").code == "home_folder"
    assert check_adopt_folder(tmp_path / "missing", "X").code == "folder_missing"


def test_a_sidecar_runtime_folder_in_home_does_not_make_home_a_project(tmp_path, monkeypatch):
    """A ~/.tik/run left by older sidecars (before the runtime folder moved) holds no store."""
    from tik_manager5.engine.new_project import check_adopt_folder, unsafe_project_folder
    from tik_manager5.sidecar.discovery import write_discovery

    home = tmp_path / "home"
    (home / "projects" / "Old").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    write_discovery(home / ".tik" / "run", {"pid": 1, "port": 1, "token": "t"})
    assert check_new_project(str(home / "projects"), "Show").ok
    assert unsafe_project_folder(home / "projects" / "Show") is None
    assert check_adopt_folder(home / "projects" / "Old", "Old").ok
    (home / ".tik" / "records").mkdir()  # a real store makes it a project again
    assert check_new_project(str(home / "projects"), "Show").code == "inside_project"


def test_the_runtime_folder_without_xdg_runtime_dir_is_not_under_home_tik(tmp_path, monkeypatch):
    """The sidecar's fallback runtime folder must not create ~/.tik (TM5 project marker)."""
    import sys

    from tik_manager5.sidecar import discovery

    if discovery._IS_WINDOWS:
        pytest.skip("Windows keeps it under %LOCALAPPDATA%")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    for platform in ("linux", "darwin"):
        monkeypatch.setattr(sys, "platform", platform)
        folder = discovery.default_runtime_dir()
        assert home / ".tik" not in (folder, *folder.parents)
        assert home in folder.parents
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    assert discovery.default_runtime_dir() == tmp_path / "cache" / "tik" / "run"


def test_save_template_for_the_studio_and_manage_it(rpc, tmp_path, monkeypatch):
    """TM5-164: Save for Me or the Studio; the manager renames, duplicates and trashes."""
    out = rpc.call(
        "project.create", {"parent_folder": str(tmp_path), "name": "A", "template": "asset_only"}
    )
    handle = rpc.call("project.open", {"project_root": out["project_root"]})["handle"]
    error = error_of(
        rpc, "project.save_template", {"handle": handle, "name": "Ours", "scope": "studio"}
    )
    assert "no studio folder" in error["message"]
    studio = tmp_path / "studio"
    monkeypatch.setenv("TIK_STUDIO", str(studio))
    # Studios are made on purpose (TM5-121): saving for one never makes it.
    error = error_of(
        rpc, "project.save_template", {"handle": handle, "name": "Ours", "scope": "studio"}
    )
    assert "Create studio here" in error["message"]
    studio.mkdir()
    rpc.call("studio.init", {"folder": str(studio), "name": "Studio"})
    saved = rpc.call("project.save_template", {"handle": handle, "name": "Ours", "scope": "studio"})
    assert saved["path"] == str(studio / "templates" / "ours.json") and saved["scope"] == "studio"
    listed = rpc.call("project.templates")
    assert listed["studio_folder"] == str(studio / "templates")
    rows = {t["id"]: t for t in listed["templates"]}
    assert rows["ours"]["origin"] == "studio" and rows["ours"]["editable"] == "studio"
    assert rows["empty"]["editable"] is None

    renamed = rpc.call("templates.rename", {"source": saved["path"], "name": "Studio Show"})
    assert renamed["path"] == str(studio / "templates" / "studio_show.json")
    copy = rpc.call("templates.duplicate", {"source": renamed["path"], "name": "Mine"})
    assert copy["template"]["editable"] == "user" and copy["template"]["name"] == "Mine"
    trashed = rpc.call("templates.delete", {"source": renamed["path"]})
    assert ".trash" in trashed["trashed"]
    assert "studio_show" not in {t["id"] for t in rpc.call("project.templates")["templates"]}
    error = error_of(rpc, "templates.delete", {"source": str(tmp_path / "nope.json")})
    assert error["data"]["type"] == "InvalidTemplate"


def test_a_work_deleted_permanently_leaves_the_tree_and_frees_its_name(opened):
    c, work = opened["call"], opened["work"]
    c("purge.delete_permanently", record_ids=[work["id"]])
    for include_deleted in (False, True):
        nodes = c("project.tree", include_deleted=include_deleted)["nodes"]
        assert work["id"] not in {n["id"] for n in nodes}
    again = c("create.work", category_id=opened["category"]["id"], name="main", dcc="maya")
    nodes = c("project.tree", include_deleted=True)["nodes"]
    assert [n["id"] for n in nodes if n["kind"] == "work"] == [again["id"]]
