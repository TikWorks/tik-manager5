"""``tik local ...`` (decision 0014)."""

from __future__ import annotations

import json

import pytest

from tik_manager5.cli import main
from tik_manager5.engine import Engine, Principal
from tik_manager5.engine.settings import UserSettings

ARDA = Principal("arda", "Arda")


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("TIK_USER", "arda")
    root = tmp_path / "show"
    root.mkdir()
    engine = Engine.open(root, ARDA, studio=None)
    project = engine.create_project("Show")
    engine.set_setting("localization", "policy", "default_on")
    task = engine.create_task(project.id, "hero", ["Model"])
    (category,) = engine.children(task.id, "category")
    engine.create_work(category.id, "main", "maya")
    return root


def test_status_prints_the_effective_values_and_sources(root, capsys):
    assert main(["local", "status", str(root), "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["effective"]["enabled"] is True and doc["effective"]["policy"] == "default_on"
    sources = {(i["section"], i["key"]): i["source"] for i in doc["settings"]}
    assert sources[("localization", "policy")] == "project"
    assert sources[("local_cache", "enabled")] == "default"
    assert doc["folder_problems"] == []
    assert main(["local", "status", str(root)]) == 0
    text = capsys.readouterr().out
    assert "Localization: on (policy default_on)" in text
    assert 'localization.policy = "default_on"  [project]' in text


def test_send_names_versions_or_all(root, capsys, monkeypatch, tmp_path):
    from tests.engine.conftest import FakeSceneHandler

    monkeypatch.setenv("TIK_LOCAL_FILES", str(tmp_path / "local-files"))
    engine = Engine.open(root, ARDA, studio=None)
    engine.set_setting("localization", "policy", "required")
    engine.local.forget_settings()
    (work,) = engine.index.records("work")
    version = engine.new_work_version(work.id, FakeSceneHandler(content="v1"))
    assert main(["local", "send", str(root)]) != 0
    assert "--all" in capsys.readouterr().err
    assert main(["local", "send", str(root), "--all"]) == 0
    assert capsys.readouterr().out.strip() == "ok    Sent v001 to the studio."
    assert (root / version.body["scene_path"]).read_text() == "v1"
    assert main(["local", "send", str(root), version.id, "--json"]) == 0
    (doc,) = json.loads(capsys.readouterr().out)
    assert doc["outcome"] == "already"
    assert main(["local", "send", str(root), "--all"]) == 0
    assert capsys.readouterr().out.strip() == "Nothing to send."


def test_pull_clean_verify_relink_report_lost(root, capsys, monkeypatch, tmp_path):
    from tests.engine.conftest import FakeSceneHandler

    monkeypatch.setenv("TIK_LOCAL_FILES", str(tmp_path / "local-files"))
    engine = Engine.open(root, ARDA, studio=None)
    engine.set_setting("localization", "policy", "off")
    (work,) = engine.index.records("work")
    studio = engine.new_work_version(work.id, FakeSceneHandler(content="studio"))
    engine.set_setting("localization", "policy", "required")
    assert main(["local", "pull", str(root), work.id]) == 0
    assert capsys.readouterr().out.startswith("ok    v001 is now here.")
    assert main(["local", "verify", str(root)]) == 0
    assert "intact" in capsys.readouterr().out
    assert main(["local", "clean", str(root)]) == 0
    out = capsys.readouterr().out
    assert "remove" in out and "--apply" in out
    # The artist's Cache limit is what clean keeps to; --limit-gb wins over it.
    UserSettings.load().set("local_cache", "cache_limit_gb", 5)
    assert main(["local", "clean", str(root), "--json"]) == 0
    assert {i["action"] for i in json.loads(capsys.readouterr().out)} == {"keep"}
    assert main(["local", "clean", str(root), "--limit-gb", "0", "--json"]) == 0
    assert {i["action"] for i in json.loads(capsys.readouterr().out)} == {"remove"}
    UserSettings.load().set("local_cache", "cache_limit_gb", 0)
    assert main(["local", "clean", str(root), "--apply", "--json"]) == 0
    (removed,) = json.loads(capsys.readouterr().out)
    assert removed["record_id"] == studio.id
    assert main(["local", "relink", str(root)]) == 0
    assert "Found 0" in capsys.readouterr().out
    assert main(["local", "report", str(root)]) == 0
    assert "Nothing is waiting" in capsys.readouterr().out
    assert main(["local", "lost", str(root)]) != 0
    capsys.readouterr()
    assert main(["local", "lost", str(root), "--host", "NOPE"]) == 0
    assert "Marked 0" in capsys.readouterr().out
    assert main(["local", "sync", str(root)]) == 0
    assert "Nothing to send." in capsys.readouterr().out


def test_queue_run_and_jobs(root, capsys, monkeypatch, tmp_path):
    """The transfer queue from the command line (TM5-137)."""
    from tests.engine.conftest import FakeSceneHandler

    monkeypatch.setenv("TIK_LOCAL_FILES", str(tmp_path / "local-files"))
    engine = Engine.open(root, ARDA, studio=None)
    engine.set_setting("localization", "policy", "required")
    engine.local.forget_settings()
    (work,) = engine.index.records("work")
    engine.new_work_version(work.id, FakeSceneHandler(content="v1"))
    newest = engine.new_work_version(work.id, FakeSceneHandler(content="v2"))
    assert main(["local", "queue", str(root)]) != 0
    capsys.readouterr()
    assert main(["local", "queue", str(root), "--unsent", "--latest", "--json"]) == 0
    (job,) = json.loads(capsys.readouterr().out)
    assert job["record_id"] == newest.id and job["state"] == "queued"
    assert main(["local", "jobs", str(root)]) == 0
    assert f"queued    send {newest.id}" in capsys.readouterr().out
    assert main(["local", "run", str(root)]) == 0
    assert "Sent v002 to the studio." in capsys.readouterr().out
    assert (root / newest.body["scene_path"]).read_text() == "v2"
    assert main(["local", "run", str(root)]) == 0
    assert capsys.readouterr().out.strip() == "Nothing is due."
    assert main(["local", "jobs", str(root), "--cancel", str(job["id"])]) == 0
    assert "done" in capsys.readouterr().out


def test_metadata_root_and_short_host_name(tmp_path, capsys, monkeypatch):
    """``--metadata-root`` is the folder read, and versions saved here under the host name
    without its domain (``identity.host_name``) count as this machine's."""
    import socket

    from tests.engine.conftest import FakeSceneHandler

    monkeypatch.setenv("TIK_USER", "arda")
    monkeypatch.setenv("TIK_LOCAL_FILES", str(tmp_path / "local-files"))
    monkeypatch.setattr(socket, "gethostname", lambda: "ws01.studio.local")
    root, meta = tmp_path / "show", tmp_path / "meta"
    root.mkdir()
    engine = Engine.open(root, ARDA, studio=None, metadata_root=meta, host="ws01")
    project = engine.create_project("Show")
    engine.set_setting("localization", "policy", "required")
    task = engine.create_task(project.id, "hero", ["Model"])
    (category,) = engine.children(task.id, "category")
    work = engine.create_work(category.id, "main", "maya")
    engine.local.forget_settings()
    version = engine.new_work_version(work.id, FakeSceneHandler(content="v1"))
    assert version.host == "ws01"
    args = [str(root), "--metadata-root", str(meta), "--json"]
    assert main(["local", "report", *args]) == 0
    (group,) = json.loads(capsys.readouterr().out)
    assert group["host"] == "ws01"
    assert main(["local", "status", *args]) == 0
    assert json.loads(capsys.readouterr().out)["unsent_here"] == 1


def test_acts_as_the_studio_person(tmp_path, capsys, monkeypatch):
    """In a studio project, ``tik local`` acts as the person this login is, as ``tik init``
    and the DCCs do, so ``send --all`` finds that person's versions (decision 0013)."""
    import argparse

    from tests.engine.conftest import FakeSceneHandler
    from tik_manager5.commands import _common, local
    from tik_manager5.engine import identity as identity_module
    from tik_manager5.engine.settings import UserSettings

    monkeypatch.delenv("TIK_USER", raising=False)
    monkeypatch.setenv("TIK_LOCAL_FILES", str(tmp_path / "local-files"))
    monkeypatch.setattr(identity_module, "os_login", lambda: "arda")
    studio = tmp_path / "x_common"
    studio.mkdir()
    assert main(["studio", "init", str(studio), "--name", "Studio X"]) == 0
    UserSettings.load().set("general", "studio_folder", str(studio))
    root = tmp_path / "show"
    assert main(["init", str(root), "--name", "Show"]) == 0
    assert main(["create", "task", str(root), "hero", "--categories", "Model"]) == 0
    engine = _common.open_engine(root)
    assert engine.principal.id != "arda"  # the studio person id
    engine.set_setting("localization", "policy", "required")
    engine.local.forget_settings()
    (category,) = engine.index.records("category")
    work = engine.create_work(category.id, "main", "maya")
    engine.new_work_version(work.id, FakeSceneHandler(content="v1"))
    args = argparse.Namespace(project_root=str(root), metadata_root=None, user=None)
    assert local.open_engine(args).principal.id == engine.principal.id
    capsys.readouterr()
    assert main(["local", "send", str(root), "--all"]) == 0
    assert capsys.readouterr().out.strip() == "ok    Sent v001 to the studio."


def test_an_unknown_id_is_an_error_not_a_traceback(root, capsys):
    unknown = "01a16b4a-0000-7000-8000-000000000000"
    assert main(["local", "lost", str(root), unknown]) == 1
    assert capsys.readouterr().err.startswith("tik: error:")


def test_a_mac_host_name_is_one_machine_for_the_engine_and_the_command_line(
    root, capsys, monkeypatch, tmp_path
):
    """macOS names itself ``ws01.local``: a version an engine saved there (a DCC) is still
    "saved on this machine" for ``tik local send --all``, which strips the domain."""
    import socket

    from tests.engine.conftest import FakeSceneHandler
    from tik_manager5.core.machine import same_host

    monkeypatch.setenv("TIK_LOCAL_FILES", str(tmp_path / "local-files"))
    monkeypatch.setattr(socket, "gethostname", lambda: "ws01.local")
    engine = Engine.open(root, ARDA, studio=None)  # no host given: the machine's name
    engine.set_setting("localization", "policy", "required")
    engine.local.forget_settings()
    (work,) = engine.index.records("work")
    version = engine.new_work_version(work.id, FakeSceneHandler(content="v1"))
    assert version.host == "ws01" and engine.ctx.host == "ws01"
    assert main(["local", "send", str(root), "--all"]) == 0
    assert capsys.readouterr().out.strip() == "ok    Sent v001 to the studio."
    # Records written before every writer stripped the domain still match.
    assert same_host("ws01.local", "ws01") and same_host("WS01", "ws01.studio.lan")
    assert not same_host("ws01", "ws02")
