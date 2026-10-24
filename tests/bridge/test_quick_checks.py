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


def _count(monkeypatch, owner, name):
    """Wrap ``owner.name`` so each call is counted in the returned list."""
    calls = []
    real = getattr(owner, name)

    def counted(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, counted)
    return calls


def test_a_save_checks_with_the_hash_it_recorded(checked, project, handler, monkeypatch):
    from tik_manager5.engine.publishing import recorded_scene_sha256
    from tik_manager5.workflows import runs

    engine = project["engine"]
    start(checked, project)
    hashed = _count(monkeypatch, runs, "hash_path")
    refreshed = _count(monkeypatch, engine, "refresh")
    resolved = _count(monkeypatch, engine, "metadata")
    handler.content = "ngon scene"
    handler.modified = True
    saved = checked.save()
    assert saved.ok
    assert hashed == []  # the save hashed the scene; the checks do not read it again
    recorded = engine.index.value(saved.work_version.id, "checks")["scene_sha256"]
    assert recorded == recorded_scene_sha256(engine.ctx, saved.work_version)
    # One action reads the share's event logs once, not once per settings lookup (it was
    # 10 times), and the plugin context resolves its metadata once, not twice.
    assert len(refreshed) <= 2 and len(resolved) <= 3
    # Between actions every read sees the share again.
    assert engine.read_max_age == 0.0


def test_validate_still_hashes_the_file_on_disk(checked, project, handler):
    from tik_manager5.engine.publishing import recorded_scene_sha256

    engine = project["engine"]
    record = start(checked, project).work_version
    path = engine.ctx.file_path(record, record.body["scene_path"])
    path.write_text("changed outside Tik Manager")
    scene = checked.validate().scene_hash
    assert scene and scene != "sha256:" + recorded_scene_sha256(engine.ctx, record)


@pytest.fixture
def publishing(project, handler):
    from tik_manager5.workflows import WorkflowRunner

    STATE.clear()
    registry = plugins.PluginRegistry()
    for plugin in (Ngons, plugins.SceneCopy):
        registry.register(plugin)
    runner = WorkflowRunner(registry, "maya", dcc_handler=handler)
    return Session(project["engine"], handler, runner=runner)


def test_a_publish_hashes_the_scene_once(publishing, project, handler, monkeypatch):
    from tik_manager5.engine.publishing import recorded_scene_sha256
    from tik_manager5.workflows import runs

    engine = project["engine"]
    record = start(publishing, project).work_version
    hashed = _count(monkeypatch, runs, "hash_path")
    compared = _count(monkeypatch, engine.work_versions, "scene_changed")
    seen = {}
    real = publishing._runner.run_workflow

    def run_workflow(*args, **kwargs):
        seen["scene_hash"] = kwargs.get("scene_hash")
        return real(*args, **kwargs)

    monkeypatch.setattr(publishing._runner, "run_workflow", run_workflow)
    result = publishing.publish("first")
    assert result.ok, (result.message, result.details)
    assert len(compared) == 1  # the seal compared the file with its recorded hash
    assert seen["scene_hash"] == "sha256:" + recorded_scene_sha256(engine.ctx, record)
    assert not [a for a in hashed if str(a[0]).endswith(record.body["scene_path"])]


def test_a_publish_hashes_the_scene_when_it_could_not_compare_it(
    publishing, project, handler, monkeypatch
):
    from tik_manager5.workflows import runs

    engine = project["engine"]
    record = start(publishing, project).work_version
    path = engine.ctx.file_path(record, record.body["scene_path"])

    def cannot(*args, **kwargs):
        raise OSError("the share is busy")

    monkeypatch.setattr(engine, "scene_changed", cannot)
    hashed = _count(monkeypatch, runs, "hash_path")
    result = publishing.publish("first")
    assert result.ok, (result.message, result.details)
    assert [a for a in hashed if str(a[0]) == str(path)]
