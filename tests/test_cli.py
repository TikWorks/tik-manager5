"""The ``tik`` command line, driven through ``main([...])``."""

from __future__ import annotations

import json
import shutil
import threading
import types

import pytest

from tik_manager5.cli import main
from tik_manager5.commands._common import take_inventory
from tik_manager5.engine import Engine, Principal
from tik_manager5.engine.publishing import MANIFEST_NAME
from tik_manager5.engine.work_versions import latest_pointer
from tik_manager5.store.fs import FileStore
from tik_manager5.store.fs.conflicts import claim_filename
from tik_manager5.store.fs.names import encode_component

from .integration.scenario import build


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    ids = build(root)
    return root, ids


def _store(root):
    return FileStore(root / ".tik", "test@ws")


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def test_help_and_no_command(capsys):
    code, out, _ = _run(capsys)
    assert code == 0 and "init" in out and "verify" in out
    with pytest.raises(SystemExit):
        main(["--version"])


# init ------------------------------------------------------------------------


def test_init_creates_project(tmp_path, capsys):
    root = tmp_path / "new"
    code, out, _ = _run(capsys, "init", root, "--name", "My Show", "--user", "arda")
    assert code == 0
    assert "Created project 'My Show'" in out
    projects = list(_store(root).iter_records("project"))
    assert [p.body["name"] for p in projects] == ["My Show"]
    assert projects[0].created_by == "arda"
    assert (root / ".tik" / "events").is_dir()
    # The engine can pick it up from here.
    eng = Engine.open(root, Principal("arda"))
    subproject = eng.create_subproject(projects[0].id, "assets", "asset")
    assert eng.children(projects[0].id)[0].id == subproject.id


def test_init_refuses_existing_project(tmp_path, capsys):
    root = tmp_path / "new"
    assert _run(capsys, "init", root, "--name", "A")[0] == 0
    code, _, err = _run(capsys, "init", root, "--name", "B")
    assert code == 1
    assert "already holds a project" in err
    assert len(list(_store(root).iter_records("project"))) == 1


def test_init_refuses_a_folder_inside_another_project(tmp_path, capsys):
    root = tmp_path / "show"
    assert _run(capsys, "init", root, "--name", "Show")[0] == 0
    code, _, err = _run(capsys, "init", root / "assets", "--name", "Inner")
    assert code == 1 and "inside the project" in err and "--force" in err
    assert _run(capsys, "init", root / "assets", "--name", "Inner", "--force")[0] == 0


def test_init_separate_metadata_root(tmp_path, capsys):
    root, meta = tmp_path / "proj", tmp_path / "meta"
    code, _, _ = _run(capsys, "init", root, "--name", "A", "--metadata-root", meta)
    assert code == 0
    assert not (root / ".tik").exists()
    assert len(list(FileStore(meta, "x@y").iter_records("project"))) == 1
    code, out, _ = _run(capsys, "info", root, "--metadata-root", meta)
    assert code == 0 and "project  1" in out


# info ------------------------------------------------------------------------


def test_info_counts(project, capsys):
    root, ids = project
    code, out, _ = _run(capsys, "info", root)
    assert code == 0
    assert "Project:      Demo" in out
    assert "Abandoned claims: 1" in out
    assert "v002" in out  # the anim save that crashed
    assert "Conflicted claims: 0" in out

    code, out, _ = _run(capsys, "info", root, "--json")
    doc = json.loads(out)
    assert doc["records"]["work_version"] == 7  # 5 model + 2 anim
    assert doc["records"]["publish_version"] == 2
    assert doc["records"]["publish"] == 1  # one per work, and only the model work published
    assert doc["records"]["subproject"] == 4
    assert doc["records"]["task"] == 2
    assert doc["records"]["category"] == 2
    assert doc["records"]["annotation"] == 6  # the promote is attributed (TM5-125)
    assert doc["total_records"] == sum(doc["records"].values())
    assert [(c["stream_id"], c["number"]) for c in doc["abandoned_claims"]] == [
        (ids["anim_work"], 2)
    ]
    assert doc["conflicted_claims"] == []
    assert set(doc["event_logs"]) == {"arda@ws1", "adam@ws1"}


def test_info_reports_conflicted_claim(project, capsys):
    root, ids = project
    claims = root / ".tik" / "claims" / encode_component(ids["model_work"])
    shutil.copy(
        claims / claim_filename(1), claims / "v00001 (Adam's conflicted copy 2026-09-25).claim"
    )
    doc = json.loads(_run(capsys, "info", root, "--json")[1])
    assert [(c["number"], c["conflicted"]) for c in doc["conflicted_claims"]] == [(1, True)]
    code, out, _ = _run(capsys, "verify", root)
    assert code == 1 and "conflicted claim" in out


def test_info_on_a_plain_folder_fails(tmp_path, capsys):
    code, _, err = _run(capsys, "info", tmp_path)
    assert code == 1 and "is" in err and "tik project" in err


# verify ----------------------------------------------------------------------


def test_verify_clean_project(project, capsys):
    root, _ = project
    code, out, _ = _run(capsys, "verify", root)
    assert code == 0, out
    assert out.rstrip().endswith("OK")
    assert "2 publish versions" in out
    assert "abandoned claim" in out  # a note, not a problem


def test_verify_detects_tampered_and_missing_package_files(project, capsys):
    from tik_manager5.engine.protect import unprotect

    root, ids = project
    store = _store(root)
    geo1 = store.get_record(ids["geo1"])
    geo2 = store.get_record(ids["geo2"])
    tampered = root / geo1.body["elements"][0]["path"]
    unprotect(tampered)  # published files are read-only (TM5-125); someone forces it
    tampered.write_bytes(b"tampered")
    package2 = root / geo2.body["elements"][0]["path"].rsplit("/", 1)[0]
    unprotect(package2 / MANIFEST_NAME)  # read-only (TM5-125); Windows will not delete it otherwise
    (package2 / MANIFEST_NAME).unlink()
    code, out, _ = _run(capsys, "verify", root)
    assert code == 1
    assert "does not match its hash" in out
    assert "publish version model_Model_main v001" in out
    assert f"model_Model_main v002 ({ids['geo2']}): {MANIFEST_NAME} is missing" in out
    assert out.rstrip().endswith("FAILED")


def test_verify_checks_published_work_versions_file_by_file(project, tmp_path, capsys):
    # TM5-106/107: a published folder work version must still be what was published.
    from .integration.scenario import open_engine

    root, ids = project
    plates = tmp_path / "plates"
    plates.mkdir()
    for frame in (1001, 1002):
        (plates / f"plate.{frame}.exr").write_bytes(b"exr%d" % frame)
    eng = open_engine(root)
    _work, wv, _pv = eng.direct_publish(ids["anim_category"], "plate", plates, "Plate v1")
    # A work version changed after its save but never published is a note.
    first = eng.get(ids["model_v1"])
    (root / first.body["scene_path"]).write_text("saved by the DCC")
    code, out, _ = _run(capsys, "verify", root)
    assert code == 0, out
    assert f"work version v001 ({first.id}): changed after it was saved" in out
    # A published one that changed is a problem, naming the file.
    (root / wv.body["scene_path"] / "plate.1002.exr").write_bytes(b"repainted")
    code, out, _ = _run(capsys, "verify", root)
    assert code == 1
    assert "changed after it was published: plate.1002.exr" in out
    # Saved over through Tik Manager, its record says so: no problem (decision 0018).
    eng.save(wv.id, types.SimpleNamespace(save=lambda _path: None))
    code, out, _ = _run(capsys, "verify", root)
    assert code == 0, out


def test_verify_detects_bad_pointers(project, capsys):
    root, ids = project
    store = _store(root)
    name = latest_pointer(ids["anim_work"])
    current = store.read_pointer(name)
    # A work version of another work, then a work version where a publish version belongs.
    store.swap_pointer(name, ids["model_latest"], current.revision)
    live = f"live/{ids['publish']}"
    store.swap_pointer(live, ids["consumer"], store.read_pointer(live).revision)
    promoted = f"promoted/{ids['publish']}"
    store.swap_pointer(promoted, ids["model_work"], store.read_pointer(promoted).revision)
    code, out, _ = _run(capsys, "verify", root)
    assert code == 1
    assert f"pointer {name} points at work version v005" in out and "another parent" in out
    assert f"pointer {live} points at a work version, not a publish version" in out
    assert f"pointer {promoted} points at a work, not a publish version" in out


def test_inventory_reads_pointers_side_by_side_in_walk_order(project, monkeypatch):
    # TM5-25: pointer reads wait on the share like record reads, so they share the pool.
    root, ids = project
    store = _store(root)
    bad = store.pointer_path(latest_pointer(ids["anim_work"]))
    bad.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr("tik_manager5.store.fs.store.time.sleep", lambda _s: None)
    threads = []
    read_pointer = store.read_pointer

    def spy(name):
        threads.append(threading.current_thread().name)
        return read_pointer(name)

    monkeypatch.setattr(store, "read_pointer", spy)
    inv = take_inventory(store)
    assert threads and all(t.startswith("tik-inventory") for t in threads)
    assert list(inv.unreadable_pointers) == [latest_pointer(ids["anim_work"])]
    assert "unreadable" in inv.unreadable_pointers[latest_pointer(ids["anim_work"])]
    names = list(inv.pointers)
    walked = sorted(
        str(p.relative_to(root / ".tik" / "pointers").with_suffix("")).replace("\\", "/")
        for p in (root / ".tik" / "pointers").rglob("*.json")
    )
    assert names == [n for n in walked if n not in inv.unreadable_pointers]
    assert inv.pointers[f"live/{ids['publish']}"] == read_pointer(f"live/{ids['publish']}")


def test_verify_rebuilds_pointers_from_their_history(project, capsys):
    # TM5-125: a sync folder loses promoted/<publish>; its promoted annotation still says
    # who promoted what, so verify names it and --repair-pointers moves it back.
    root, ids = project
    store = _store(root)
    promoted = f"promoted/{ids['publish']}"
    was = store.read_pointer(promoted).value
    (root / ".tik" / "pointers" / "promoted" / f"{ids['publish']}.json").unlink()
    code, out, _ = _run(capsys, "verify", root)
    assert code == 1 and f"pointer {promoted} names nothing, its history says" in out
    assert "tik verify --repair-pointers" in out
    code, out, _ = _run(capsys, "verify", root, "--repair-pointers")
    assert code == 0, out
    assert f"repaired {promoted}: nothing -> v001" in out
    assert _store(root).read_pointer(promoted).value == was


def test_verify_notes_publish_files_that_became_writable(project, capsys):
    from tik_manager5.engine.protect import unprotect

    root, ids = project
    geo1 = _store(root).get_record(ids["geo1"])
    unprotect(root / geo1.body["elements"][0]["path"])
    code, out, _ = _run(capsys, "verify", root)
    assert code == 0, out
    assert "model_Model_main v001" in out and "1 file(s) are writable again" in out


def test_verify_detects_unreadable_and_missing_records(project, capsys):
    root, ids = project
    store = _store(root)
    store.record_path(ids["anim_v3"]).write_bytes(b"")  # half-written
    store.record_path(ids["consumer"]).unlink()  # gone
    code, out, _ = _run(capsys, "verify", root)
    assert code == 1
    assert f"record {ids['anim_v3']} is unreadable: empty or half-written" in out
    assert f"names record {ids['consumer']}, which is missing" in out
    assert "is recorded as" in out and "which is missing" in out  # the claim of the lost record
    assert f"points at {ids['anim_v3']}, which is missing" in out  # latest/<anim work>


# snapshot --------------------------------------------------------------------


def test_snapshot_lists_everything(project, tmp_path, capsys):
    root, ids = project
    out_file = tmp_path / "snaps" / "s.json"
    code, out, _ = _run(capsys, "snapshot", root, "--out", out_file)
    assert code == 0 and str(out_file) in out
    doc = json.loads(out_file.read_text())
    store = _store(root)
    records = {r.id: r for r in store.iter_records()}
    assert doc["format"] == "tik.snapshot" and doc["created_at"]
    assert set(doc["records"]) == set(records)
    for rid, entry in doc["records"].items():
        assert entry["revision"] == records[rid].revision
        assert entry["kind"] == records[rid].kind
    assert len(doc["claims"]) == 5 + 3 + 2  # model work versions, anim, publish versions
    assert doc["pointers"][latest_pointer(ids["model_work"])]["value"] == ids["model_latest"]
    assert doc["pointers"][f"live/{ids['publish']}"]["value"] == ids["geo2"]
    assert doc["pointers"][f"promoted/{ids['publish']}"]["value"] == ids["geo1"]
    assert doc["event_marks"] == {"adam@ws1": 2, "arda@ws1": len(records) - 2}

    code, out, _ = _run(capsys, "snapshot", root, "--out", "-")
    assert json.loads(out)["records"] == doc["records"]


def test_snapshot_default_name_is_dated(project, tmp_path, capsys, monkeypatch):
    root, _ = project
    monkeypatch.chdir(tmp_path)
    assert _run(capsys, "snapshot", root)[0] == 0
    [path] = tmp_path.glob("tik-snapshot-*.json")
    assert path.name[len("tik-snapshot-") :][:8].isdigit()


def test_verify_against_snapshot_after_a_bad_restore(project, tmp_path, capsys):
    root, ids = project
    snap = tmp_path / "s.json"
    assert _run(capsys, "snapshot", root, "--out", snap)[0] == 0
    code, out, _ = _run(capsys, "verify", root, "--against", snap)
    assert code == 0, out

    # Newer work after the snapshot is fine.
    Engine.open(root, Principal("arda"), host="ws1").annotate(ids["shot"], "note", "later")
    code, out, _ = _run(capsys, "verify", root, "--against", snap)
    assert code == 0 and "1 records were added after the snapshot" in out

    # A restore that lost a directory's worth of metadata.
    meta = root / ".tik"
    store = _store(root)
    store.record_path(ids["geo1"]).unlink()
    store.pointer_path(latest_pointer(ids["model_work"])).unlink()
    (meta / "claims" / encode_component(ids["anim_work"]) / claim_filename(3)).unlink()
    shutil.rmtree(meta / "events" / encode_component("adam@ws1"))
    code, out, _ = _run(capsys, "verify", root, "--against", snap)
    assert code == 1
    assert f"since snapshot: publish version record {ids['geo1']} is missing" in out
    assert f"since snapshot: pointer {latest_pointer(ids['model_work'])} is missing" in out
    assert f"since snapshot: claim {ids['anim_work']}/v00003 is missing" in out
    assert "since snapshot: event log adam@ws1 ends at seq 0, the snapshot saw 2" in out


def test_verify_against_rejects_non_snapshot(project, tmp_path, capsys):
    root, _ = project
    bogus = tmp_path / "x.json"
    bogus.write_text("{}")
    code, _, err = _run(capsys, "verify", root, "--against", bogus)
    assert code == 1 and "not a tik snapshot" in err


def test_import_tm4_dry_run_through_tik_cli(tmp_path, capsys):
    import shutil
    from pathlib import Path

    from tik_manager5.cli import main

    src = Path(__file__).parent / "fixtures" / "tm4" / "clean"
    project = tmp_path / "proj"
    shutil.copytree(src, project)
    code = main(["import-tm4", str(project), "--dry-run"])
    assert code in (0, 1)
    assert not (project / ".tik").exists()
    assert capsys.readouterr().out
