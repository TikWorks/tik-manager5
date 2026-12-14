"""A publish runs the studio's TM4 commons validators and the project's TM5 validators
(TM5-101), and says which plugins did not load."""

from __future__ import annotations

import textwrap

import pytest

from tik_bridge.session import Session

PROJECT_CHECK = """
from tik_manager5.plugins import Validator, ValidationResult

class NoTodo(Validator):
    name = "no_todo"
    label = "No TODO left"
    dcc = "maya"
    ignorable = False

    def check(self, context):
        with open(context.dcc.get_scene_file()) as handle:
            text = handle.read()
        if "TODO" in text:
            return ValidationResult.failed("The scene still says TODO.")
        return ValidationResult.ok("No TODO in the scene.")
"""

COMMONS_CHECK = """
from tik_manager4.dcc.validate_core import ValidateCore

class SceneSaved(ValidateCore):
    nice_name = "Scene Saved"

    def __init__(self):
        super().__init__()
        self.ignorable = False

    def validate(self):
        self.passed()
"""


def _write(path, source):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(source), encoding="utf-8")


@pytest.fixture
def plugins(project, tmp_path, monkeypatch):
    commons = tmp_path / "commons"
    monkeypatch.setenv("TIK_STUDIO", str(commons))
    _write(commons / "plugins" / "maya" / "validation" / "scene_saved.py", COMMONS_CHECK)
    _write(project["root"] / ".tik" / "plugins" / "maya" / "no_todo.py", PROJECT_CHECK)
    # A category that lists no validations or extracts runs every plugin loaded here.
    project["engine"].set_setting("categories", "Animation", {"type": "shot"})
    return commons


def _session(project, handler):
    return Session(
        project["engine"], handler, launcher=lambda args, env: None, hub_finder=lambda: None
    )


def _start(session, project):
    result = session.new_work(project["category"].id, "main", "first")
    assert result.ok, result.message


def test_publish_runs_commons_and_project_validators(plugins, project, handler):
    session = _session(project, handler)
    _start(session, project)
    result = session.publish("checked")
    assert result.ok, (result.message, result.details)
    assert "scene_saved: " in "\n".join(result.details)
    assert "no_todo: No TODO in the scene." in result.details
    body = result.publish_version.body
    assert body["entry"] == "scene"
    assert body["elements"][0]["path"].endswith(".ma")
    steps = {s["plugin"]: s for s in body["workflow"]["steps"]}
    assert {"scene_saved", "no_todo", "scene"} <= set(steps)


def test_a_failed_project_validator_stops_the_publish(plugins, project, handler):
    handler.content = "TODO: fix the rig"
    session = _session(project, handler)
    _start(session, project)
    result = session.publish()
    assert not result.ok
    assert "Validation failed" in result.message
    assert "no_todo: The scene still says TODO." in result.details
    assert not project["engine"].index.records("publish")


def test_a_plugin_that_does_not_load_is_said(plugins, project, handler):
    _write(project["root"] / ".tik" / "plugins" / "broken.py", "import does_not_exist\n")
    session = _session(project, handler)
    _start(session, project)
    result = session.publish()
    assert result.ok, result.message
    (line,) = [d for d in result.details if "did not load" in d]
    assert "broken.py" in line and "does_not_exist" in line


IGNORABLE_CHECK = """
from tik_manager5.plugins import Validator, ValidationResult

class Ngons(Validator):
    name = "ngons"
    label = "N-gons"
    dcc = "maya"
    version = "3"

    def check(self, context):
        return ValidationResult.failed("2 meshes have n-gons.", items=["a", "b"])
"""


def test_ignoring_needs_a_reason_and_is_recorded(plugins, project, handler):
    _write(project["root"] / ".tik" / "plugins" / "maya" / "ngons.py", IGNORABLE_CHECK)
    session = _session(project, handler)
    _start(session, project)
    assert "Validation failed" in session.publish().message
    refused = session.publish(ignore=["ngons"])
    assert not refused.ok and "Say why ngons may be ignored" in refused.message
    result = session.publish(ignore={"ngons": "blocking pass, fixed in the rig"})
    assert result.ok, (result.message, result.details)
    recorded = {v["plugin"]: v for v in result.publish_version.body["validations"]}
    assert recorded["ngons"] == {
        "plugin": "ngons",
        "label": "N-gons",
        "version": "3",
        "target": "scene",
        "state": "failed",
        "message": "2 meshes have n-gons.",
        "ignorable": True,
        "ignored": True,
        "reason": "blocking pass, fixed in the rig",
    }
    assert recorded["no_todo"]["state"] == "ok" and not recorded["no_todo"]["ignored"]
    assert recorded["scene_saved"]["label"] == "Scene Saved"


def test_the_categorys_required_validators(plugins, project, handler):
    engine = project["engine"]
    engine.set_setting(
        "categories", "Animation", {"type": "shot", "validations": ["no_todo", "turtle"]}
    )
    session = _session(project, handler)
    _start(session, project)
    result = session.publish()
    assert result.ok, result.message
    recorded = {v["plugin"]: v for v in result.publish_version.body["validations"]}
    assert recorded["turtle"]["state"] == "unavailable"
    assert recorded["no_todo"]["state"] == "ok"


OFF_BY_DEFAULT = """
from tik_manager5.plugins import Validator, ValidationResult

class Turtle(Validator):
    name = "turtle"
    dcc = "maya"
    enabled_by_default = False

    def check(self, context):
        return ValidationResult.ok()
"""


def test_another_dcc_s_extractor_is_not_called_missing(plugins, project, handler):
    """TM5's default Rig lists Trigger's rig and rig_extras: a Maya publish of it says
    nothing of them, but still names an extractor Maya ships and lacks here, or one
    nobody ships (Arda, 13 Dec 2026)."""
    from tik_bridge.plugins import shipped_for

    assert shipped_for("extract", "rig_extras") == ["trigger3"]
    engine = project["engine"]
    engine.set_setting(
        "categories",
        "Animation",
        {
            "type": "shot",
            "validations": [],
            "extracts": ["alembic", "rig", "rig_extras", "nobody_ships"],
        },
    )
    session = _session(project, handler)
    _start(session, project)
    result = session.publish()
    assert result.ok, (result.message, result.details)
    assert "alembic is not available in maya." in result.details
    assert "nobody_ships is not available in maya." in result.details
    assert "rig is not available" not in result.details
    assert "rig_extras is not available" not in result.details


def test_the_category_runs_what_it_lists(plugins, project, handler):
    """A category's validations run even when off by default, in its order, and only
    the extracts it lists run (TM4's category definitions)."""
    _write(project["root"] / ".tik" / "plugins" / "maya" / "turtle.py", OFF_BY_DEFAULT)
    engine = project["engine"]
    engine.set_setting(
        "categories",
        "Animation",
        {"type": "shot", "validations": ["turtle", "no_todo"], "extracts": ["alembic"]},
    )
    session = _session(project, handler)
    _start(session, project)
    result = session.publish()
    assert result.ok, (result.message, result.details)
    assert "alembic is not available in maya." in result.details
    body = result.publish_version.body
    assert [s["plugin"] for s in body["workflow"]["steps"]] == ["turtle", "no_todo", "scene"]
    assert [v["plugin"] for v in body["validations"]] == ["turtle", "no_todo"]


def test_no_plugins_keeps_the_scene_copy(project, handler):
    session = _session(project, handler)
    _start(session, project)
    result = session.publish()
    assert result.ok
    assert "workflow" not in result.publish_version.body
