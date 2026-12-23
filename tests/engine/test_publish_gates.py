"""The engine's publish gates: every commit is checked against its validators' results and
the category's required validators, whatever made it (decision 0012, TM5-104)."""

from __future__ import annotations

import itertools
import json

import pytest

from tik_manager5.engine.errors import PublishError
from tik_manager5.engine.gates import PublishGateError, check_validations, worst_per_validator
from tik_manager5.workflows import Step, Workflow, library_for

from .conftest import FakeSceneHandler


def _extract(directory):
    path = directory / "scene.ma"
    path.write_text("scene")
    return [("scene", path)]


def _result(plugin, state="ok", **extra):
    return {"plugin": plugin, "state": state, "message": f"{plugin} says {state}", **extra}


def _require(engine, *names):
    engine.set_setting("categories", "Animation", {"type": "shot", "validations": list(names)})


@pytest.fixture
def work_version(engine, shot):
    _require(engine)  # TM4's Animation requires forbidden_nodes and turtle
    return engine.new_work_version(shot["work"].id, FakeSceneHandler())


def test_tm4s_categories_require_their_validations_of_validated_publishes(engine, shot):
    work_version = engine.new_work_version(shot["work"].id, FakeSceneHandler())
    assert engine.required_validations(work_version.id) == ["forbidden_nodes", "turtle"]
    with pytest.raises(PublishGateError, match="forbidden_nodes is required"):
        engine.publish(work_version.id, _extract, "scene", validations=[])
    # A publish that ran no validation at all (the CLI, a file from the hub) is not held.
    assert "validations" not in engine.publish(work_version.id, _extract, "scene").body


def test_results_are_recorded(engine, work_version):
    results = [
        _result("fps", label="FPS", version="2"),
        _result("ngons", "failed", ignored=True, reason="blocking pass, fixed in rig"),
        _result("turtle", "warning"),
    ]
    record = engine.publish(work_version.id, _extract, "scene", validations=results)
    recorded = record.body["validations"]
    assert [(v["plugin"], v["state"]) for v in recorded] == [
        ("fps", "ok"),
        ("ngons", "failed"),
        ("turtle", "warning"),
    ]
    assert recorded[0]["label"] == "FPS" and recorded[0]["version"] == "2"
    assert recorded[1]["ignored"] and recorded[1]["reason"] == "blocking pass, fixed in rig"
    assert "reason" not in recorded[0]


@pytest.mark.parametrize(
    ("result", "problem"),
    [
        (_result("ngons", "failed"), "ngons failed: ngons says failed"),
        (_result("ngons", "failed", ignored=True), "ngons was ignored without a reason"),
        (
            _result("ngons", "failed", ignored=True, ignorable=False, reason="later"),
            "ngons failed and may not be ignored",
        ),
    ],
)
def test_a_failed_validator_refuses_a_scripted_publish(engine, work_version, result, problem):
    with pytest.raises(PublishGateError) as caught:
        engine.publish(work_version.id, _extract, "scene", validations=[result])
    assert caught.value.problems == [problem]
    assert not engine.index.records("publish_version")


def test_the_category_requires_its_validators(engine, work_version):
    _require(engine, "fps", "turtle")
    assert engine.required_validations(work_version.id) == ["fps", "turtle"]
    with pytest.raises(PublishGateError) as caught:
        engine.publish(work_version.id, _extract, "scene", validations=[])
    assert caught.value.problems == [
        "fps is required by the category and did not run",
        "turtle is required by the category and did not run",
    ]
    with pytest.raises(PublishGateError, match="turtle is required"):
        engine.publish(
            work_version.id,
            _extract,
            "scene",
            validations=[_result("fps"), _result("turtle", "not_run")],
        )
    # Not loaded in this DCC: recorded, not blocking (TM4 skipped them too).
    record = engine.publish(
        work_version.id,
        _extract,
        "scene",
        validations=[_result("fps"), _result("turtle", "unavailable")],
    )
    assert [v["state"] for v in record.body["validations"]] == ["ok", "unavailable"]


def test_a_refused_commit_releases_nothing_written(engine, shot, work_version):
    ticket = engine.prepare_publish(work_version.id)
    _extract(ticket.directory)
    with pytest.raises(PublishGateError):
        engine.commit_publish(
            ticket, [("scene", "scene.ma")], "scene", validations=[_result("x", "failed")]
        )
    assert not engine.index.records("publish_version")
    # The same ticket commits once the check passes.
    record = engine.commit_publish(
        ticket, [("scene", "scene.ma")], "scene", validations=[_result("x")]
    )
    assert record.body["number"] == 1


def test_bad_results_are_refused():
    with pytest.raises(PublishError, match="state must be one of"):
        check_validations([{"plugin": "x", "state": "great"}])
    with pytest.raises(PublishError, match="two results"):
        check_validations([_result("x"), _result("x")])
    with pytest.raises(PublishError, match="plugin's name"):
        check_validations([{"state": "ok"}])
    assert check_validations(None) == []


def test_without_a_contract_nothing_changes(engine, work_version):
    record = engine.publish(work_version.id, _extract, "scene")
    assert "validations" not in record.body


# The selected workflow file is the contract (TM5-199) --------------------------------------

MODEL = Workflow(
    name="model",
    steps=(
        Step("ngons", "ngons", kind="validator"),
        Step("strict", "strict", kind="validator"),
        Step("strict_again", "strict", kind="validator"),
        Step("unsaid", "fps"),  # no kind: the gate does not hold it
        Step("scene", "source", kind="extractor"),
    ),
)


@pytest.fixture
def selected(engine, shot, work_version):
    """The category lists fps and turtle; its selected workflow file is ``model``."""
    _require(engine, "fps", "turtle")
    library_for(engine).write(MODEL)
    engine.set_metadata(shot["task"].id, "publish_workflow", {"Animation": "model"})
    return work_version


def test_required_validations_come_from_the_selected_workflow_file(engine, selected):
    assert engine.required_validations(selected.id) == ["ngons", "strict"]
    assert engine.required_source(selected.id) == "publish workflow"


def _missing(library):
    library.path("model").unlink()


def _broken(library):
    library.path("model").write_text("{")


def _not_text(library):
    library.path("model").write_bytes(b"\xff\xfe\x00")


def _cycle(library):
    steps = [{"id": "a", "plugin": "ngons", "kind": "validator", "after": ["a"]}]
    data = {"schema_version": 1, "name": "model", "version": 1, "steps": steps}
    library.path("model").write_text(json.dumps(data))


def _a_folder(library):
    library.path("model").unlink()
    library.path("model").mkdir()


@pytest.mark.parametrize("damage", [_missing, _broken, _not_text, _cycle, _a_folder])
def test_an_unusable_workflow_file_falls_back_to_the_categorys_list(engine, selected, damage):
    damage(library_for(engine))
    assert engine.required_validations(selected.id) == ["fps", "turtle"]
    assert engine.required_source(selected.id) == "category"


@pytest.mark.parametrize("value", ["", "default", 5, "Not A Name", {"Rig": "model"}])
def test_metadata_that_selects_no_file_keeps_the_categorys_list(engine, shot, selected, value):
    engine.set_metadata(shot["task"].id, "publish_workflow", value)
    assert engine.required_validations(selected.id) == ["fps", "turtle"]
    assert engine.required_source(selected.id) == "category"


def test_unreadable_metadata_keeps_the_categorys_list(engine, selected, monkeypatch):
    """The publish window reads it as empty and publishes with the category."""

    def unreadable(record_id):
        raise OSError("the share is gone")

    monkeypatch.setattr(engine, "metadata", unreadable)
    assert engine.required_validations(selected.id) == ["fps", "turtle"]
    assert engine.required_source(selected.id) == "category"


def _publish(engine, work_version, results):
    engine.publish(work_version.id, _extract, "scene", validations=results)


def _commit(engine, work_version, results):
    ticket = engine.prepare_publish(work_version.id)
    _extract(ticket.directory)
    engine.commit_publish(ticket, [("scene", "scene.ma")], "scene", validations=results)


def _snapshot(engine, work_version, results):
    engine.publish_snapshot(work_version.id, "As it is", validations=results)


@pytest.mark.parametrize("publish", [_publish, _commit, _snapshot])
def test_every_publish_names_where_the_requirement_comes_from(engine, shot, selected, publish):
    with pytest.raises(PublishGateError) as caught:
        publish(engine, selected, [_result("ngons")])
    assert caught.value.problems == ["strict is required by the publish workflow and did not run"]
    engine.set_metadata(shot["task"].id, "publish_workflow", "default")
    with pytest.raises(PublishGateError) as caught:
        publish(engine, selected, [_result("fps")])
    assert caught.value.problems == ["turtle is required by the category and did not run"]
    publish(engine, selected, [_result("fps"), _result("turtle")])


def test_the_gate_names_where_the_requirement_comes_from():
    for results in ([], [_result("ngons", "not_run")]):
        with pytest.raises(PublishGateError) as caught:
            check_validations(results, ["ngons"], source="publish workflow")
        assert caught.value.problems == [
            "ngons is required by the publish workflow and did not run"
        ]


def test_the_worst_result_of_a_validator_is_the_one_recorded():
    order = ["failed", "not_run", "warning", "ok", "skipped", "unavailable"]
    for worst, better in itertools.combinations(order, 2):
        for pair in ([worst, better], [better, worst]):
            entries = [*(_result("x", state) for state in pair), _result("y")]
            kept = worst_per_validator(entries)
            assert [(e["plugin"], e["state"]) for e in kept] == [("x", worst), ("y", "ok")]
    # A failure nobody ignored is never hidden behind an ignored one.
    ignored = _result("x", "failed", ignored=True, reason="later")
    assert worst_per_validator([ignored, _result("x", "failed")]) == [_result("x", "failed")]
