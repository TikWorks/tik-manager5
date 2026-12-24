"""WorkflowRunner: binding, the default's parity with PublishRunner, gating, resume."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from tik_manager5.plugins import (
    Extractor,
    Hook,
    PluginFailure,
    PluginRegistry,
    PluginSkipped,
    PublishRunner,
    ValidationResult,
    Validator,
)
from tik_manager5.workflows import (
    Condition,
    RunDir,
    Step,
    StepResult,
    Workflow,
    WorkflowError,
    WorkflowRunner,
    bind_workflow,
    check_workflow,
    default_workflow,
    with_hooks,
    with_scene_fallback,
)

CALLS: list[str] = []
STATE: dict[str, object] = {}


@pytest.fixture(autouse=True)
def _reset():
    CALLS.clear()
    STATE.clear()
    yield
    CALLS.clear()
    STATE.clear()


class Ngons(Validator):
    dcc = "maya"

    def check(self, context):
        CALLS.append("ngons")
        if STATE.get("ngons_fail"):
            return ValidationResult.failed("Two meshes have ngons.", items=["a", "b"])
        return ValidationResult.ok()

    def select(self, context, result):
        CALLS.append("select")


class Strict(Validator):
    ignorable = False

    def check(self, context):
        CALLS.append("strict")
        if STATE.get("strict_fail"):
            return ValidationResult.failed("Strict says no.")
        return ValidationResult.warning("Scene units are cm.")


class Disabled(Validator):
    enabled_by_default = False

    def check(self, context):
        CALLS.append("disabled")
        return ValidationResult.ok()


class Source(Extractor):
    role = "source"
    uses_publish_version = False

    def extract(self, output_dir, context):
        CALLS.append("source")
        path = Path(output_dir) / f"{context.name or 'scene'}.ma"
        path.write_text("scene " + str(context.settings.get("tag", "")))
        return [self.element(path)]

    settings = {"tag": "x"}


class Alembic(Extractor):
    role = "alembic"

    def extract(self, output_dir, context):
        CALLS.append("alembic")
        if STATE.get("alembic_fail"):
            raise PluginFailure("Alembic export failed.", "trace")
        if STATE.get("alembic_skip"):
            raise PluginSkipped("No AbcExport here.")
        path = Path(output_dir) / f"cache_v{context.publish_version or 0:03d}.abc"
        path.write_text("abc")
        return [self.element(path)]


class AbcCheck(Validator):
    target = "package"
    requires = ("alembic",)

    def check(self, context):
        CALLS.append("abc_check:" + ",".join(sorted(e.role for e in context.elements)))
        return ValidationResult.ok()


class PackageCount(Validator):
    target = "package"

    def check(self, context):
        CALLS.append(f"count:{len(context.elements)}")
        if STATE.get("package_fail"):
            return ValidationResult.failed("Package is wrong.")
        return ValidationResult.ok()


class NeedsSource(Extractor):
    role = "usd"
    requires = ("source",)

    def extract(self, output_dir, context):
        CALLS.append("usd:" + ",".join(e.role for e in context.elements))
        path = Path(output_dir) / "scene.usd"
        path.write_text("usd")
        return [self.element(path)]


def registry(*plugins):
    reg = PluginRegistry()
    for plugin in plugins or (Ngons, Strict, Disabled, Source, Alembic, PackageCount):
        reg.register(plugin)
    return reg


def workflow(*steps, **kwargs):
    return Workflow(name=kwargs.pop("name", "test"), steps=tuple(steps), **kwargs)


# Binding ----------------------------------------------------------------------------


def test_default_workflow_is_todays_order():
    reg = registry(PackageCount, Source, Ngons, Disabled, Alembic, Strict)
    default = default_workflow(reg, "maya")
    assert default.builtin and default.name == "default"
    assert [(s.id, s.kind) for s in default.steps] == [
        ("ngons", "validator"),
        ("strict", "validator"),
        ("source", "extractor"),
        ("alembic", "extractor"),
        ("packagecount", "validator"),
    ]
    # Houdini sees no Ngons (maya only).
    assert "ngons" not in [s.id for s in default_workflow(reg, "houdini").steps]


def test_unknown_ambiguous_and_wrong_dcc_plugins():
    class Alembic2(Validator):
        name = "alembic"

        def check(self, context):
            return ValidationResult.ok()

    reg = registry(Ngons, Alembic, Alembic2)
    wf = workflow(Step("a", "alembic"), Step("b", "nope"), Step("c", "ngons"))
    problems = check_workflow(wf, reg, "houdini")
    assert [(p.code, p.step, p.severity) for p in problems[:3]] == [
        ("ambiguous_plugin", "a", "error"),
        ("unknown_plugin", "b", "warning"),
        ("unknown_plugin", "c", "warning"),
    ]
    assert "for houdini" in problems[2].message
    with pytest.raises(WorkflowError, match="both a validator and an extractor"):
        bind_workflow(wf, reg, "maya")
    wrong = workflow(Step("c", "ngons"), dcc="houdini")
    assert [p.code for p in check_workflow(wrong, reg, "maya")] == ["wrong_dcc", "no_extractor"]


def test_wiring_uses_what_plugins_declare():
    reg = registry(Source, Alembic, AbcCheck, NeedsSource)
    ok = workflow(Step("abc", "alembic"), Step("check", "abccheck"))
    assert check_workflow(ok, reg, "maya") == []
    broken = workflow(Step("check", "abccheck"), Step("abc", "alembic"))
    (problem,) = check_workflow(broken, reg, "maya")
    assert problem.code == "missing_input" and problem.step == "check"
    assert "'abc' produces it" in problem.message
    # A step can add a requirement of its own.
    extra = workflow(Step("abc", "alembic"), Step("usd", "needssource", requires=("alembic",)))
    assert [p.step for p in check_workflow(extra, reg, "maya")] == ["usd"]


# Left out ----------------------------------------------------------------------------


def test_a_step_whose_plugin_is_not_loaded_is_left_out(tmp_path):
    workflow = Workflow(
        name="w",
        steps=(
            Step(id="ngons", plugin="ngons", kind="validator"),
            Step(id="houdini_only", plugin="houdini_only", kind="validator"),
            Step(id="source", plugin="source", kind="extractor"),
            Step(id="after_missing", plugin="alembic", kind="extractor", after=("houdini_only",)),
        ),
    )
    runner = WorkflowRunner(registry(Ngons, Source, Alembic), dcc="maya")
    problems = check_workflow(workflow, runner.registry, "maya")
    assert [(p.code, p.severity, p.step) for p in problems] == [
        ("unknown_plugin", "warning", "houdini_only")
    ]
    bound = runner.bind(workflow)
    assert [s.id for s in bound.steps] == ["ngons", "source", "after_missing"]
    assert [(x.step.id, x.reason) for x in bound.left_out] == [("houdini_only", "unavailable")]
    events = []
    result = runner.run_workflow(workflow, output_dir=tmp_path, progress=events.append)
    states = {r.step: (r.state, r.message) for r in result.steps}
    assert states["houdini_only"] == ("unavailable", "Not available in maya.")
    assert states["after_missing"][0] == "ok"  # it only runs after the missing step
    assert CALLS == ["ngons", "source", "alembic"]
    assert [e["state"] for e in events if e["step"] == "houdini_only"] == ["unavailable"]
    recorded = result.provenance()["steps"]
    assert [(s["id"], s["state"]) for s in recorded] == [
        ("ngons", "ok"),
        ("houdini_only", "unavailable"),
        ("source", "ok"),
        ("after_missing", "ok"),
    ]
    assert recorded[1] == {
        "id": "houdini_only",
        "plugin": "houdini_only",
        "kind": "validator",
        "state": "unavailable",
        "message": "Not available in maya.",
    }


def test_a_step_marked_off_is_left_out_as_skipped(tmp_path):
    workflow = Workflow(
        name="w",
        steps=(
            Step(id="source", plugin="source", kind="extractor"),
            Step(id="alembic", plugin="alembic", off=True),
        ),
    )
    runner = WorkflowRunner(registry(Source, Alembic), dcc="maya")
    result = runner.run_workflow(workflow, output_dir=tmp_path)
    states = {r.step: (r.state, r.message) for r in result.steps}
    assert states["alembic"] == ("skipped", "Switched off for this publish.")
    assert CALLS == ["source"]
    assert "off" not in workflow.steps[1].to_dict()
    # The plugin is loaded here, so the record still says which one was switched off.
    recorded = result.provenance()["steps"][1]
    assert (recorded["kind"], recorded["state"]) == ("extractor", "skipped")
    assert recorded["version"] == "1" and "sha256" in recorded


def test_the_record_says_why_each_step_did_not_run(tmp_path):
    """Its condition, the skip of the step it needs, the artist's switch, or the DCC; a step
    that ran keeps no message."""

    class NeedsAlembic(Alembic):
        name = "needs_alembic"
        role = "again"
        requires = ("alembic",)

    never = Condition("metadata", "stage", "not_equals", "blocking")
    wf = workflow(
        Step("source", "source"),
        Step("abc", "alembic", when=never),
        Step("again", "needs_alembic", after=("abc",)),
        Step("off", "alembic", off=True, produces=("other",)),
        Step("gone", "gone", kind="extractor", produces=("fbx",)),
        Step("check", "strict", when=never, after=("source",)),
    )
    runner = WorkflowRunner(registry(Source, Alembic, NeedsAlembic, Strict), "maya")
    context = runner.context(metadata={"stage": "blocking"})
    result = runner.run_workflow(wf, context, output_dir=tmp_path)
    recorded = {s["id"]: (s["state"], s.get("message")) for s in result.provenance()["steps"]}
    why = 'Skipped: metadata stage is "blocking".'
    assert recorded == {
        "source": ("ok", None),
        "abc": ("skipped", why),
        "again": ("skipped", f"Skipped: {result.workflow.step('abc').info.label} did not run."),
        "off": ("skipped", "Switched off for this publish."),
        "gone": ("unavailable", "Not available in maya."),
        "check": ("skipped", why),
    }


@pytest.mark.parametrize("state", ["ok", "warning", "failed", "blocked", "unavailable"])
def test_only_a_skipped_step_drops_skipped_from_its_reason(state):
    said = "Skipped: 3 objects have no UVs"
    assert StepResult("uvs", "uvs", "validator", state=state, message=said).reason == said
    skipped = StepResult("uvs", "uvs", "validator", state="skipped", message=said)
    assert skipped.reason == "3 objects have no UVs"


def test_left_out_steps_know_what_they_would_have_written():
    wf = workflow(
        Step("abc", "alembic", off=True),
        Step("says", "gone", kind="extractor", produces=("usd",)),
        Step("silent", "gone", kind="extractor"),
    )
    left = bind_workflow(wf, registry(Alembic), "maya").left_out
    assert [(x.step.id, x.reason, x.produces) for x in left] == [
        ("abc", "off", ("alembic",)),
        ("says", "unavailable", ("usd",)),
        ("silent", "unavailable", None),
    ]
    assert left[0].info.name == "alembic" and left[1].info is None


def test_a_plan_lists_left_out_steps_as_not_running():
    wf = workflow(
        Step("gone", "gone", kind="validator"),
        Step("source", "source"),
        Step("abc", "alembic", off=True),
    )
    plan = WorkflowRunner(registry(Source, Alembic), "maya").plan(wf)
    assert [(p.step, p.will_run, p.left_out, p.reason) for p in plan] == [
        ("gone", False, "unavailable", "not available in maya"),
        ("source", True, "", ""),
        ("abc", False, "off", "switched off for this publish"),
    ]


@pytest.mark.parametrize("dcc", ["", "*"])
def test_a_left_out_step_reads_well_when_no_dcc_is_known(tmp_path, dcc):
    wf = workflow(Step("gone", "gone", kind="validator"), Step("source", "source"))
    runner = WorkflowRunner(registry(Source), dcc)
    result = runner.run_workflow(wf, output_dir=tmp_path)
    assert result.result("gone").message == "Not available in this DCC."
    assert runner.plan(wf)[0].reason == "not available in this DCC"


def test_a_package_validator_after_missing_extracts_sees_the_scene_file(tmp_path):
    seen = []

    class PackageCheck(Validator):
        target = "package"

        def check(self, context):
            CALLS.append("package_check")
            seen.extend(e.role for e in context.elements)
            return ValidationResult.ok()

    reg = registry(Ngons, Source, PackageCheck)
    wf = workflow(
        Step("ngons", "ngons", kind="validator"),
        Step("archive", "archive", kind="extractor"),
        Step("texture_bundle", "texture_bundle", kind="extractor"),
        Step("package_check", "packagecheck", kind="validator"),
    )
    wf, _notes = with_scene_fallback(wf, reg, "maya")
    result = WorkflowRunner(reg, "maya").run_workflow(wf, output_dir=tmp_path)
    assert result.ok
    assert CALLS == ["ngons", "source", "package_check"]
    assert seen == ["source"]


# Parity with PublishRunner ------------------------------------------------------------


@pytest.mark.parametrize(
    "state",
    [{}, {"ngons_fail": True}, {"alembic_fail": True}, {"package_fail": True}, {"alembic_skip": 1}],
)
def test_default_workflow_matches_publish_runner(tmp_path, state):
    reg = registry()
    STATE.update(state)
    old = PublishRunner(reg, "maya").run(tmp_path / "old", PublishRunner(reg, "maya").context())
    old_calls = list(CALLS)
    CALLS.clear()
    runner = WorkflowRunner(reg, "maya")
    new = runner.run_workflow(None, runner.context(), output_dir=tmp_path / "new")
    assert CALLS == old_calls
    assert new.report.to_dict() == old.report.to_dict()
    assert new.package_report.to_dict() == old.package_report.to_dict()
    assert [(x.plugin, x.state, x.message) for x in new.extractions] == [
        (x.plugin, x.state, x.message) for x in old.extractions
    ]
    assert [(r, p.name) for r, p in new.elements] == [(r, p.name) for r, p in old.elements]
    assert new.ok == old.ok


def test_ignoring_a_step_by_its_id_ignores_that_step_only(tmp_path):
    STATE["ngons_fail"] = True
    wf = Workflow(
        name="two",
        steps=(
            Step("ngons", "ngons", kind="validator"),
            Step("ngons-2", "ngons", kind="validator"),
            Step("source", "source", kind="extractor"),
        ),
    )

    def ignored(*names):
        result = WorkflowRunner(registry(), "maya").run_workflow(
            wf, output_dir=tmp_path, ignore=names
        )
        return [step.ignored for step in result.steps if step.plugin == "ngons"]

    assert ignored("ngons") == [True, False]  # a step's id, though it is the plugin's name too
    assert ignored("ngons-2") == [False, True]
    assert ignored("ngons", "ngons-2") == [True, True]
    renamed = [dataclasses.replace(s, id=s.id.replace("ngons", "mesh")) for s in wf.steps]
    wf = dataclasses.replace(wf, steps=tuple(renamed))
    assert ignored("ngons") == [True, True]  # no step is named so: the plugin, everywhere


def test_the_report_is_not_passed_while_another_step_of_the_ignored_plugin_blocks(tmp_path):
    STATE["ngons_fail"] = True
    wf = Workflow(
        name="two",
        steps=(
            Step("ngons", "ngons", kind="validator"),
            Step("ngons-2", "ngons", kind="validator"),
            Step("source", "source", kind="extractor"),
        ),
    )

    def report(*names):
        runner = WorkflowRunner(registry(), "maya")
        return runner.run_workflow(wf, output_dir=tmp_path, ignore=names).report

    for name, ignored in (("ngons", [True, False]), ("ngons-2", [False, True])):
        found = report(name)
        assert not found.passed and len(found.blocking) == 1
        assert [r["ignored"] for r in found.to_dict()["results"]] == ignored
    assert report("ngons", "ngons-2").passed


def test_ignored_and_stop_on_failed_match_publish_runner(tmp_path):
    reg = registry()
    STATE.update(ngons_fail=True, strict_fail=True)
    old = PublishRunner(reg, "maya").run(tmp_path / "old", stop_on_failed=True, ignore=["ngons"])
    old_calls = list(CALLS)
    CALLS.clear()
    new = WorkflowRunner(reg, "maya").run_workflow(
        output_dir=tmp_path / "new", stop_on_failed=True, ignore=["ngons"]
    )
    # Stopped at ngons (strict never ran); its failure was ignored, so extraction went on.
    assert CALLS == old_calls == ["ngons", "source", "alembic", "count:2"]
    assert new.report.to_dict() == old.report.to_dict()
    assert new.ok == old.ok is True

    CALLS.clear()
    STATE.update(strict_fail=False)
    new = WorkflowRunner(reg, "maya").run_workflow(output_dir=tmp_path / "n2", ignore=["ngons"])
    assert new.ok and new.result("ngons").ignored
    assert CALLS == ["ngons", "strict", "source", "alembic", "count:2"]


# Gating ------------------------------------------------------------------------------


def test_a_blocking_failure_stops_extraction_and_claims_nothing(tmp_path):
    STATE.update(ngons_fail=True)
    prepared = []
    runner = WorkflowRunner(registry(), "maya")
    result = runner.run_workflow(prepare=lambda: prepared.append(1) or tmp_path)
    assert prepared == []
    assert [(r.step, r.state) for r in result.steps] == [
        ("ngons", "failed"),
        ("strict", "warning"),  # validators of the same target still run
        ("source", "blocked"),
        ("alembic", "blocked"),
        ("packagecount", "blocked"),
    ]
    assert result.result("source").message == "Not run: ngons failed."
    assert not result.ok and result.output_dir is None
    # Artists get the plugin's message and its select action; the step id is metadata.
    failed = result.report.blocking[0]
    assert failed.message == "Two meshes have ngons." and failed.select is not None
    failed.select()
    assert CALLS[-1] == "select"


def test_prepare_claims_once_when_the_first_writer_runs(tmp_path):
    runner = WorkflowRunner(registry(), "maya")
    calls = []

    def prepare():
        calls.append(list(CALLS))
        return tmp_path / "v007", 7

    result = runner.run_workflow(context=runner.context(name="hero"), prepare=prepare)
    assert calls == [["ngons", "strict"]]
    assert result.ok and result.publish_version == 7
    assert (tmp_path / "v007" / "cache_v007.abc").is_file()


def test_fan_out_branch_runs_beside_a_failure(tmp_path):
    STATE.update(ngons_fail=True)
    wf = workflow(
        Step("ngons", "ngons"),
        Step("abc", "alembic"),
        Step("source", "source", after=()),
    )
    result = WorkflowRunner(registry(), "maya").run_workflow(wf, output_dir=tmp_path)
    assert [(r.step, r.state) for r in result.steps] == [
        ("ngons", "failed"),
        ("abc", "blocked"),
        ("source", "ok"),
    ]
    assert not result.ok


class Stop(Hook):
    records = ("publish_version",)

    def pre(self, event):
        self.veto("frozen")


@pytest.mark.parametrize("after", [(), ("ngons",)])
def test_a_hook_veto_stops_every_branch_before_a_number_is_claimed(tmp_path, after):
    reg = registry(Ngons, Source, Stop)
    wf = workflow(Step("ngons", "ngons", after=()), Step("source", "source", after=after))
    hooked, added = with_hooks(wf, reg, "maya")
    assert added == ["Hook stop runs as step stop."]
    assert hooked.step("source").after == ("stop", *after)
    prepared = []
    result = WorkflowRunner(reg, "maya").run_workflow(
        hooked, prepare=lambda: prepared.append(1) or tmp_path
    )
    assert [(r.step, r.state) for r in result.steps] == [
        ("stop", "failed"),
        ("ngons", "blocked"),
        ("source", "blocked"),
    ]
    assert prepared == []


class Late(Hook):
    records = ("publish_version",)
    stage = "after_extract"

    def pre(self, event):
        CALLS.append("late:" + ",".join(sorted(e.role for e in event.context.elements)))


class Later(Late):
    pass


def test_an_after_extract_hook_waits_for_every_branch(tmp_path):
    reg = registry(Alembic, Source, Ngons, Late, Later)
    wf = workflow(
        Step("ngons", "ngons"),
        Step("abc", "alembic"),
        Step("source", "source", after=()),
    )
    hooked, added = with_hooks(wf, reg, "maya")
    assert added == ["Hook late runs as step late.", "Hook later runs as step later."]
    assert hooked.step("late").after == ("abc", "source")
    assert hooked.step("later").after is None  # chains on the first
    result = WorkflowRunner(reg, "maya").run_workflow(hooked, output_dir=tmp_path / "a")
    assert result.ok, [s.to_dict() for s in result.steps]
    assert [c for c in CALLS if c.startswith("late")] == ["late:alembic,source"] * 2
    STATE.update(ngons_fail=True)  # blocks the abc branch only
    result = WorkflowRunner(reg, "maya").run_workflow(hooked, output_dir=tmp_path / "b")
    assert result.result("source").state == "ok"
    assert result.result("late").state == "blocked"
    assert result.result("later").state == "blocked"


def test_conditions_skip_steps(tmp_path):
    wf = workflow(
        Step("source", "source", when=Condition("setting", "tag", "equals", "x")),
        Step("abc", "alembic", when=Condition("context", "category", "equals", "Animation")),
        Step("strict", "strict", when=Condition("metadata", "mode", "not_equals", "fast")),
    )
    runner = WorkflowRunner(registry(), "maya")
    result = runner.run_workflow(
        wf, runner.context(category="Model", metadata={"mode": "fast"}), output_dir=tmp_path
    )
    assert [(r.step, r.state) for r in result.steps] == [
        ("source", "ok"),
        ("abc", "skipped"),
        ("strict", "skipped"),
    ]
    assert result.result("abc").message == 'Skipped: context category is "Model".'
    assert result.ok
    plan = runner.plan(wf, runner.context(category="Animation"))
    assert [(p.step, p.will_run) for p in plan] == [
        ("source", True),
        ("abc", True),
        ("strict", True),
    ]
    assert plan[1].condition == 'context.category == "Animation"'


def test_step_settings_go_on_top_of_studio_settings(tmp_path):
    wf = workflow(Step("source", "source", settings={"tag": "step"}))
    runner = WorkflowRunner(registry(), "maya", studio_settings={"source": {"tag": "studio"}})
    runner.run_workflow(wf, output_dir=tmp_path)
    assert (tmp_path / "scene.ma").read_text() == "scene step"


def test_inputs_flow_only_where_required(tmp_path):
    reg = registry(Source, Alembic, AbcCheck, NeedsSource, PackageCount)
    wf = workflow(
        Step("source", "source"),
        Step("abc", "alembic"),
        Step("usd", "needssource"),
        Step("abc_check", "abccheck"),
        Step("count", "packagecount"),
    )
    result = WorkflowRunner(reg, "maya").run_workflow(wf, output_dir=tmp_path)
    assert result.ok
    # Extractors see only what they require; package validators see every element.
    assert CALLS == ["source", "alembic", "usd:source", "abc_check:alembic,source,usd", "count:3"]


def test_a_step_named_twice_in_after_runs_its_child_once(tmp_path):
    wf = workflow(
        Step("ngons", "ngons"),
        Step("source", "source", after=("ngons", "ngons")),
        Step("abc", "alembic", after=("source", "source")),
    )
    result = WorkflowRunner(registry(), "maya").run_workflow(wf, output_dir=tmp_path)
    assert result.ok
    assert CALLS == ["ngons", "source", "alembic"]


def test_a_missing_input_at_run_time_fails_the_step(tmp_path):
    STATE.update(alembic_skip=True)
    reg = registry(Source, Alembic, AbcCheck)
    wf = workflow(Step("source", "source"), Step("abc", "alembic"), Step("check", "abccheck"))
    result = WorkflowRunner(reg, "maya").run_workflow(wf, output_dir=tmp_path)
    assert [(r.step, r.state) for r in result.steps] == [
        ("source", "ok"),
        ("abc", "skipped"),
        ("check", "failed"),
    ]
    assert "needs 'alembic'" in result.result("check").message
    assert not result.package_report.passed and not result.ok


# A skip travels down the wire ---------------------------------------------------------

OFF = Condition("metadata", "mode", "equals", "anim")  # the default context has no mode


class FromUsd(Extractor):
    role = "preview"
    requires = ("usd",)

    def extract(self, output_dir, context):
        CALLS.append("preview")
        path = Path(output_dir) / "preview.png"
        path.write_text("png")
        return [self.element(path)]


class UsdAndAbcCheck(Validator):
    target = "package"
    requires = ("usd", "alembic")

    def check(self, context):
        CALLS.append("both")
        return ValidationResult.ok()


def _chain(alembic_step):
    return workflow(
        Step("source", "source", kind="extractor"),
        alembic_step,
        Step("abc_check", "abccheck", kind="validator"),
    )


@pytest.mark.parametrize(
    "alembic_step, plugins, label",
    [
        (
            Step("alembic", "alembic", kind="extractor", when=OFF),
            (Source, Alembic, AbcCheck),
            "Alembic",
        ),
        (
            Step("alembic", "alembic", kind="extractor", off=True),
            (Source, Alembic, AbcCheck),
            "Alembic",
        ),
        (Step("alembic", "alembic", kind="extractor"), (Source, AbcCheck), "alembic"),
    ],
    ids=["condition", "switched_off", "not_in_this_dcc"],
)
def test_a_step_is_skipped_when_the_file_it_needs_was_skipped(
    tmp_path, alembic_step, plugins, label
):
    runner = WorkflowRunner(registry(*plugins), dcc="maya")
    result = runner.run_workflow(_chain(alembic_step), output_dir=tmp_path)
    check = result.result("abc_check")
    assert (check.state, check.message) == ("skipped", f"Skipped: {label} did not run.")
    assert check.validation is None
    assert CALLS == ["source"]
    assert result.ok


def test_a_step_still_fails_when_the_file_it_needs_failed(tmp_path):
    STATE["alembic_fail"] = True
    runner = WorkflowRunner(registry(Source, Alembic, AbcCheck), dcc="maya")
    step = Step("alembic", "alembic", kind="extractor")
    result = runner.run_workflow(_chain(step), output_dir=tmp_path)
    check = result.result("abc_check")
    assert check.state == "failed"
    assert "which no earlier step wrote in this run" in check.message
    assert not result.package_report.passed and not result.ok


def test_a_skip_travels_through_every_step_down_the_wire(tmp_path):
    wf = workflow(
        Step("abc", "alembic"),
        Step("source", "source", when=OFF),
        Step("usd", "needssource"),
        Step("preview", "fromusd"),
    )
    reg = registry(Source, Alembic, NeedsSource, FromUsd)
    result = WorkflowRunner(reg, "maya").run_workflow(wf, output_dir=tmp_path)
    assert [(r.step, r.state) for r in result.steps] == [
        ("abc", "ok"),
        ("source", "skipped"),
        ("usd", "skipped"),
        ("preview", "skipped"),
    ]
    assert result.result("usd").message == "Skipped: Source did not run."
    assert result.result("preview").message == "Skipped: NeedsSource did not run."
    assert CALLS == ["alembic"] and result.ok


def test_a_package_validator_that_needs_no_role_runs_after_a_skip(tmp_path):
    wf = workflow(
        Step("source", "source"), Step("abc", "alembic", when=OFF), Step("count", "packagecount")
    )
    reg = registry(Source, Alembic, PackageCount)
    result = WorkflowRunner(reg, "maya").run_workflow(wf, output_dir=tmp_path)
    assert [r.state for r in result.steps] == ["ok", "skipped", "ok"]
    assert CALLS == ["source", "count:1"]


def test_a_failed_file_outweighs_a_skipped_one(tmp_path):
    STATE["alembic_fail"] = True
    wf = workflow(
        Step("source", "source"),
        Step("usd", "needssource", when=OFF),
        Step("abc", "alembic"),
        Step("both", "usdandabccheck"),
    )
    reg = registry(Source, Alembic, NeedsSource, UsdAndAbcCheck)
    result = WorkflowRunner(reg, "maya").run_workflow(wf, output_dir=tmp_path)
    assert result.result("both").state == "failed"


@pytest.mark.parametrize("trouble", ["alembic_fail", "alembic_skip"])
@pytest.mark.parametrize("off_first", [True, False])
def test_a_skipped_writer_does_not_excuse_another_that_ran(tmp_path, trouble, off_first):
    """Two steps write one role: one is skipped on purpose, the other ran and wrote nothing."""
    STATE[trouble] = True
    ran = Step("ran", "alembic", when=Condition("metadata", "mode", "not_equals", "anim"))
    writers = [Step("off", "alembic", when=OFF), ran]
    wf = workflow(
        Step("source", "source"),
        *(writers if off_first else reversed(writers)),
        Step("check", "abccheck"),
    )
    result = WorkflowRunner(registry(Source, Alembic, AbcCheck), "maya").run_workflow(
        wf, output_dir=tmp_path
    )
    assert CALLS == ["source", "alembic"]
    assert result.result("off").state == "skipped"
    assert result.result("check").state == "failed"
    assert not result.ok


def test_a_skip_names_the_step_that_declares_the_file(tmp_path):
    """What the plugin "gone" would have written is not known; "abc" says it writes it."""
    wf = workflow(
        Step("source", "source"),
        Step("gone", "gone", kind="extractor"),
        Step("abc", "maya_abc", kind="extractor", produces=("alembic",)),
        Step("check", "abccheck"),
    )
    result = WorkflowRunner(registry(Source, AbcCheck), "maya").run_workflow(
        wf, output_dir=tmp_path
    )
    assert result.result("check").message == "Skipped: maya_abc did not run."


def test_an_unavailable_validator_is_never_the_missing_writer(tmp_path):
    wf = workflow(
        Step("gone", "gone", kind="validator"),
        Step("source", "source", produces=("source", "alembic")),  # says more than it writes
        Step("check", "abccheck"),
    )
    reg = registry(Source, AbcCheck)
    result = WorkflowRunner(reg, "maya").run_workflow(wf, output_dir=tmp_path)
    assert result.result("gone").state == "unavailable"
    assert result.result("check").state == "failed"


def test_writers_need_an_output_folder():
    with pytest.raises(WorkflowError, match="give an output folder"):
        WorkflowRunner(registry(), "maya").run_workflow()


def test_provenance_pins_every_plugin(tmp_path):
    runner = WorkflowRunner(registry(), "maya")
    result = runner.run_workflow(output_dir=tmp_path)
    record = result.provenance()
    assert record["name"] == "default" and record["builtin"] is True
    assert record["hash"] == runner.default_workflow().hash
    first = record["steps"][0]
    assert first["id"] == "ngons" and first["plugin"] == "ngons" and first["version"] == "1"
    assert len(first["sha256"]) == 64 and first["state"] == "ok"
    assert [s["state"] for s in record["steps"]] == ["ok", "warning", "ok", "ok", "ok"]


# Resume -------------------------------------------------------------------------------


def test_resume_skips_unchanged_steps_and_reruns_the_failed_one(tmp_path):
    reg = registry(Ngons, Source, Alembic, PackageCount)
    runner = WorkflowRunner(reg, "maya")
    run = RunDir(tmp_path / "run")
    STATE.update(alembic_fail=True)
    first = runner.run_workflow(
        output_dir=tmp_path / "v001", run_dir=run, scene_hash="sha256:a", context=None
    )
    assert not first.ok
    assert run.read_manifest()["attempt"] == 1
    assert run.read_step("alembic")["state"] == "failed"

    CALLS.clear()
    STATE.clear()
    second = runner.run_workflow(output_dir=tmp_path / "v002", run_dir=run, scene_hash="sha256:a")
    assert second.ok
    assert CALLS == ["alembic", "count:2"]  # ngons and source were reused
    assert [r.cached for r in second.steps] == [True, True, False, False]
    assert (tmp_path / "v002" / "scene.ma").read_text() == "scene x"
    assert run.read_manifest()["attempt"] == 2
    assert second.provenance()["steps"][1]["cached"] is True

    # A new scene runs everything that reads it again; the package check sees the
    # same files as last time, so it is reused.
    CALLS.clear()
    runner.run_workflow(output_dir=tmp_path / "v003", run_dir=run, scene_hash="sha256:b")
    assert CALLS == ["ngons", "source", "alembic"]


def test_resume_reruns_when_reused_files_changed_or_inputs_differ(tmp_path):
    reg = registry(Source, PackageCount)
    runner = WorkflowRunner(reg, "maya")
    run = RunDir(tmp_path / "run")
    runner.run_workflow(output_dir=tmp_path / "a", run_dir=run, scene_hash="s")
    (tmp_path / "a" / "scene.ma").write_text("tampered")
    CALLS.clear()
    runner.run_workflow(output_dir=tmp_path / "b", run_dir=run, scene_hash="s")
    assert CALLS == ["source"]  # rewritten as before, so the package check is reused
    # Same inputs, same files: nothing reruns but the package check (its inputs match too).
    CALLS.clear()
    runner.run_workflow(output_dir=tmp_path / "c", run_dir=run, scene_hash="s")
    assert CALLS == []
    # Other settings are other inputs.
    CALLS.clear()
    other = WorkflowRunner(reg, "maya", studio_settings={"source": {"tag": "y"}})
    other.run_workflow(output_dir=tmp_path / "d", run_dir=run, scene_hash="s")
    assert CALLS == ["source", "count:1"]


def test_no_scene_hash_or_publish_version_change_means_no_reuse(tmp_path):
    runner = WorkflowRunner(registry(Source, Alembic), "maya")
    run = tmp_path / "run"
    runner.run_workflow(output_dir=tmp_path / "a", run_dir=run)
    CALLS.clear()
    runner.run_workflow(output_dir=tmp_path / "b", run_dir=run)
    assert CALLS == ["source", "alembic"]
    # Alembic names files after the publish version, so a new number reruns it;
    # Source does not (uses_publish_version = False), so it is reused.
    runner.run_workflow(prepare=lambda: (tmp_path / "v1", 1), run_dir=run, scene_hash="s")
    CALLS.clear()
    result = runner.run_workflow(prepare=lambda: (tmp_path / "v2", 2), run_dir=run, scene_hash="s")
    assert CALLS == ["alembic"]
    assert sorted(p.name for _r, p in result.elements) == ["cache_v002.abc", "scene.ma"]
