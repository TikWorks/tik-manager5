"""``tik local ...`` (decision 0014)."""

from __future__ import annotations

import json

import pytest

from tik_manager5.cli import main
from tik_manager5.engine import Engine, Principal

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
