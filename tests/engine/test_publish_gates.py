"""The engine's publish gates: every commit is checked against its validators' results and
the category's required validators, whatever made it (decision 0012, TM5-104)."""

from __future__ import annotations

import pytest

from tik_manager5.engine.errors import PublishError
from tik_manager5.engine.gates import PublishGateError, check_validations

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
