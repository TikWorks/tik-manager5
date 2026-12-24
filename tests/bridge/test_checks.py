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
        "step": "no_todo",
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


def test_a_category_with_no_validations_runs_no_checks(session, project):
    # TM4's Temp: no validations, only the scene. An empty list is not "everything".
    project["engine"].set_setting(
        "categories", "Animation", {"type": "shot", "validations": [], "extracts": ["source"]}
    )
    assert session.validator_names() == []
    result = session.validate()
    assert result.ok and result.checks == []
    assert session.publish_plan()["validations"] == []


def test_a_category_with_only_extracts_runs_no_checks(session, project):
    project["engine"].set_setting(
        "categories", "Animation", {"type": "shot", "extracts": ["source"]}
    )
    assert session.validator_names() == []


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


OPTIONAL_EXTRACT = """
from pathlib import Path
from tik_manager5.plugins import Extractor, Setting

class Notes(Extractor):
    name = "notes"
    label = "Notes File"
    dcc = "maya"
    optional = True
    extensions = (".txt",)
    settings = {"suffix": Setting("", type="str", label="Suffix")}

    def extract(self, output_dir, context):
        path = Path(output_dir) / (context.name + context.settings["suffix"] + ".txt")
        path.write_text("notes")
        return [self.element(path)]
"""


def test_the_publish_plan_lists_checks_and_extracts(session, project, handler):
    _write(project["root"] / ".tik" / "plugins" / "maya" / "notes.py", OPTIONAL_EXTRACT)
    session._runner_checked = False
    plan = session.publish_plan()
    assert plan["ok"] and plan["expected_number"] == 1
    assert plan["work_name"] == "anim_Animation_main" and plan["category"] == "Animation"
    assert {c["plugin"]: c["state"] for c in plan["validations"]} == {
        "frozen": "idle",
        "no_todo": "idle",
    }
    (notes,) = plan["extracts"]
    assert notes["optional"] and notes["outputs"] == ["anim_Animation_main.txt"]
    assert notes["values"] == {"suffix": ""} and notes["settings"]["suffix"]["label"] == "Suffix"
    assert not project["engine"].index.records("publish")


def test_publish_with_choices_and_progress(session, project, handler):
    _write(project["root"] / ".tik" / "plugins" / "maya" / "notes.py", OPTIONAL_EXTRACT)
    session._runner_checked = False
    session.fix("frozen")
    result = session.publish("with a suffix", settings={"notes": {"suffix": "_v"}})
    assert result.ok, (result.message, result.details)
    paths = [e["path"] for e in result.publish_version.body["elements"]]
    assert paths[0].endswith("anim_Animation_main_v.txt")
    states = [(e["plugin"], e["state"]) for e in session.progress]
    assert ("notes", "running") in states and ("notes", "ok") in states
    assert states.index(("no_todo", "ok")) < states.index(("notes", "running"))

    # Switching the only extract off publishes nothing, and says why.
    assert session.publish_plan()["expected_number"] == 2
    skipped = session.publish("no notes", skip=["notes"])
    assert not skipped.ok
    assert skipped.message == "Every extract is switched off; switch one on to publish."


def test_validate_says_which_scene_it_checked(session):
    assert session.validate().scene_hash.startswith("sha256:")


SUFFIX_CHECK = """
from tik_manager5.plugins import Setting, Validator, ValidationResult

class Suffix(Validator):
    name = "suffix"
    dcc = "maya"
    fast = True
    settings = {"ending": Setting("_geo", type="str")}

    def check(self, context):
        return ValidationResult.ok("Looked for " + context.settings["ending"])
"""


@pytest.fixture
def workflow_session(session, project):
    """The category lists ``no_todo`` and its own ending; the workflow file it publishes
    with runs ``suffix`` with another."""
    from tik_manager5.workflows import Step, Workflow, library_for

    engine = project["engine"]
    _write(project["root"] / ".tik" / "plugins" / "maya" / "suffix.py", SUFFIX_CHECK)
    session._runner_checked = False
    engine.set_setting(
        "categories",
        "Animation",
        {
            "type": "shot",
            "validations": ["no_todo", "suffix"],
            "extracts": ["source"],
            "settings": {"suffix": {"ending": "_category"}},
        },
    )
    library_for(engine).write(
        Workflow(
            name="anim",
            steps=(
                Step("suffix", "suffix", settings={"ending": "_file"}),
                Step("source", "source", kind="extractor"),
            ),
        )
    )
    engine.set_metadata(project["shot"].id, "publish_workflow", "anim")
    return session


def test_validate_runs_the_workflow_files_checks_with_their_step_settings(
    workflow_session, project
):
    checks = workflow_session.validate().checks
    assert [(c["plugin"], c["message"]) for c in checks] == [("suffix", "Looked for _file")]
    (one,) = workflow_session.validate("suffix").checks
    assert one["message"] == "Looked for _file"

    project["engine"].set_metadata(project["shot"].id, "publish_workflow", "default")
    checks = workflow_session.validate().checks
    assert [c["plugin"] for c in checks] == ["no_todo", "suffix"]
    assert checks[1]["message"] == "Looked for _category"


@pytest.fixture
def two_step_session(workflow_session, project):
    """The workflow file runs ``suffix`` twice, with another ending each time."""
    from tik_manager5.workflows import Step, Workflow, library_for

    library_for(project["engine"]).write(
        Workflow(
            name="anim",
            steps=(
                Step("suffix", "suffix", kind="validator", settings={"ending": "_file"}),
                Step("suffix-2", "suffix", kind="validator", settings={"ending": "_second"}),
                Step("source", "source", kind="extractor"),
            ),
        ),
        overwrite=True,
    )
    return workflow_session


def test_validate_runs_every_step_of_a_plugin_with_its_own_settings(two_step_session, handler):
    def seen(checks):
        return [(c["step"], c["plugin"], c["message"]) for c in checks]

    first = ("suffix", "suffix", "Looked for _file")
    second = ("suffix-2", "suffix", "Looked for _second")
    assert seen(two_step_session.validate().checks) == [first, second]
    assert seen(two_step_session.validate("suffix-2").checks) == [second]
    assert seen(two_step_session.validate("suffix").checks) == [first]
    handler.modified = True
    assert seen(two_step_session.save().checks) == [first, second]


def test_fix_acts_on_the_step_it_names(two_step_session):
    asked = two_step_session.fix("suffix-2")
    assert not asked.ok and asked.message.endswith("cannot fix.")
    assert [c["step"] for c in asked.checks] == ["suffix-2"]


FIXABLE = """
from tik_manager5.plugins import Validator, ValidationResult

class Fixable(Validator):
    name = "fixable"
    label = "Fixable"
    dcc = "maya"
    settings = {"ending": ""}
    fixable = True
    selectable = True

    def check(self, context):
        return ValidationResult.failed("Wrong " + context.settings["ending"])

    def fix(self, context, result):
        return ValidationResult.ok("Fixed " + context.settings["ending"])

    def select(self, context, result):
        context.dcc.selected = [context.settings["ending"]]
"""


@pytest.fixture
def fixable_session(two_step_session, project):
    """The workflow file runs a validator that can be fixed twice, as two steps."""
    from tik_manager5.workflows import Step, Workflow, library_for

    _write(project["engine"].project_root / ".tik" / "plugins" / "fixable.py", FIXABLE)
    library_for(project["engine"]).write(
        Workflow(
            name="anim",
            steps=(
                Step("fixable", "fixable", kind="validator", settings={"ending": "one"}),
                Step("fixable-2", "fixable", kind="validator", settings={"ending": "two"}),
                Step("source", "source", kind="extractor"),
            ),
        ),
        overwrite=True,
    )
    return two_step_session


def test_fix_and_select_on_a_step_never_act_on_another_step_of_its_plugin(fixable_session, handler):
    second = fixable_session.fix("fixable-2")  # nothing was checked before
    first = fixable_session.fix("fixable")
    assert [c["message"] for c in second.checks + first.checks] == ["Fixed two", "Fixed one"]
    assert [c["step"] for c in second.checks + first.checks] == ["fixable-2", "fixable"]
    fixable_session._checked.clear()
    fixable_session.select("fixable-2")
    assert handler.selected == ["two"]
    fixable_session.select("fixable")
    assert handler.selected == ["one"]


def test_validate_tells_two_failed_steps_of_one_plugin_apart(fixable_session):
    result = fixable_session.validate()
    assert result.message == "2 of 2 checks failed: Fixable (fixable), Fixable (fixable-2)."


def test_the_checks_after_a_save_use_the_workflow_files_settings(workflow_session, handler):
    handler.modified = True
    saved = workflow_session.save()
    assert saved.ok, saved.message
    assert [(c["plugin"], c["message"]) for c in saved.checks] == [("suffix", "Looked for _file")]


def test_validate_with_a_missing_workflow_file_says_so(workflow_session, project):
    project["engine"].set_metadata(project["shot"].id, "publish_workflow", "nope")
    result = workflow_session.validate()
    assert not result.ok and "'nope' is selected" in result.message
