# Workflow File Parity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A publish that runs a workflow *file* behaves exactly like a category publish for the artist, in every DCC, so the publish graph (TM5-199) can safely turn a category into a workflow.

**Architecture:** This is stage 1 of the publish graph design, the engine and bridge only; the hub editor gets its own plan once this lands. A step that cannot run here stays in the graph as a *left-out* step with a recorded result (`unavailable` or `skipped`) instead of stopping the bind, and the runner lets a skip travel down to the steps that need the missing file. The bridge then reads the selected workflow, not the category lists, for the publish window, the artist's choices and the publish gate.

**Tech Stack:** Python 3.9 syntax, standard library only (engine and bridge); pytest; ruff.

**Spec:** `docs/design/publish-graph.md`, section "What must change in the engine first" (changes 1 to 6) and "How it is checked".

## Global Constraints

- `src/tik_manager5` and `bridge/tik_bridge`: Python 3.9 syntax, standard library only, no Qt or DCC imports. No `zip(strict=)`, no `match`.
- The workflow file format stays at `schema_version` 1. Nothing new is written to a workflow file.
- A project with no workflow file must publish exactly as before: every existing test stays green without being edited, except tests that assert the three behaviours this plan changes on purpose (unknown plugin is an error; a skipped producer fails its dependents; the gate names "the category").
- TM4's terms exactly: project, subproject, task, category, work, work version, publish, publish version.
- Placeholder names in tests and docs are universal ones only (John Smith, Jane Doe).
- Before each commit: `ruff check .`, `ruff format --check .`, and the tests named in the task. Before the last commit: `pytest -q`.
- Commit messages end with the two attribution lines this repository's sessions use.

## Review Focus

1. Two steps that run the same validator plugin (different settings or conditions): the publish version records one entry for that plugin, the worst of the two, and the gate does not raise "has two results". (Task 5)
2. A left-out step that other steps name only in `after`: those steps still run, and nothing raises `KeyError` looking up the left-out step's result. (Task 1)
3. Every extract step unavailable here and no scene extractor loaded either: the publish ends with the existing "Nothing to publish" message, not a traceback. (Task 3)
4. The artist switches off every extract of a file workflow: the same "Every extract is switched off; switch one on to publish." as a category publish. (Task 4)
5. The selected workflow file is missing or unreadable when the gate asks for the required validators: the gate uses the category's list and never raises from the lookup. (Task 5)

---

### Task 1: A step this DCC cannot run is left out, not an error

**Files:**
- Modify: `src/tik_manager5/workflows/model.py` (`Step`)
- Modify: `src/tik_manager5/workflows/bind.py` (`BoundWorkflow`, `check_workflow`, `bind_workflow`)
- Modify: `src/tik_manager5/workflows/runner.py` (`StepResult`, `run_workflow`, `plan`, `WorkflowRunResult.provenance`)
- Modify: `src/tik_manager5/workflows/__init__.py` (export `LeftOut`)
- Modify: `src/tik_manager5/commands/workflow.py` (dry-run plan lists left-out steps)
- Test: `tests/workflows/test_runner.py`, `tests/test_cli_workflow.py`

**Interfaces:**
- Produces:
  - `Step.off: bool = False`, declared `field(default=False, compare=False)`, never written by `Step.to_dict()`. It is a run-time mark like `run_settings`: "switched off for this publish".
  - `LeftOut` (frozen dataclass in `bind.py`): `step: Step`, `reason: str` (`"unavailable"` or `"off"`), `info: PluginInfo | None` (None when the plugin is not loaded), `produces: tuple[str, ...] | None` (the step's `produces`, else the plugin's when loaded, else `None` for "not known").
  - `BoundWorkflow.left_out: tuple[LeftOut, ...] = ()`. `BoundWorkflow.steps` holds only the steps that run. `BoundWorkflow.ancestors` still covers every step id of the workflow.
  - `check_workflow`: a step whose plugin is not in the registry gives `Problem("unknown_plugin", <same message as today>, step.id, "warning")`. `ambiguous_plugin` stays an error.
  - `StepResult.state` gains `"unavailable"`. A left-out step's result: `state="unavailable"`, `message="Not available in <dcc>."` or `state="skipped"`, `message="Switched off for this publish."`.
  - `WorkflowRunResult.provenance()["steps"]` lists every step of the workflow in run order; a left-out entry is `{"id", "plugin", "kind", "state"}` plus the plugin identity when `info` is known.

- [ ] **Step 1: Write the failing tests** in `tests/workflows/test_runner.py`

```python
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
    result = runner.run_workflow(workflow, output_dir=tmp_path)
    states = {r.step: (r.state, r.message) for r in result.steps}
    assert states["houdini_only"] == ("unavailable", "Not available in maya.")
    assert states["after_missing"][0] == "ok"  # Review Focus 2: order-only child still runs
    assert CALLS == ["ngons", "source", "alembic"]
    recorded = {s["id"]: s["state"] for s in result.provenance()["steps"]}
    assert recorded == {
        "ngons": "ok",
        "houdini_only": "unavailable",
        "source": "ok",
        "after_missing": "ok",
    }


def test_a_step_marked_off_is_left_out_as_skipped(tmp_path):
    workflow = Workflow(
        name="w",
        steps=(
            Step(id="source", plugin="source", kind="extractor"),
            Step(id="alembic", plugin="alembic", kind="extractor", off=True),
        ),
    )
    runner = WorkflowRunner(registry(Source, Alembic), dcc="maya")
    result = runner.run_workflow(workflow, output_dir=tmp_path)
    states = {r.step: (r.state, r.message) for r in result.steps}
    assert states["alembic"] == ("skipped", "Switched off for this publish.")
    assert CALLS == ["source"]
    assert "off" not in workflow.steps[1].to_dict()
```

Use the file's existing registry helper (it builds a `PluginRegistry` from plugin classes); if it has another name, use that name.

- [ ] **Step 2: Run them and see them fail**

Run: `pytest tests/workflows/test_runner.py -q -k "left_out"`
Expected: FAIL (`Step` has no `off`; `bind` raises `WorkflowError`).

- [ ] **Step 3: Implement**

`bind_workflow` puts a step in `left_out` when `step.off` is true (reason `"off"`, `info` resolved when it can be) or when `_resolve` finds no plugin (reason `"unavailable"`); it still raises for any error-severity problem. `run_workflow` writes each left-out step's `StepResult` into `by_id` and `result.steps` before the loop, and tells `progress` about it once. `provenance` walks `workflow.order()` and takes left-out entries from `left_out`. `plan` returns the left-out steps too, marked as not running, and `tik workflow run --dry-run` prints them as `not available in <dcc>`.

- [ ] **Step 4: Update the tests that asserted the old error**

Run: `pytest tests/workflows tests/test_cli_workflow.py tests/sidecar -q`
Any test that expected `unknown_plugin` to stop a bind or to make `tik workflow check --dcc` exit non-zero now expects a warning and exit code 0. Change only those assertions.

- [ ] **Step 5: Run and commit**

Run: `pytest tests/workflows tests/test_cli_workflow.py tests/sidecar tests/bridge/test_session.py -q` then `ruff check . && ruff format --check .`
Expected: PASS.

```bash
git add src/tik_manager5/workflows src/tik_manager5/commands/workflow.py tests/workflows tests/test_cli_workflow.py tests/sidecar
git commit -m "Workflows: a step this DCC cannot run is left out, not an error (TM5-199)"
```

---

### Task 2: A skip travels down the wire

**Files:**
- Modify: `src/tik_manager5/workflows/runner.py` (`WorkflowRunner._step`)
- Test: `tests/workflows/test_runner.py`

**Interfaces:**
- Consumes: `BoundWorkflow.left_out`, the pre-filled results in `by_id` (Task 1).
- Produces: in `_step`, where a required role is missing. The *producers* of the role are the upstream steps that declare it: a bound step with the role in `produces`, or a left-out step whose `produces` holds it or is `None`.
  - Any producer's result is `failed` or `blocked`: unchanged (`failed`, today's message).
  - Otherwise, any producer's result is `skipped` or `unavailable`: the step is `skipped` with `message = "Skipped: <label> did not run."`, where `<label>` is that producer's plugin label (the plugin name when it is not loaded). No `validation` is attached.
  - No producer at all: unchanged.

- [ ] **Step 1: Write the failing tests**

Add a validator class to the test module:

```python
class AbcCheck(Validator):
    target = "package"
    requires = ("alembic",)

    def check(self, context):
        CALLS.append("abc_check")
        return ValidationResult.ok()
```

```python
OFF = Condition("metadata", "mode", "equals", "anim")  # holds only when mode == "anim"


def _chain(alembic_step):
    return Workflow(
        name="w",
        steps=(
            Step(id="source", plugin="source", kind="extractor"),
            alembic_step,
            Step(id="abc_check", plugin="abc_check", kind="validator"),
        ),
    )


@pytest.mark.parametrize(
    "alembic_step, plugins",
    [
        (
            Step(id="alembic", plugin="alembic", kind="extractor", when=OFF),
            (Source, Alembic, AbcCheck),
        ),
        (
            Step(id="alembic", plugin="alembic", kind="extractor", off=True),
            (Source, Alembic, AbcCheck),
        ),
        (Step(id="alembic", plugin="alembic", kind="extractor"), (Source, AbcCheck)),
    ],
    ids=["condition", "switched_off", "not_in_this_dcc"],
)
def test_a_step_is_skipped_when_the_file_it_needs_was_skipped(tmp_path, alembic_step, plugins):
    runner = WorkflowRunner(registry(*plugins), dcc="maya")
    result = runner.run_workflow(_chain(alembic_step), output_dir=tmp_path)
    check = next(r for r in result.steps if r.step == "abc_check")
    assert check.state == "skipped"
    assert check.message in ("Skipped: Alembic did not run.", "Skipped: alembic did not run.")
    assert "abc_check" not in CALLS
    assert result.ok


def test_a_step_still_fails_when_the_file_it_needs_failed(tmp_path):
    STATE["alembic_fail"] = True
    runner = WorkflowRunner(registry(Source, Alembic, AbcCheck), dcc="maya")
    step = Step(id="alembic", plugin="alembic", kind="extractor")
    result = runner.run_workflow(_chain(step), output_dir=tmp_path)
    check = next(r for r in result.steps if r.step == "abc_check")
    assert check.state == "failed"
    assert "which no earlier step wrote in this run" in check.message
```

Build `OFF` with the module's real `Condition` constructor (check its field names in `model.py`). Also add one test that a skip passes through two steps (A skipped, B needs A's role, C needs B's role: B and C both `skipped`), and one that a package validator with no `requires` still runs when an extractor before it was skipped.

- [ ] **Step 2: Run them and see them fail**

Run: `pytest tests/workflows/test_runner.py -q -k "skipped_when or still_fails"`
Expected: the three skip cases FAIL with `state == "failed"`.

- [ ] **Step 3: Implement the rule in `_step`**

- [ ] **Step 4: Update the tests that asserted the old failure**

Decision 0006's example test (a step whose producer was skipped by a condition fails) now expects `skipped`. Change only that assertion.

- [ ] **Step 5: Run and commit**

Run: `pytest tests/workflows tests/bridge -q` then ruff.

```bash
git add src/tik_manager5/workflows/runner.py tests/workflows/test_runner.py
git commit -m "Workflows: a skip travels down to the steps that need the missing file (TM5-199)"
```

---

### Task 3: A workflow file keeps the scene fallback

**Files:**
- Modify: `src/tik_manager5/workflows/bind.py`, `src/tik_manager5/workflows/__init__.py`
- Modify: `bridge/tik_bridge/session.py` (`Session._workflow_for`)
- Test: `tests/workflows/test_category_workflow.py`, `tests/bridge/test_session.py`

**Interfaces:**
- Produces: `with_scene_fallback(workflow: Workflow, registry: PluginRegistry, dcc: str | None) -> tuple[Workflow, list[str]]` in `bind.py`.
  - Returns the workflow unchanged and `[]` when it is built-in, lists no extractor step, or at least one of its extractor steps has its plugin loaded for `dcc`. A step without `kind` counts as an extractor when a loaded extractor has its name (`_is_extractor`).
  - Otherwise it appends one step: the first of `SCENE_EXTRACTORS` loaded for `dcc`, `kind="extractor"`, id from `step_id_for`, `after` = the union of the parents (`workflow.edges()`) of the extractor steps that are not loaded, in list order. The note is `"None of this workflow's extracts is available in <dcc>: the scene file is published."`.
  - When no scene extractor is loaded either, the workflow is returned unchanged and the note is `[]`.
- Consumes: called in `Session._workflow_for` for a workflow file, before `with_hooks`; its notes go to `out`.

- [ ] **Step 1: Write the failing tests** in `tests/workflows/test_category_workflow.py`

```python
def test_a_workflow_file_publishes_the_scene_when_none_of_its_extracts_is_here():
    workflow = Workflow(
        name="look",
        steps=(
            Step(id="ngons", plugin="ngons", kind="validator"),
            Step(id="archive", plugin="archive", kind="extractor"),
            Step(id="texture_bundle", plugin="texture_bundle", kind="extractor", after=("ngons",)),
        ),
    )
    reg = registry_with("ngons", "source")  # this module's helper for a registry of named fakes
    out, notes = with_scene_fallback(workflow, reg, "houdini")
    assert [(s.id, s.kind, s.after) for s in out.steps[-1:]] == [
        ("source", "extractor", ("ngons",))
    ]
    assert notes == [
        "None of this workflow's extracts is available in houdini: the scene file is published."
    ]


def test_no_fallback_when_one_extract_is_here_or_no_scene_extractor_is(): ...  # same workflow: with "archive" loaded -> unchanged, []; with only "ngons" loaded -> unchanged, []
```

Write the second test out in full with the two assertions its comment names. Use whatever helper the module already has for a registry of fake plugins.

- [ ] **Step 2: Run and see them fail** (`ImportError: with_scene_fallback`).

- [ ] **Step 3: Implement `with_scene_fallback`, export it, call it in `_workflow_for`**

- [ ] **Step 4: Bridge test** in `tests/bridge/test_session.py`, next to the existing workflow-file tests (around the `library_for(engine)` uses): a selected workflow whose only extractor is not loaded publishes the scene, and the result's details hold the note. A second test for Review Focus 3: with no scene extractor loaded either, `publish` returns not-ok with the message `"Nothing to publish: no step of the workflow wrote files."`.

- [ ] **Step 5: Run and commit**

Run: `pytest tests/workflows tests/bridge/test_session.py -q` then ruff.

```bash
git commit -am "Workflows: a workflow file publishes the scene when none of its extracts is here (TM5-199)"
```

---

### Task 4: The publish window and the artist's choices follow the workflow

**Files:**
- Modify: `bridge/tik_bridge/session.py` (`validator_names`, `validate`, `publish_plan`, `_tailored`, new `_selected_file`)
- Test: `tests/bridge/test_session.py`, `tests/bridge/test_checks.py`

**Interfaces:**
- Produces:
  - `Session._selected_file(ctx) -> Workflow | None`: the workflow file a publish of `ctx` runs (the one `self._publish_options["workflow"]` names when it is set and not `default`, else the one the `publish_workflow` metadata selects); `None` when the publish uses the category lists or the built-in default. `_workflow_for` uses it, so both always agree.
  - `validator_names(ctx)`: with a selected file, the plugin names of its steps that are scene validators, in run order (`Workflow.order()`), each once. A step whose plugin is not loaded here is listed too when its `kind` is `"validator"`, so the window shows it as unavailable, as it does for a category.
  - `validate(plugin)`: with a selected file, a validator runs with its step's `settings`, not the category's.
  - `publish_plan`: every extract entry gains `"step": <step id>`. The category's per-plugin settings are applied only when `workflow.builtin`.
  - `_tailored(workflow, runner, options, out, overrides=None)` for a workflow file: a step is addressed by its id or its plugin name (a plugin name means every step of that plugin). A switched-off extractor step that is `optional` becomes `dataclasses.replace(step, off=True)`; one that is not optional stays and `out` gets `"<plugin> cannot be switched off; it ran."`. `options["settings"]` become `run_settings` on the matching steps. `overrides` are ignored. When every extractor step ends up off it raises `ValueError("Every extract is switched off; switch one on to publish.")`. Built-in workflows keep today's behaviour exactly.

- [ ] **Step 1: Write the failing tests** in `tests/bridge/test_session.py`, using the fixture the existing workflow-file tests use. One test per bullet above, with these assertions:

```python
plan = session.publish_plan()
assert [v["name"] for v in plan["validations"]] == ["strict", "ngons"]  # the file's order
assert [(e["plugin"], e["step"]) for e in plan["extracts"]] == [
    ("source", "source"),
    ("alembic", "abc"),
]
```

```python
    result = session.publish(notes="n", skip=["abc"])  # the step id of an optional extract
    steps = {s["id"]: s["state"] for s in published(result)["workflow"]["steps"]}
    assert steps["abc"] == "skipped" and steps["abc_check"] == "skipped"
```

```python
    result = session.publish(notes="n", settings={"alembic": {"sub_steps": 4}})
    recorded = next(s for s in published(result)["workflow"]["steps"] if s["id"] == "abc")
    assert recorded["settings"]["sub_steps"] == {"value": 4, "source": "artist"}
```

```python
    result = session.publish(notes="n", skip=["source", "abc"])  # Review Focus 4
    assert not result.ok
    assert "Every extract is switched off; switch one on to publish." in result.message
```

Read the key the plan uses for a check's name (`check_entry`) and the exact shape of a recorded setting before writing the assertions, and match them; `published(result)` stands for however the neighbouring tests read the publish version's body.

- [ ] **Step 2: Run and see them fail**

Run: `pytest tests/bridge/test_session.py -q -k "workflow"`

- [ ] **Step 3: Implement**

- [ ] **Step 4: Run and commit**

Run: `pytest tests/bridge -q` then ruff.

```bash
git commit -am "Bridge: the publish window and the artist's choices follow the selected workflow (TM5-199)"
```

---

### Task 5: The publish gate follows the selected workflow

**Files:**
- Modify: `src/tik_manager5/engine/__init__.py` (`required_validations`, `_required`)
- Modify: `src/tik_manager5/engine/gates.py` (`check_validations`)
- Modify: `src/tik_manager5/engine/publishing.py`, `src/tik_manager5/engine/works.py` (pass the source through)
- Modify: `bridge/tik_bridge/session.py` (`_workflow_validations`)
- Test: `tests/engine/` (the file that tests `check_validations`), `tests/bridge/test_session.py`

**Interfaces:**
- Produces:
  - `Engine.required_validations(work_version_id) -> list[str]`: when the `publish_workflow` metadata selects a workflow file for the work version's category and that file reads without errors, the plugin names of its steps whose `kind == "validator"`, each once, in list order. Otherwise the category's `validations`, as today. It never raises because of the workflow: a missing or broken file gives the category's list (Review Focus 5). The workflow named for one run (`tik publish --workflow`) is never consulted.
  - `Engine.required_source(work_version_id) -> str`: `"publish workflow"` or `"category"`, matching the list above.
  - `check_validations(validations, required=(), source="category")`: the two messages become `f"{name} is required by the {source} and did not run"`.
  - `_workflow_validations`: one entry per validator plugin; when several steps run the same plugin, the entry is the one with the worst state in the order `failed`, `not_run`, `warning`, `ok`, `skipped`, `unavailable` (Review Focus 1). `unavailable` is recorded as `unavailable`, no longer folded into `not_run`.
- A step without `kind` is not held by the gate. Decision 0019 (Task 6) says so; the graph editor always writes `kind`.

- [ ] **Step 1: Write the failing tests**

Engine (use the module's project fixture; `MODEL` is a workflow with validator steps `ngons` and `strict` and an extractor):

```python
def test_required_validations_come_from_the_selected_workflow_file(project):
    engine = project.engine
    library_for(engine).write(MODEL)
    engine.set_metadata(project.task.id, "publish_workflow", {"Model": "model"})
    assert engine.required_validations(project.work_version.id) == ["ngons", "strict"]
    assert engine.required_source(project.work_version.id) == "publish workflow"


def test_a_missing_workflow_file_falls_back_to_the_categorys_list(project):
    engine = project.engine
    engine.set_metadata(project.task.id, "publish_workflow", {"Model": "gone"})
    assert engine.required_validations(project.work_version.id) == list(
        engine.category_definition(project.work_version.id).get("validations") or []
    )
    assert engine.required_source(project.work_version.id) == "category"


def test_the_gate_names_where_the_requirement_comes_from():
    with pytest.raises(PublishGateError) as raised:
        check_validations([], ["ngons"], source="publish workflow")
    assert raised.value.problems == ["ngons is required by the publish workflow and did not run"]
```

Bridge:

```python
def test_removing_a_check_in_the_workflow_does_not_refuse_the_publish(...):
    # the category lists ngons and strict; the selected file has only ngons
    assert session.publish(notes="n").ok


def test_naming_another_workflow_for_one_run_cannot_drop_a_required_check(...):
    # the selected file has ngons and strict; --workflow slim has only ngons
    result = session.publish(notes="n", workflow="slim")
    assert not result.ok
    assert "strict is required by the publish workflow and did not run" in result.message


def test_two_steps_of_one_validator_record_the_worst_result(...):
    # steps ngons_a (passes) and ngons_b (fails, ignored with a reason) run plugin ngons
    entries = [v for v in published(result)["validations"] if v["plugin"] == "ngons"]
    assert len(entries) == 1 and entries[0]["state"] == "failed"
```

Read how `PublishGateError` exposes its problems before writing the third assertion, and fill in the fixtures the way the neighbouring tests do.

- [ ] **Step 2: Run and see them fail**

- [ ] **Step 3: Implement**

`required_validations` uses `library_for(self).select(metadata, category_label)` and `library.read(name)`; it treats a `WorkflowError`, a `None` workflow or any error-severity problem as "no file". The metadata is the one the category sees (`self.metadata(category_id).values`).

- [ ] **Step 4: Run and commit**

Run: `pytest tests/engine tests/bridge tests/workflows tests/inbox -q` then ruff.

```bash
git commit -am "Publish gate: the required checks are the selected workflow's (TM5-199)"
```

---

### Task 6: A converted category publishes exactly like the category, and the record of why

**Files:**
- Create: `src/tik_manager5/workflows/convert.py`
- Modify: `src/tik_manager5/workflows/__init__.py`
- Create: `tests/workflows/test_convert.py`
- Create: `docs/decisions/0019-publish-graph.md`
- Modify: `docs/source/developers_guide/workflows.md`, and `docs/decisions/0006-publish-workflows.md` (one line under Status: "Amended by 0019.")

**Interfaces:**
- Produces: `workflow_from_category(name: str, label: str, definition: Mapping[str, Any], plugins: Iterable[Mapping[str, Any]]) -> Workflow` in `convert.py`, exported from `tik_manager5.workflows`.
  - `plugins` are entries with `kind` (`"validator"` or `"extractor"`), `name`, `target` (`"scene"` or `"package"`, validators only) and `enabled_by_default` (validators only); they describe every DCC at once. This is the shape the hub's catalog will pass in stage 2.
  - Steps, as a plain chain with no `after`, every one with an explicit `kind` and an id from `step_id_for`: the category's `validations` that are scene validators, in its order; its `extracts`, in its order; the package validators it lists, in its order; then every other package validator that is on by default, in `plugins` order. A name the definition lists that `plugins` does not know is kept (as a validator in `validations`, an extractor in `extracts`), so a plugin missing from the catalog is not silently dropped.
  - `settings` on a step are the definition's `settings[<plugin>]`.
  - A definition that lists neither `validations` nor `extracts` ("Run every plugin"): every scene validator on by default, every extractor, every package validator on by default, in `plugins` order.
  - The result has `name=name`, `label=label`, `dcc="*"`, `version=1`, `builtin=False`, and passes `check_structure`.

- [ ] **Step 1: Write the failing tests** in `tests/workflows/test_convert.py`

A unit test for each bullet above (assert the list of `(id, plugin, kind)` and the settings), then the comparison the spec asks for:

```python
@pytest.mark.parametrize("dcc", ["maya", "houdini", "nuke"])
def test_a_converted_category_publishes_like_the_category(tmp_path, dcc):
    # REGISTRIES[dcc]: maya has every plugin the definition lists; houdini lacks one
    # validator and one extract; nuke has none of its extracts, only "source".
    registry = REGISTRIES[dcc]()
    runner = WorkflowRunner(registry, dcc=dcc)
    by_category = category_workflow(registry, dcc, "Model", DEFINITION)
    by_file, _notes = with_scene_fallback(
        workflow_from_category("model", "Model", DEFINITION, CATALOG), registry, dcc
    )
    first = run_and_record(runner, by_category, tmp_path / "a")
    second = run_and_record(runner, by_file, tmp_path / "b")
    assert second.calls == first.calls
    assert second.elements == first.elements  # (role, file name) pairs
    assert second.ran_states == first.ran_states  # {plugin: state} for steps that ran
```

`run_and_record` clears the module's call list, runs the workflow and returns the calls, the `(role, file name)` pairs and the states of the steps that were not left out. Also run the comparison once with a failing, ignored validator and once with `stop_on_failed=True`. One more test installs a pre-publish hook and runs both through `with_hooks`: the calls differ only in where the hook's call sits (before the first extract for the category, first of all for the file).

- [ ] **Step 2: Run and see them fail** (`ImportError`).

- [ ] **Step 3: Implement `workflow_from_category`**

- [ ] **Step 4: Write decision 0019** in the format of the other decision files (title, `Status: accepted on 2026-12-23.`, Context, Decision, Consequences). It records, in plain sentences: the six changes of the spec as they were built; that hooks stay automatic and where an unlisted hook runs in a workflow file; that a step without `kind` is not held by the gate; that `unknown_plugin` is now a warning; and that decision 0006's gating rule 4 and decision 0012's gate are amended by it. Update the developers guide's workflows page with one short paragraph on the same behaviour.

- [ ] **Step 5: Run everything and commit**

Run: `ruff check . && ruff format --check . && pytest -q`
Expected: PASS, with the test count reported.

```bash
git add src/tik_manager5/workflows tests/workflows/test_convert.py docs/decisions docs/source/developers_guide/workflows.md
git commit -m "Workflows: convert a category to a workflow that publishes the same; decision 0019 (TM5-199)"
```
