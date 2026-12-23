# 0006: Publish workflows: an ordered list of plugin steps, checked before it runs

Status: accepted on 2026-10-10.
Amended by 0019.

## Context

Section 9.2 of the product document asks Phase 2 for a publish workflow runner for
pipeline TDs:

- A workflow is an ordered list of stages. Explicit "after" edges appear only where fan-out
  needs them, and each step has at most one restricted condition. "Graph on disk, list in
  the artist's head."
- Steps are the existing Python plugins. The workflow says what runs and in what order; the
  plugin's Python says how.
- Steps declare what they require and produce, and broken wiring fails before anything
  runs.
- Workflows are git-friendly JSON in the project, and a category or the project picks one.
- Every publish version records the workflow and the version of each step's plugin, so old
  publishes stay reproducible.
- A failed run resumes from the failed step and skips steps whose inputs did not change.
- Artists never see the graph.

Before this, a publish ran a fixed sequence (`tik_manager5.plugins.PublishRunner`, TM4's
`Publisher`):

1. Every scene validator enabled by default.
2. If no blocking failure remained, every extractor.
3. Every package validator.

That behaviour must not change for a project that never writes a workflow.

## Decision

**One file per workflow, in the project's metadata folder.** A workflow is
`<metadata root>/workflows/<name>.json`. The metadata root is `.tik/` by default, beside
`records/`, `claims/` and `pointers/`. The workflow name is lowercase letters, digits, `_`
and `-`, and it equals the file name. An optional `<name>.layout.json` beside it holds
whatever a graph editor wants (step positions); it is never hashed and never read by the
runner. Files are written with sorted keys, a two-space indent and a final newline
(`Workflow.dumps`), so the same workflow is always the same bytes. `tik workflow format`
rewrites a hand-edited file that way, and `check` warns when one is not.

```json
{
  "label": "Animation publish",
  "name": "anim",
  "schema_version": 1,
  "steps": [
    {"id": "ngons", "kind": "validator", "plugin": "ngons"},
    {"id": "frame_range", "plugin": "frame_range"},
    {"id": "source", "kind": "extractor", "plugin": "source"},
    {
      "id": "alembic",
      "kind": "extractor",
      "plugin": "alembic",
      "settings": {"Animation": {"sub_steps": 2}},
      "when": {"context": "category", "equals": "Animation"}
    },
    {
      "id": "abc_check",
      "plugin": "abc_check",
      "requires": ["alembic"],
      "when": {"context": "category", "equals": "Animation"}
    },
    {"after": ["frame_range"], "id": "playblast", "plugin": "playblast"}
  ],
  "version": 3
}
```

(Short arrays are kept on one line here for reading; `tik workflow format` puts every
item on its own line.)

**The list is the graph.** A step runs after the step listed before it. `after` replaces
that edge with the step ids it names. `"after": []` starts a branch of its own. Steps run
in list order, moved only as `after` demands (Kahn's algorithm, always taking the earliest
listed step that is ready). In the example, `playblast` waits for `frame_range` only, so a
failed `alembic` does not hold it back, and a farm host could run it beside the
extractors. `abc_check` carries the same condition as `alembic`: a step whose required
role was not written in the run fails, so a Model publish would otherwise fail on it.

**Step fields.** Only `id` and `plugin` are required:

| field | meaning |
|---|---|
| `id` | unique in the workflow; lowercase letters, digits, `_`, `.`, `-` |
| `plugin` | the plugin's `name` |
| `kind` | `validator` or `extractor`; needed only when both kinds have that name |
| `after` | step ids this step runs after, instead of the one before it |
| `when` | at most one condition (below) |
| `requires` | element roles this step needs, added to what the plugin declares |
| `produces` | element roles this step writes, replacing what the plugin declares |
| `settings` | plugin settings for this step, on top of the project's settings for the plugin |

Unknown keys are errors, so a typo never silently does nothing.

**Conditions are one comparison, not a language.** `when` names one source and one key,
and compares it with `equals` or `not_equals`:

- `{"metadata": "mode", "equals": "anim"}`: the resolved metadata the plugins see.
- `{"setting": "Animation.enabled", "not_equals": false}`: the step's merged plugin
  settings, with a dotted key.
- `{"context": "category", "equals": "Animation"}`: `category`, `name` (the work name) or
  `dcc`.

Values compare as JSON: `25` equals `25.0`, `true` never equals `1`, and a missing key is
`null`. A step whose condition does not hold is skipped. Lists, objects, `and`/`or` and
other operators are refused. A TD who needs more writes it in the plugin.

**Plugins declare what they require and produce.** Plugin API v1 gains three class
attributes. They are optional, and every existing plugin keeps working:

- `requires`: element roles the plugin needs from earlier steps.
- `produces`: element roles it writes. An extractor's `role` is its default.
- `uses_publish_version` (default true): whether its output depends on the publish
  version number. TM4 extractors put `v003` in file names.

No API version bump is needed: the attributes have defaults, and older engines ignore
them.

**Checked when saved, loaded and run.** `check_workflow` reports every problem, not the
first one. Without plugins (`--structure-only`, or the sidecar without a DCC) it checks
what the file says:

- duplicate step ids;
- `after` naming an unknown step or the step itself;
- cycles;
- malformed conditions;
- a step requiring a role that no step it runs after (directly or through others) can
  produce.

An upstream step whose plugin is not installed might produce the role, so it is not
reported then. With plugins it also reports:

- unknown plugins for the DCC;
- a name that is both a validator and an extractor (add `kind`);
- a workflow written for another DCC;
- two steps without conditions writing one role (a publish version holds one element per
  role; with a condition this is a warning);
- a workflow with no extractor (a warning).

A missing-input message names the step that does produce the role and says to add it to
`after`. `WorkflowLibrary.write` refuses a broken graph, and the runner refuses to start a
workflow with any error.

**Selection is metadata.** The `publish_workflow` metadata key picks the workflow. Its
value is a workflow name, or an object from category name to workflow name with `"*"` for
the rest, for example `{"Model": "model", "Rig": "rig", "*": "default"}`. Category names
match exactly, then case-insensitively. Metadata already has everything selection needs:

- TM4's inheritance (project > subprojects > task; a category, work or work version sees
  its task's);
- annotations with "latest change wins" (decision 0003), conflicts included;
- the CLI (`tik metadata`) and the hub's metadata editor.

So a show, a sequence or one task can each pick a workflow, per category, with no new
record kind. `tik workflow select` writes the key and `tik workflow which` explains the
choice.

**The default reproduces today.** When nothing selects a workflow, or it names `default`:

- A project with `default.json` uses that file.
- Otherwise the runner expands the built-in default from the installed plugins: every
  scene validator enabled by default, every extractor, then every package validator
  enabled by default, in load order, as one chain.

Run through the gating rules below, this is the same sequence as before. A test runs both
runners over passing, failing, ignored and stop-on-failed cases and compares the calls,
reports and elements. There is one deliberate difference. When one plugin name is loaded
both for the DCC and for any DCC, the default runs it once, as the DCC's own (the one
`PluginRegistry.get` picks). Before, both ran.

**Gating keeps the artist's view.** The runner applies these rules to each step, in order:

1. **Stopped.** With "stop at first failure", a failed validator stops the later
   validators of the same target (the scene, or the package), as before.
2. **Blocked.** A validation failure the artist has not ignored blocks every step after
   it, except validators of the same target. Those still run, so all scene problems show
   at once. A failed extractor blocks nothing (as before), but a step that requires its
   role fails.
3. **Condition.** A step whose `when` does not hold is skipped.
4. **Inputs.** A step whose required roles were not written in this run fails, for
   example because the extractor that writes them was skipped.
5. **Output.** The first step that writes or reads the package asks for the output folder.
   The bridge claims the publish version number only then, so a failed scene check still
   burns no number.

Extractors get only the elements they require; package validators get every element written
before them. A failure reaches the artist as the plugin's own message, with its select and
fix actions. The step id is diagnostic metadata (`StepResult.step`), and `ignore` accepts
plugin names (as the panel sends them) or step ids.

**Every publish version records its workflow.** `commit_publish(..., workflow=...)` stores
`WorkflowRunResult.provenance()` in the publish version's body and its `manifest.json`:

```text
"workflow": {
  "name": "anim", "version": 3, "hash": "sha256:9f2c…", "builtin": false,
  "steps": [
    {"id": "ngons", "kind": "validator", "plugin": "ngons", "dcc": "maya",
     "version": "2", "api_version": 1, "sha256": "41ab…", "origin": "entry_point",
     "state": "ok", "cached": true},
    ...
  ]
}
```

- `hash` is the SHA-256 of the workflow's canonical JSON, with keys sorted, no spaces and
  defaults left out.
- Each step is pinned by the plugin's declared `version` and by the SHA-256 of its source
  file. The registry already recorded both (`PluginInfo`).
- `state` says what the step did (`ok`, `warning`, `failed` ignored, `skipped`); `cached`
  says it was reused.

Publish versions written before this change, and those made without the plugin runner
(the scene-copy fallback, direct engine calls), have no `workflow` field.

**One runner, in process, with a seam for a farm.** `tik_manager5.workflows.WorkflowRunner` is a
`PublishRunner`: everything that worked before still works. It owns gating, conditions,
settings, hashing and state. It hands each step to a host (`run_step(step, plugin,
context) -> StepResult`). Phase 2 ships `InProcessHost`, which runs inside the DCC. A
host that runs each step in its own process would rebuild the plugin there from
`BoundStep.identity()` (name, kind, DCC, version, source hash) and return the same
`StepResult`. Fix and select actions exist only in process, which is where the artist is.

**Run directories make a failed publish resumable.** With a run directory, the runner
writes:

- `run.json`, a small manifest: workflow name, version and hash; DCC; host; Python
  version; platform; TM5 version; the context (category, work name, metadata); the scene
  hash; and the attempt number.
- `steps/<id>.json` after every step that ran: its inputs hash, state, message, validation
  items, and the elements it wrote (role, absolute path, path relative to the output
  folder, SHA-256, size).

A step's inputs hash covers:

- its definition;
- its plugin's identity;
- its merged settings;
- the context (DCC, category, work name, metadata);
- the scene's content hash (for steps that read the scene);
- the hashes of the elements it is given;
- the publish version number, for plugins with `uses_publish_version`.

When the hash matches a stored state that passed:

- a validator's result is reused;
- an extractor's files are copied from where they were written into the new output
  folder, after checking each one still has its hash.

Anything that cannot be pinned runs again:

- a step reading the scene when no scene hash was given;
- a plugin with no source file;
- settings that are not JSON;
- a file that changed or is gone.

The bridge keys the run directory by work version id, under the user's cache
(`TIK_RUNS_DIR`, else `%LOCALAPPDATA%\Tik\runs`, `~/Library/Caches/Tik/runs` or
`$XDG_CACHE_HOME/tik/runs`). It passes the saved scene's SHA-256, and it removes the run
directory once the publish version is committed. A failed publish releases its number
(`abandon_publish`) and leaves its folder in place. The next publish of that work version
claims a new number and reuses what still matches.

## Consequences

**Where to do it:**

- CLI: `tik workflow list|show|check|init|format|run|select|which`.
  - `init` writes a starter that is the built-in default for the installed plugins
    (`--empty` for none).
  - `run --dry-run` prints the plan with conditions evaluated. `run --output DIR` runs the
    workflow outside a publish, for plugins that need no DCC.
- Sidecar: `workflows.list`, `workflows.get`, `workflows.check` (a saved workflow, or an
  unsaved document from an editor) and `workflows.selected` only read. Since 0019
  `workflows.save`, `workflows.delete` and `workflows.select` write, and `workflows.preview`,
  `workflows.from_category` and `workflows.users` serve the graph editor. A
  `WorkflowError` is code -32018 with `data.problems`. Running stays in the DCC, which
  holds the scene.
- Bridge: `Session.publish` runs the selected workflow. A `PublishRunner` passed in is
  run as a workflow runner. A duck-typed runner keeps the old validate/extract flow.
- Hub: a read-only Publish Workflows view (Project Settings, and **Publish Workflow…** on
  every tree row): each workflow's steps in plain words with `workflows.check`'s problems,
  which workflow an item's publishes use (`workflows.selected`), and changing or resetting
  that choice through `metadata.set` / `metadata.unset` (a category's choice is written into
  its task's `publish_workflow` object, keeping the other categories'). A publish version
  shows the workflow it recorded. The layout file is there for a graph view later.

**Choices made where the spec forks:**

- Step `kind` is optional (inferred unless ambiguous), so a hand-written workflow stays
  short.
- `produces` on a step replaces the plugin's declaration rather than adding to it, so a
  TD can rename an extractor's role for one workflow. `requires` adds.
- Conditions read three sources. `setting` means the step's own merged plugin settings,
  not a global settings bag; project-wide switches belong in metadata.
- Selection is by category name, through metadata, rather than per category record. TM4
  categories are names, and a studio wants "every Model publish" in one place.
- Validator results and extractor files are reused across attempts. Validators that read
  the scene are reused only with a scene hash, and extractors only when their inputs,
  including the publish version number when they use it, are unchanged. TM4-adapted
  extractors use it, so they always run again under a new number.
- No new plugin kind. A notify or "action" step can come later as a third kind without
  changing the file format, since `kind` is already a field.

**What can follow on the same seam:**

- A subprocess or farm host.
- A hub graph editor (the layout file).
- An action kind.
- Running steps of independent branches in parallel. The graph already says which steps
  are independent; the in-process host runs them one at a time.
