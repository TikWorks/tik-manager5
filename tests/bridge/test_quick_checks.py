"""Validate while you work (TM5-108): fast validators run after each save, their results
are recorded on the work version as advisory issues, and Fix and Select work on them."""

from __future__ import annotations

import pytest

from tik_bridge.session import Session
from tik_manager5 import plugins

from .test_session import start

STATE: dict = {}


class Ngons(plugins.Validator):
    """Fast: runs after every save."""

    label = "Ngons"
    fast = True

    def check(self, context):
        STATE.setdefault("ran", []).append("ngons")
        if "ngon" in context.dcc.content:
            return plugins.ValidationResult.failed("2 meshes have ngons.", items=["a", "b"])
        return plugins.ValidationResult.ok("No ngons.")

    def fix(self, context, result):
        context.dcc.content = context.dcc.content.replace("ngon", "quad")
        context.dcc.modified = True
        return self.check(context)

    def select(self, context, result):
        context.dcc.select_nodes(result.items)


class SlowCheck(plugins.Validator):
    """Not fast: only the publish runs it."""

    def check(self, context):
        STATE.setdefault("ran", []).append("slow")
        return plugins.ValidationResult.ok()


class Broken(plugins.Validator):
    fast = True

    def check(self, context):
        raise RuntimeError("boom")


@pytest.fixture
def checked(project, handler):
    from tik_manager5.workflows import WorkflowRunner

    STATE.clear()
    registry = plugins.PluginRegistry()
    for plugin in (Ngons, SlowCheck, Broken, plugins.SceneCopy):
        registry.register(plugin)
    runner = WorkflowRunner(registry, "maya", dcc_handler=handler)
    return Session(project["engine"], handler, runner=runner)


def test_a_save_runs_the_fast_checks_and_records_the_issues(checked, project, handler):
    handler.content = "ngon scene"
    result = start(checked, project)
    assert result.ok
    assert STATE["ran"] == ["ngons"]
    states = {c["plugin"]: c["state"] for c in result.checks}
    assert states == {"ngons": "failed", "broken": "failed"}
    assert any(d.startswith("2 issues: Ngons (2 meshes have ngons.)") for d in result.details)
    recorded = project["engine"].index.value(result.work_version.id, "checks")
    assert recorded["issues"] == 2 and len(recorded["scene_sha256"]) == 64
    assert recorded["results"][0]["items"] == ["a", "b"]


def test_fix_and_select_act_on_what_the_save_found(checked, project, handler):
    handler.content = "ngon scene"
    start(checked, project)
    assert checked.select("ngons").ok and handler.selected == ["a", "b"]
    fixed = checked.fix("ngons")
    assert fixed.ok and handler.content == "quad scene"
    saved = checked.save()
    assert saved.ok
    recorded = project["engine"].index.value(saved.work_version.id, "checks")
    assert [r["state"] for r in recorded["results"]] == ["ok", "failed"]
    assert recorded["issues"] == 1


def test_the_checks_never_block_a_save(checked, project, handler, monkeypatch):
    start(checked, project)

    def explode(*args, **kwargs):
        raise OSError("the share is read-only")

    monkeypatch.setattr(project["engine"], "record_checks", explode)
    handler.modified = True
    result = checked.increment_version("more")
    assert result.ok and result.work_version.body["number"] == 2
    assert result.checks == []


def test_no_fast_checks_no_annotation(project, handler):
    registry = plugins.PluginRegistry()
    registry.register(SlowCheck)
    from tik_manager5.workflows import WorkflowRunner

    session = Session(
        project["engine"], handler, runner=WorkflowRunner(registry, "maya", dcc_handler=handler)
    )
    result = start(session, project)
    assert result.ok and result.checks == []
    assert project["engine"].index.value(result.work_version.id, "checks") is None
