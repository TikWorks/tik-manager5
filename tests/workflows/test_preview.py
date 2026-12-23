"""preview_workflow: what a workflow does in one DCC, and that a real run agrees."""

from __future__ import annotations

from pathlib import Path

import pytest

from tik_manager5.plugins import Extractor, Hook, PluginRegistry, ValidationResult, Validator
from tik_manager5.workflows import (
    Condition,
    Step,
    Workflow,
    WorkflowError,
    WorkflowRunner,
    preview_workflow,
    with_hooks,
    with_scene_fallback,
)


class Ngons(Validator):
    def check(self, context):
        return ValidationResult.ok()


class UsdCheck(Validator):
    name = "usd_check"
    target = "package"
    requires = ("usd",)

    def check(self, context):
        return ValidationResult.ok()


class PackageCount(Validator):
    name = "package_count"
    target = "package"

    def check(self, context):
        return ValidationResult.ok()


class _Writes(Extractor):
    def extract(self, output_dir, context):
        path = Path(output_dir) / f"{self.name}.txt"
        path.write_text(self.name)
        return [self.element(path)]


class Source(_Writes):
    role = "source"


class Usd(_Writes):
    role = "usd"


class Alembic(_Writes):
    role = "alembic"


class Preview(_Writes):
    role = "preview"


class Approve(Hook):
    label = "Approval"
    records = ("publish_version",)

    def pre(self, event):
        pass


class Notify(Hook):
    records = ("publish_version",)
    stage = "after_extract"

    def pre(self, event):
        pass


def registry(*plugins):
    reg = PluginRegistry()
    for plugin in plugins:
        reg.register(plugin)
    return reg


def workflow(*steps, **kwargs):
    return Workflow(name="test", steps=tuple(steps), **kwargs)


NGONS = Step("ngons", "ngons", kind="validator")
USD = Step("usd", "usd", kind="extractor")
USD_CHECK = Step("usd_check", "usd_check", kind="validator")
PREVIEW = Step("preview", "preview", kind="extractor", requires=("usd",))
MISSING_USD = workflow(NGONS, USD, USD_CHECK, PREVIEW)


def test_a_missing_plugin_and_what_needs_its_file():
    preview = preview_workflow(MISSING_USD, registry(Ngons, UsdCheck, Preview), "maya")
    assert preview.dcc == "maya"
    assert preview.unavailable == ("usd",)
    assert preview.skipped == ("usd_check", "preview")
    assert preview.fallback == ""  # an extract of the file, preview, is loaded
    assert preview.added == () and preview.notes == ()
    assert preview.to_dict() == {
        "dcc": "maya",
        "unavailable": ["usd"],
        "skipped": ["usd_check", "preview"],
        "fallback": "",
        "added": [],
        "notes": [],
    }


def test_order_only_children_still_run():
    wf = workflow(USD, Step("source", "source", kind="extractor", after=("usd",)))
    preview = preview_workflow(wf, registry(Source), "maya")
    assert preview.unavailable == ("usd",)
    assert preview.skipped == ()


def test_the_scene_fallback_is_named():
    preview = preview_workflow(
        workflow(NGONS, USD, USD_CHECK), registry(Ngons, UsdCheck, Source), "maya"
    )
    assert preview.fallback == "source"
    assert preview.notes == (
        "None of this workflow's extracts is available in maya: the scene file is published.",
    )
    assert (preview.unavailable, preview.skipped) == (("usd",), ("usd_check",))
    assert preview.added == ()  # the scene step is the fallback, not a hook


def test_added_hooks():
    reg = registry(Source, Approve, Notify)
    source = Step("source", "source", kind="extractor")
    preview = preview_workflow(workflow(source), reg, "maya")
    assert preview.added == (
        {"plugin": "approve", "label": "Approval", "stage": "before_extract"},
        {"plugin": "notify", "label": "Notify", "stage": "after_extract"},
    )
    assert preview.fallback == ""
    listed = workflow(Step("ok", "approve", kind="action"), source)
    assert [a["plugin"] for a in preview_workflow(listed, reg, "maya").added] == ["notify"]


def test_a_condition_is_not_evaluated():
    when = Condition("metadata", "mode", "equals", "anim")
    wf = workflow(Step("usd", "usd", kind="extractor", when=when), USD_CHECK)
    preview = preview_workflow(wf, registry(Usd, UsdCheck), "maya")
    assert (preview.unavailable, preview.skipped) == ((), ())


def test_a_workflow_that_cannot_be_bound_raises():
    cycle = workflow(
        Step("a", "source", kind="extractor", after=("b",)),
        Step("b", "ngons", kind="validator", after=("a",)),
    )
    with pytest.raises(WorkflowError):
        preview_workflow(cycle, registry(Ngons, Source, Approve), "maya")


BOTH = Step("both", "package_count", kind="validator", requires=("alembic", "usd"))
CASES = {
    "missing_extract": (MISSING_USD, (Ngons, UsdCheck, Preview)),
    "scene_fallback": (workflow(NGONS, USD, USD_CHECK), (Ngons, UsdCheck, Source)),
    # One of the two files it needs is written; the other's skip still reaches it.
    "one_of_two_files": (
        workflow(Step("alembic", "alembic", kind="extractor"), USD, BOTH),
        (Alembic, PackageCount),
    ),
    "a_skip_travels_on": (
        workflow(NGONS, USD, PREVIEW, Step("last", "package_count", requires=("preview",))),
        (Ngons, Preview, PackageCount),
    ),
    "hooks": (MISSING_USD, (Ngons, UsdCheck, Preview, Approve, Notify)),
    "switched_off": (
        workflow(Step("usd", "usd", kind="extractor", off=True), USD_CHECK),
        (Usd, UsdCheck),
    ),
    "everything_loaded": (MISSING_USD, (Ngons, Usd, UsdCheck, Preview)),
}


@pytest.mark.parametrize("wf, plugins", CASES.values(), ids=CASES.keys())
def test_preview_agrees_with_a_real_run(tmp_path, wf, plugins):
    reg = registry(*plugins)
    # What the bridge runs (``session.py``, ``_workflow_for``).
    run = with_hooks(with_scene_fallback(wf, reg, "maya")[0], reg, "maya")[0]
    result = WorkflowRunner(reg, "maya").run_workflow(run, output_dir=tmp_path)
    assert not result.failed, [s.to_dict() for s in result.failed]
    states = {s.step: s.state for s in result.steps}
    preview = preview_workflow(wf, reg, "maya")
    order = [s.id for s in run.order()]
    assert preview.unavailable == tuple(i for i in order if states[i] == "unavailable")
    assert preview.skipped == tuple(i for i in order if states[i] == "skipped")
