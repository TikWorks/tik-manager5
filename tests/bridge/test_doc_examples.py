"""The developer guide's worked examples are real (TM5-163): every plugin in
docs/examples/plugins loads through the plugin loader and runs, through ``tik plugins test``
as the guide tells a TD, in a publish, and in the hub's Tools menu; the example workflow
passes ``tik workflow check`` and drives a publish."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tik_bridge import extensions
from tik_bridge.session import Session
from tik_manager5.cli import main
from tik_manager5.plugins import KINDS, PluginRegistry
from tik_manager5.plugins.folders import load_plugin_folders, plugin_folders

EXAMPLES = Path(__file__).resolve().parents[2] / "docs" / "examples"
PLUGINS = EXAMPLES / "plugins"


@pytest.fixture
def examples(monkeypatch):
    """The examples as a plugin folder, the way a TD tries their own (TIK_PLUGIN_PATH)."""
    monkeypatch.setenv("TIK_PLUGIN_PATH", str(PLUGINS))
    return PLUGINS


def _session(project, handler):
    return Session(
        project["engine"], handler, launcher=lambda args, env: None, hub_finder=lambda: None
    )


def test_one_example_of_every_kind_loads_without_errors():
    registry = PluginRegistry()
    load_plugin_folders(registry, plugin_folders(extra=[PLUGINS]), "maya")
    assert not registry.errors
    kinds = {info.kind: info.name for info in registry.plugins()}
    assert kinds == {
        "validator": "no_todo",
        "extractor": "notes_txt",
        "ingestor": "notes_in",
        "hook": "delivery_freeze",
        "extension": "scene_report",
    }
    assert set(kinds) == set(KINDS)
    assert all(info.scope == "user" and info.dcc == "*" for info in registry.plugins())


def test_tik_plugins_test_runs_each_example(examples, tmp_path, capsys):
    scene = tmp_path / "SQ010" / "shot.txt"
    scene.parent.mkdir()
    scene.write_text("a\nTODO fix the rig\nNOTE: hero walks in\n")

    assert main(["plugins", "test", "no_todo", str(scene), "--fix", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["state"] == "failed" and result["items"] == ["TODO fix the rig"]
    assert result["fixed"] == {"state": "ok", "message": "No TODO in the scene."}
    assert "DONE fix the rig" in scene.read_text()

    out = tmp_path / "out"
    assert main(["plugins", "test", "notes_txt", str(scene), "--output", str(out)]) == 0
    capsys.readouterr()
    notes = out / "shot_v001_notes.txt"
    assert notes.read_text() == "NOTE: hero walks in\n"

    assert main(["plugins", "test", "notes_in", str(notes), "--json"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["stamp"]["number"] == 1
    assert "Brought in 1 notes from shot_v001_notes.txt" in captured.err

    assert main(["plugins", "test", "delivery_freeze", str(scene)]) == 0
    capsys.readouterr()
    (tmp_path / "DELIVERY_FREEZE").write_text("client review")
    assert main(["plugins", "test", "delivery_freeze", str(scene)]) == 1
    assert "stopped the publish: deliveries are frozen (client review)" in capsys.readouterr().out


def test_the_examples_run_in_a_publish(examples, project, handler):
    handler.content = "NOTE: hero walks in\nTODO fix the rig\n"
    session = _session(project, handler)
    assert session.new_work(project["category"].id, "main", "first").ok
    refused = session.publish()
    assert not refused.ok and "no_todo: TODO is still in the scene." in refused.details

    handler.content = "NOTE: hero walks in\n"
    assert session.increment_version("clean").ok
    (project["root"] / "DELIVERY_FREEZE").write_text("client review")
    frozen = session.publish()
    assert not frozen.ok and "deliveries are frozen (client review)" in frozen.message

    (project["root"] / "DELIVERY_FREEZE").unlink()
    result = session.publish("first publish")
    assert result.ok, (result.message, result.details)
    body = result.publish_version.body
    steps = [(s["kind"], s["plugin"]) for s in body["workflow"]["steps"]]
    assert ("validator", "no_todo") in steps and ("extractor", "notes_txt") in steps
    assert ("action", "delivery_freeze") in steps
    (notes,) = [e for e in body["elements"] if e["role"] == "notes"]
    assert notes["path"].endswith("_v001_notes.txt")
    assert any("is free to deliver" in line for line in result.details), result.details


def test_the_example_workflow_checks_and_drives_a_publish(examples, project, handler, capsys):
    workflows = project["root"] / ".tik" / "workflows"
    workflows.mkdir(parents=True, exist_ok=True)
    shutil.copy(EXAMPLES / "workflows" / "review.json", workflows / "review.json")
    root = str(project["root"])
    check = ["workflow", "check", root, "review", "--plugins", str(PLUGINS), "--no-entry-points"]
    assert main(check) == 0
    assert "review: ok" in capsys.readouterr().out
    assert main(["workflow", "format", root]) == 0
    assert "already canonical" in capsys.readouterr().out

    project["engine"].set_metadata(project["shot"].id, "stage", "blocking")
    handler.content = "NOTE: hero walks in\nTODO polish\n"
    session = _session(project, handler)
    assert session.new_work(project["category"].id, "main", "first").ok
    result = session.publish(workflow="review")
    assert result.ok, (result.message, result.details)
    workflow = result.publish_version.body["workflow"]
    assert workflow["name"] == "review"
    states = {s["plugin"]: s["state"] for s in workflow["steps"]}
    assert states == {"no_todo": "skipped", "delivery_freeze": "ok", "notes_txt": "ok"}
    roles = [e["role"] for e in result.publish_version.body["elements"]]
    assert "notes" in roles


def test_the_example_extension_is_in_the_tools_menu_and_runs(examples, project, handler):
    session = _session(project, handler)
    rows = {e["name"]: e for e in extensions.list_extensions(session)["extensions"]}
    tool = rows["scene_report"]
    assert (tool["label"], tool["menu"], tool["scope"]) == ("Scene Report", "Studio", "user")
    assert not tool["enabled"] and tool["reason"] == "Open or save a work version first."
    assert tool["previews"] and tool["description"].startswith("Count the open scene's")

    handler.content = "line one\nTODO two\n"
    assert session.new_work(project["category"].id, "main", "first").ok
    preview = extensions.run_extension(session, "scene_report", dry_run=True)
    assert preview.ok and preview.details[0].endswith("changes nothing.")
    done = extensions.run_extension(session, "scene_report")
    assert done.ok and done.message == "anim_Animation_main v001: 2 lines, 1 TODO."
