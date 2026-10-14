"""The publish window's checks: validate without publishing, Fix and Select, for TM5
validators and TM4 commons validators alike (TM5-104)."""

from __future__ import annotations

import textwrap

import pytest

from tik_bridge.session import Session

NO_TODO = """
from tik_manager5.plugins import Validator, ValidationResult

class NoTodo(Validator):
    name = "no_todo"
    label = "No TODO left"
    dcc = "maya"
    version = "2"

    def check(self, context):
        if "TODO" in context.dcc.content:
            return ValidationResult.failed("The scene still says TODO.", items=["note1"])
        return ValidationResult.ok("No TODO in the scene.")

    def fix(self, context, result):
        context.dcc.content = context.dcc.content.replace("TODO", "DONE")
        return self.check(context)

    def select(self, context, result):
        context.dcc.selected = list(result.items)
"""

COMMONS_CHECK = """
from tik_manager4.dcc.validate_core import ValidateCore

class Frozen(ValidateCore):
    nice_name = "Freeze Transforms"

    def __init__(self):
        super().__init__()
        self.autofixable = True
        self.selectable = False
        self.fixed = False

    def validate(self):
        if Frozen.done:
            self.passed()
        else:
            self.failed(msg="pCube1 is not frozen.")

    def fix(self):
        Frozen.done = True

Frozen.done = False
"""


def _write(path, source):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(source), encoding="utf-8")


@pytest.fixture
def session(project, handler, tmp_path, monkeypatch):
    commons = tmp_path / "commons"
    monkeypatch.setenv("TIK_STUDIO", str(commons))
    _write(commons / "plugins" / "maya" / "validation" / "frozen.py", COMMONS_CHECK)
    _write(project["root"] / ".tik" / "plugins" / "maya" / "no_todo.py", NO_TODO)
    project["engine"].set_setting("categories", "Animation", {"type": "shot"})
    made = Session(
        project["engine"], handler, launcher=lambda args, env: None, hub_finder=lambda: None
    )
    assert made.new_work(project["category"].id, "main", "first").ok
    return made


def test_validate_runs_every_check_without_publishing(session, project, handler):
    handler.content = "TODO: rig"
    result = session.validate()
    assert not result.ok
    assert result.message == "2 of 2 checks failed: Freeze Transforms, No TODO left."
    checks = {c["plugin"]: c for c in result.checks}
    assert checks["no_todo"] == {
        "plugin": "no_todo",
        "label": "No TODO left",
        "version": "2",
        "state": "failed",
        "message": "The scene still says TODO.",
        "items": ["note1"],
        "ignorable": True,
        "fixable": True,
        "selectable": True,
    }
    assert checks["frozen"]["fixable"] and not checks["frozen"]["selectable"]
    assert not project["engine"].index.records("publish")


def test_fix_and_select(session, handler):
    handler.content = "TODO: rig"
    session.validate()
    selected = session.select("no_todo")
    assert selected.ok and handler.selected == ["note1"]
    fixed = session.fix("no_todo")
    assert fixed.ok, fixed.message
    assert fixed.message == "No TODO left fixed: No TODO in the scene."
    assert fixed.checks[0]["state"] == "ok" and handler.content == "DONE: rig"

    tm4 = session.fix("frozen")
    assert tm4.ok and tm4.checks[0]["state"] == "ok"
    cannot = session.select("frozen")
    assert not cannot.ok and cannot.message == "Freeze Transforms cannot select what it found."
    assert session.validate().ok


def test_the_category_decides_which_checks_run(session, project):
    project["engine"].set_setting(
        "categories", "Animation", {"type": "shot", "validations": ["no_todo", "turtle"]}
    )
    result = session.validate()
    assert [c["plugin"] for c in result.checks] == ["no_todo", "turtle"]
    turtle = result.checks[1]
    assert (turtle["state"], turtle["message"]) == ("unavailable", "Not available in maya.")
    assert result.ok  # unavailable never blocks (TM4 parity)
    one = session.validate("no_todo")
    assert [c["plugin"] for c in one.checks] == ["no_todo"]


def test_a_check_that_crashes_reads_as_failed(session, project):
    _write(
        project["root"] / ".tik" / "plugins" / "maya" / "boom.py",
        NO_TODO.replace("NoTodo", "Boom")
        .replace('"no_todo"', '"boom"')
        .replace('if "TODO" in context.dcc.content:', "if 1 / 0:"),
    )
    session._runner_checked = False  # reload the project's plugins
    result = session.validate("boom")
    assert result.checks[0]["state"] == "failed"
    assert "division by zero" in result.checks[0]["message"]
