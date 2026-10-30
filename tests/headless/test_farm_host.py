"""The farm seam (TM5-109): a host that runs steps in another process gets the same
gating and provenance; the child runs only the code the publish pinned."""

from __future__ import annotations

import os
import sys
import textwrap
from pathlib import Path

from tik_manager5.plugins import PluginRegistry, ValidationResult
from tik_manager5.workflows import Step, Workflow, WorkflowRunner
from tik_manager5.workflows.farm import (
    SubprocessHost,
    load_pinned,
    run_job,
    step_job,
    step_result,
)

PLUGINS = """
import os
from pathlib import Path

from tik_manager5.plugins import Extractor, ValidationResult, Validator


class Scene(Extractor):
    name = "scene_text"
    role = "text"

    def extract(self, output_dir, context):
        path = Path(output_dir) / "scene.txt"
        path.write_text("pid %d" % os.getpid())
        return [self.element(path)]


class Upper(Extractor):
    name = "upper"
    role = "upper"
    requires = ("text",)

    def extract(self, output_dir, context):
        (text,) = [e for e in context.elements if e.role == "text"]
        path = Path(output_dir) / "upper.txt"
        path.write_text(Path(text.path).read_text().upper() + " in pid %d" % os.getpid())
        return [self.element(path)]


class Size(Validator):
    name = "size"
    target = "package"
    ignorable = True
    settings = {"fail": False}

    def check(self, context):
        roles = sorted(e.role for e in context.elements)
        if context.settings.get("fail"):
            return ValidationResult.failed("too big: %s" % roles, items=roles)
        return ValidationResult.ok("pid %d saw %s" % (os.getpid(), roles))


class Strict(Validator):
    name = "strict"
    target = "package"
    ignorable = False
    settings = {"crash": False}

    def check(self, context):
        if context.settings.get("crash"):
            raise RuntimeError("strict check crashed")
        return ValidationResult.failed("not allowed")
"""


def _setup(tmp_path):
    folder = tmp_path / "plugins"
    folder.mkdir()
    (folder / "farm_plugins.py").write_text(textwrap.dedent(PLUGINS))
    registry = PluginRegistry()
    registry.load_directory(folder, scope="studio")
    assert not registry.errors, registry.errors
    workflow = Workflow(
        "farm",
        steps=(
            Step("scene_text", "scene_text"),
            Step("upper", "upper"),
            Step("size", "size"),
        ),
    )
    return folder, registry, workflow


def test_package_steps_run_in_a_child_with_the_same_results(tmp_path):
    _, registry, workflow = _setup(tmp_path)
    host = SubprocessHost()
    runner = WorkflowRunner(registry, "standalone", host=host)
    result = runner.run_workflow(workflow, runner.context(name="hero"), output_dir=tmp_path / "out")
    assert result.ok, [s.to_dict() for s in result.steps]
    assert host.sent == ["upper", "size"]  # scene_text needs the open scene: in process
    here = f"pid {os.getpid()}"
    upper = (tmp_path / "out" / "upper.txt").read_text()
    assert upper.startswith(here.upper()) and not upper.endswith(here)
    size = result.result("size")
    assert size.validation is not None and size.validation.message.endswith("['text', 'upper']")
    assert result.to_dict()["workflow"]["steps"][2]["sha256"]


def test_a_failed_remote_check_blocks_and_may_be_ignored(tmp_path):
    _, registry, workflow = _setup(tmp_path)
    failing = Workflow(
        "farm",
        steps=workflow.steps[:2] + (Step("size", "size", settings={"fail": True}),),
    )
    runner = WorkflowRunner(registry, "standalone", host=SubprocessHost())
    result = runner.run_workflow(failing, output_dir=tmp_path / "a")
    assert [r.step for r in result.blocking] == ["size"]
    assert result.result("size").validation.items == ("text", "upper")
    ignored = runner.run_workflow(failing, output_dir=tmp_path / "b", ignore=["size"])
    assert ignored.ok and ignored.result("size").ignored


def test_the_child_refuses_a_plugin_file_that_changed(tmp_path):
    folder, registry, workflow = _setup(tmp_path)
    runner = WorkflowRunner(registry, "standalone")
    bound = runner.bind(workflow)
    out = tmp_path / "o"
    out.mkdir()
    (out / "scene.txt").write_text("x")
    from dataclasses import replace

    from tik_manager5.plugins import ExtractedElement

    context = replace(
        runner.context(), output_dir=out, elements=(ExtractedElement("text", out / "scene.txt"),)
    )
    job = step_job(bound.step("upper"), context)
    assert run_job(job)["state"] == "ok"
    path = folder / "farm_plugins.py"
    path.write_text(path.read_text() + "\n# edited after the publish pinned it\n")
    answer = run_job(job)
    assert answer["state"] == "failed"
    assert "changed since the publish pinned it" in answer["message"]


def test_a_child_that_cannot_start_is_a_failed_step(tmp_path):
    _, registry, workflow = _setup(tmp_path)
    host = SubprocessHost(python=str(Path(tmp_path) / "no-python"))
    runner = WorkflowRunner(registry, "standalone", host=host)
    result = runner.run_workflow(workflow, output_dir=tmp_path / "o")
    upper = result.result("upper")
    assert upper.state == "failed" and "could not run on the farm" in upper.message
    assert not result.ok


def test_a_remote_check_keeps_whether_it_may_be_ignored(tmp_path):
    _, registry, workflow = _setup(tmp_path)
    runner = WorkflowRunner(registry, "standalone", host=SubprocessHost())
    for settings in ({}, {"crash": True}):
        strict = Workflow(
            "farm", steps=workflow.steps[:2] + (Step("strict", "strict", settings=settings),)
        )
        out = tmp_path / ("crash" if settings else "fail")
        result = runner.run_workflow(strict, output_dir=out, ignore=["strict"])
        assert not result.ok
        validation = result.result("strict").validation
        assert not result.result("strict").ignored and not validation.ignorable
    assert "Traceback" in validation.detail and "strict check crashed" in validation.detail


def test_a_job_answer_without_ignorable_may_not_be_ignored():
    v = ValidationResult.failed("crash", plugin="x", ignorable=False, detail="tb")
    answer = {"step": "s", "kind": "validator", "state": "failed", "validation": v.to_dict()}
    assert step_result(answer).validation.ignorable is False


EP_PLUGIN = """
from tik_manager5.plugins import ValidationResult, Validator


class V(Validator):
    name = "{name}"

    def check(self, context):
        return ValidationResult.ok()


def plugins():
    return [V]
"""


def test_an_entry_point_plugin_is_rebuilt_from_a_module_or_a_factory(tmp_path, monkeypatch):
    (tmp_path / "ep_top.py").write_text(EP_PLUGIN.format(name="top"))
    (tmp_path / "ep_pkg").mkdir()
    (tmp_path / "ep_pkg" / "__init__.py").write_text("")
    (tmp_path / "ep_pkg" / "mod.py").write_text(EP_PLUGIN.format(name="mod"))
    monkeypatch.syspath_prepend(str(tmp_path))
    for value, name in [
        ("ep_top", "top"),
        ("ep_pkg.mod", "mod"),
        ("ep_pkg.mod:plugins", "mod"),
        ("ep_pkg.mod:V", "mod"),
    ]:
        for module in ("ep_top", "ep_pkg", "ep_pkg.mod"):
            monkeypatch.delitem(sys.modules, module, raising=False)  # fresh, like a worker
        identity = {
            "origin": "entry_point",
            "source": f"studio = {value}",
            "kind": "validator",
            "plugin": name,
        }
        assert load_pinned(identity).name == name, value


HOOKS = """
from tik_manager5.plugins import Hook


class Fine(Hook):
    records = ("publish_version",)

    def pre(self, event):
        pass


class Frozen(Hook):
    records = ("publish_version",)

    def pre(self, event):
        self.veto("frozen")
"""


def test_a_hook_runs_on_the_farm_and_only_its_veto_fails(tmp_path):
    folder = tmp_path / "hooks"
    folder.mkdir()
    (folder / "farm_hooks.py").write_text(textwrap.dedent(HOOKS))
    registry = PluginRegistry()
    registry.load_directory(folder, scope="studio")
    assert not registry.errors, registry.errors
    workflow = Workflow(
        "hooks", steps=(Step("fine", "fine", "action"), Step("frozen", "frozen", "action"))
    )
    runner = WorkflowRunner(registry, "standalone")
    bound = runner.bind(workflow)
    fine = run_job(step_job(bound.step("fine"), runner.context()))
    assert fine["state"] == "ok", fine["message"]
    frozen = run_job(step_job(bound.step("frozen"), runner.context()))
    assert frozen["state"] == "failed" and "frozen" in frozen["message"]


TM4_EXTRACTOR = """
from tik_manager4.dcc.extract_core import ExtractCore


class Notes(ExtractCore):
    nice_name = "Notes"
"""


def test_an_adapted_tm4_plugin_file_is_adapted_again_on_the_farm(tmp_path, monkeypatch):
    folder = tmp_path / "maya" / "extract"
    folder.mkdir(parents=True)
    (folder / "notes.py").write_text(textwrap.dedent(TM4_EXTRACTOR))
    registry = PluginRegistry()
    (info,) = registry.load_directory(folder, tm4_dcc="maya")
    assert info.version == "tm4"
    identity = {
        "origin": info.origin,
        "source": info.source,
        "kind": info.kind,
        "plugin": info.name,
        "sha256": info.sha256,
        "dcc": info.dcc,
        "version": info.version,
    }
    for module in [m for m in sys.modules if m.split(".")[0] == "tik_manager4"]:
        monkeypatch.delitem(sys.modules, module)  # a fresh worker has no compat modules
    cls = load_pinned(identity)
    assert (cls.name, cls.version, cls.dcc) == (info.name, "tm4", "maya")
