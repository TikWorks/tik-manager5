"""Save and publish hooks in the DCC (TM5-170): a pre-publish hook is an action step of
the publish workflow, pinned in the provenance; its veto reads the same everywhere."""

from __future__ import annotations

import pytest

from tik_bridge.session import Session
from tik_manager5 import plugins

from .test_session import WF_CALLS, WF_STATE, _workflow_plugins, start

HEARD: list = []


class Gate(plugins.Hook):
    """Stops a publish when the scene says 'wip'."""

    label = "Studio gate"
    records = ("publish_version",)

    def pre(self, event):
        HEARD.append(("pre", event.phase, event.info.get("work_version_id")))
        if "wip" in event.context.dcc.content:
            self.veto("the scene is marked WIP")

    def post(self, event):
        HEARD.append(("post", event.record.body["number"]))
        return "Farm notified."


class SizeCheck(plugins.Hook):
    """After extraction: sees the files and may still say no."""

    records = ("publish_version",)
    stage = "after_extract"

    def pre(self, event):
        roles = sorted(e.role for e in event.context.elements)
        HEARD.append(("after", roles))
        if WF_STATE.get("too_big"):
            raise plugins.Veto("the cache is over 2 GB")


class NoSaves(plugins.Hook):
    label = "Freeze"
    records = ("work_version",)
    actions = ("save",)

    def pre(self, event):
        raise plugins.Veto("the shot is frozen for delivery")


@pytest.fixture
def hooked(project, handler):
    from tik_manager5.workflows import WorkflowRunner

    WF_CALLS.clear()
    WF_STATE.clear()
    HEARD.clear()
    registry = _workflow_plugins()
    for hook in (Gate, SizeCheck):
        registry.register(hook)
    runner = WorkflowRunner(registry, "maya", dcc_handler=handler)
    session = Session(project["engine"], handler, runner=runner)
    start(session, project)
    return session


def test_hooks_run_as_action_steps_around_extraction(hooked, project):
    result = hooked.publish("first")
    assert result.ok, (result.message, result.details)
    assert "Farm notified." in result.details
    workflow = result.publish_version.body["workflow"]
    steps = [(s["id"], s["kind"], s["state"]) for s in workflow["steps"]]
    assert steps == [
        ("ngons_wf", "validator", "ok"),
        ("gate", "action", "ok"),
        ("scene_wf", "extractor", "ok"),
        ("cache_wf", "extractor", "ok"),
        ("sizecheck", "action", "ok"),
    ]
    gate = workflow["steps"][1]
    assert gate["plugin"] == "gate" and gate["sha256"] and gate["version"] == "1"
    assert [p["hook"] for p in workflow["post_hooks"]] == ["gate"]
    assert HEARD[0][:2] == ("pre", "step") and HEARD[0][2]
    assert HEARD[1] == ("after", ["alembic", "scene"])
    assert HEARD[2] == ("post", 1)
    hooks = project["engine"].index.value(result.publish_version.id, "hooks")
    assert [h["hook"] for h in hooks["ran"]] == ["gate"]


def test_a_veto_before_extraction_claims_no_number(hooked, project, handler):
    handler.content = "wip scene"
    hooked.save()
    result = hooked.publish("try")
    assert not result.ok
    assert result.message == (
        "Studio gate stopped the publish: the scene is marked WIP. Nothing was published."
    )
    assert "scene" not in WF_CALLS
    assert not project["engine"].index.records("publish")


def test_a_veto_after_extraction_releases_the_number(hooked, project):
    WF_STATE["too_big"] = True
    result = hooked.publish("try")
    assert not result.ok
    assert result.message.startswith("SizeCheck stopped the publish: the cache is over 2 GB")
    engine = project["engine"]
    (publish,) = engine.index.records("publish")
    assert engine.index.publish_versions(publish.id) == []
    WF_STATE.clear()
    assert hooked.publish("again").publish_version.body["number"] == 2


def test_a_pre_save_veto_comes_back_as_the_failed_save(project, handler):
    registry = _workflow_plugins()
    registry.register(NoSaves)
    from tik_manager5.workflows import WorkflowRunner

    session = Session(
        project["engine"], handler, runner=WorkflowRunner(registry, "maya", dcc_handler=handler)
    )
    start(session, project)
    result = session.save()
    assert not result.ok
    assert result.message == "Freeze stopped the save: the shot is frozen for delivery"
    assert session.increment_version("more").ok  # only saves over are frozen
