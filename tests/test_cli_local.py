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
