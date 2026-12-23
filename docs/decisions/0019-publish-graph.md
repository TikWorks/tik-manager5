# 0019: A workflow file publishes like the category it came from

Status: accepted on 2026-12-23. Amends decision 0006 (gating rule 4, and `unknown_plugin` as an
error) and decision 0012 (point 3, what the publish gate requires).

## Context

The publish graph (TM5-199, `docs/design/publish-graph.md`) lets a pipeline TD turn a category's
validations and extracts into a workflow file and edit it as a graph. That is only safe when the
file publishes as the category did. It did not:

- The publish window and Validate showed the category's checks, not the workflow's.
- The artist's choices, an optional extract switched off or a setting for one publish, were ignored.
- One plugin that the running DCC does not have stopped the whole publish.
- A step after a skipped step failed.
- A DCC with none of the workflow's extracts published nothing. A category publishes the scene there.
- The publish gate asked for the category's validators, also for one the TD had taken out.

## Decision

The workflow file format does not change. A project with no workflow file publishes as before.

1. **The window follows the workflow.** The publish window, Validate and the checks after a save use
   the selected workflow file's validator and extract steps, in its order.
2. **The artist's choices apply.** An optional extract can be switched off, and settings can be
   changed for one publish. A choice names a step by its id, or every step of a plugin by the
   plugin's name. A step switched off is recorded as `skipped`.
3. **A step this DCC cannot run is left out.** When its plugin is not loaded in the running DCC, the
   step does not run and is recorded as `unavailable`. Steps that only run after it still run.
   `unknown_plugin` is now a warning, in `tik workflow check` too. The inbox stays strict: a step the
   studio cannot run still quarantines a submission.
4. **A skip travels down the wire.** This replaces gating rule 4 of decision 0006. A step that needs
   a role nobody wrote is `skipped`, with "Skipped: USD did not run.", when a skipped or unavailable
   step explains every missing role. When a step that writes the role failed or was blocked, it fails
   as before.
5. **The scene is the fallback.** When no extract step of a workflow file runs in the running DCC,
   because none of the ones it lists is loaded or because it lists none, the scene file is published
   (`source`, else `scene`). Steps that ran after a missing extract also wait for the scene step, so
   a package validator sees the scene file. In a file that lists no extract, the scene step runs
   after everything but the package validators, and every package validator waits for it.
6. **The gate requires the workflow's checks.** When the `publish_workflow` metadata selects a
   workflow file, its steps with `kind` `validator` are required instead of the category's
   `validations`. `skipped` and `unavailable` count as results, as they do for a category. When two
   steps run one validator, the publish version records the worse result. The requirement comes from
   the metadata only, never from a workflow named for one run (`tik publish --workflow`).
   Publish Snapshot and Direct Publish run the selected file's validator steps too. A check that
   needs a DCC is recorded as `unavailable`.

**Converting a category.** `tik_manager5.workflows.workflow_from_category` writes a category's lists
as a workflow, for every DCC at once: its scene validators, its extracts, the package validators it
lists, then the other package validators that are on by default, with the category's settings on the
steps. A category that lists nothing becomes every plugin that is on by default. A listed plugin
that the catalog does not know is kept. A test publishes a category and its converted workflow with
three DCCs' plugins and compares the calls, the results and the files.

**Hooks stay automatic.** A pre-publish hook that a workflow does not list still runs in every
publish, and the conversion does not write hooks into the file. Only its place differs. In a workflow
file it runs at the very start or the very end. In a category it runs just before the first extract
or just after the last one.

## Consequences

- A step without `kind` is not held by the gate. When its plugin is not loaded in the running DCC, it
  does not count as an extract for the scene fallback either. The graph editor always writes `kind`.
  A file written by hand should too.
- A misspelled plugin name no longer stops a publish. It is a warning, and the step is recorded as
  `unavailable`.
- A workflow named for one run cannot leave a required validator out. If it lists the same validator
  under a condition that does not hold, the result is `skipped`, and the gate accepts that.
- On Publish Snapshot and Direct Publish nothing is extracted, so a workflow file's check of the
  published files is recorded as `skipped`.
- When the selected file is missing or broken, the gate falls back to the category's list.
- The conversion writes the package validators that are on by default as steps, so the gate requires
  them. For the category it requires only the validators the category lists.
- One kind of publish differs once a category is converted. In a DCC with neither the listed
  extracts nor a scene extractor, a category runs every extract that is loaded. A workflow file never
  runs an extract it does not list, so it writes no files there.
