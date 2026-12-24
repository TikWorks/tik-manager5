# Publish Graph API and Model Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Everything the hub's publish graph editor (TM5-199) needs below the window: the sidecar methods that save, delete, convert, preview and select a workflow, and a Qt-free graph model that turns a workflow document into nodes, rows and wires and back.

**Architecture:** Stage 2 of the publish graph design. The engine gains one read-only function, a static preview of what a workflow does in one DCC. The sidecar's `workflows.*` methods stop being read-only: they write through `WorkflowLibrary`, guarded by `manage_settings`. The graph model lives in the hub as plain Python (no Qt import), works on the JSON the sidecar returns, and owns the rules for how a graph is written back to a file. The canvas, the editor window, the category window's button and the settings page come in the next plan and only call what this plan builds.

**Tech Stack:** Python 3.9 syntax, standard library only (engine, sidecar). The hub model is plain Python too. pytest; ruff.

**Spec:** `docs/design/publish-graph.md`, sections "The graph", "Where it lives" and "Pieces to build". As built so far: `docs/decisions/0019-publish-graph.md`.

## Global Constraints

- `src/tik_manager5`: Python 3.9 syntax, standard library only, no Qt or DCC imports. No `zip(strict=)`, no `match`.
- `hub/tik_manager5_hub/graph/`: no `PySide6` import anywhere in the package. A test asserts it.
- The workflow file format stays at `schema_version` 1. The editor writes nothing the engine does not already read.
- Every sidecar change is additive: no existing method loses a field or changes a default. `plugins.catalog` called as today returns what it returns today plus new keys on each entry.
- Records are write-once. Workflow files are plain files, not records: they are written through `WorkflowLibrary` only.
- A hand-written workflow opened and saved without an edit is not rewritten: no write, no version change.
- TM4's terms exactly: project, subproject, task, category, work, work version, publish, publish version.
- Placeholder names in tests and docs are universal ones only (John Smith, Jane Doe).
- The generated reference pages follow the code: after changing a sidecar method run `python tools/gen_reference.py` and `python -m pytest tests/test_docs.py -q`. Describe each new method in `docs/source/developers_guide/sidecar_protocol.md` beside the other `workflows.*` methods.
- Before each commit: `ruff check .`, `ruff format --check .`, and the tests named in the task. Before the last commit of a task that touches `src/`: `python -m pytest -q`. Hub tests run with `QT_QPA_PLATFORM=offscreen python -m pytest hub/pytests/<file> -q`.
- Commit subjects end with `(TM5-199)`; messages end with the two attribution lines this repository's sessions use.

## Review Focus

1. Two people save the same workflow: the second save, sent with the hash it opened, is refused with the file's current hash and nothing is written. (Task 3)
2. A workflow name that is not a valid file name (`../x`, `Model`, empty) reaches `workflows.save`, `workflows.delete` and `workflows.select`: each answers `InvalidParams` and touches no file. (Tasks 3, 4)
3. A hand-written file where a later step waits for a scene validator that is not the last one of the leading run: it opens, shows that validator as an ordinary node, and saves back to the same steps and edges. (Task 5)
4. A step whose plugin the catalog does not know (misspelled, or a studio plugin that failed to load): it opens as a node marked unknown, keeps every field it had, and is written back unchanged. (Task 5)
5. Removing the last row of the scene checks box while nodes are wired from the box: the nodes are wired from the new last row, or become roots when the box is empty, and the written file has no `after` that names a removed step. (Task 6)

---

### Task 1: The catalog knows actions, targets and roles

**Files:**
- Modify: `src/tik_manager5/sidecar/plugins.py` (`plugins.catalog`)
- Modify: `docs/source/developers_guide/sidecar_protocol.md`, generated `sidecar_methods.md`
- Test: `tests/sidecar/test_plugins.py`

**Interfaces:**
- Produces: `plugins.catalog` gains the parameter `actions: boolean` (default `false`). Every entry gains:
  - `target`: `"scene"` or `"package"` for a validator, `""` otherwise (as `tik_manager5.workflows.bind._plugin_target`).
  - `enabled_by_default`: bool, the plugin's `enabled_by_default` (true when the plugin has none).
  - `requires`: list of the roles the plugin's `requires` names.
  - `produces`: list, `tik_manager5.workflows.plugin_produces(info)`.
  With `actions: true` the result also holds one entry per hook plugin, `kind: "action"`, with `stage` (`"before_extract"` or `"after_extract"`) and `automatic: bool` (true when `with_hooks` would add it: it subscribes to `("publish_version", "publish")` and overrides `Hook.pre`). Sorted after validators and extractors, by label.
- Produces: `catalog_plugins(api, handle, *, dccs=None, entry_points=True, actions=False) -> dict` in the same module: the function `plugins.catalog` now calls, for other sidecar modules.

- [ ] **Step 1: Write the failing tests** in `tests/sidecar/test_plugins.py`, modelled on the existing catalog tests there:
  - `test_catalog_entries_carry_target_default_and_roles`: a project plugin folder with a package validator (`target = "package"`, `enabled_by_default = False`, `requires = ("usd",)`) and an extractor with `role = "usd"`. Assert the validator's entry has `target == "package"`, `enabled_by_default is False`, `requires == ["usd"]`, `produces == []`; the extractor's has `target == ""`, `produces == ["usd"]`.
  - `test_catalog_without_actions_lists_no_hooks`: a folder with a pre-publish hook; `plugins.catalog` as called today has no entry with `kind == "action"` and every old key is still there.
  - `test_catalog_with_actions_lists_hooks`: `actions=True` returns the hook with `kind == "action"`, its `stage`, `automatic is True`; a hook that does not override `pre` has `automatic is False`.
- [ ] **Step 2: Run them, expect failures** (`KeyError: 'target'`, no action entry).
- [ ] **Step 3: Implement.** Move the body of `_plugins_catalog` into `catalog_plugins`; add the keys and the `actions` branch.
- [ ] **Step 4: Run** `python -m pytest tests/sidecar/test_plugins.py -q`, expect PASS. Run `QT_QPA_PLATFORM=offscreen python -m pytest hub/pytests/test_hub_settings.py -q` (the category window reads this catalog), expect PASS.
- [ ] **Step 5: Docs and commit.** Regenerate the reference, describe the new keys in the protocol page, `python -m pytest tests/test_docs.py -q`, commit "Catalog: targets, roles and actions for the publish graph (TM5-199)".

### Task 2: What a workflow does in one DCC, without running it

**Files:**
- Create: `src/tik_manager5/workflows/preview.py`
- Modify: `src/tik_manager5/workflows/__init__.py` (export)
- Test: `tests/workflows/test_preview.py`

**Interfaces:**
- Consumes: `bind_workflow`, `with_scene_fallback`, `with_hooks`, `BoundWorkflow.left_out` (`tik_manager5.workflows.bind`); the runner's skip rule in `tik_manager5.workflows.runner` (`_skipped_writer`: only a skip made on purpose travels).
- Produces:
  ```python
  @dataclass(frozen=True)
  class WorkflowPreview:
      dcc: str
      unavailable: tuple[str, ...]   # step ids whose plugin this DCC does not have
      skipped: tuple[str, ...]       # step ids a skip reaches down the wires, in run order
      fallback: str                  # the scene extractor published instead ("source"/"scene"), else ""
      added: tuple[dict[str, str], ...]  # hooks added: {"plugin", "label", "stage"}
      notes: tuple[str, ...]         # the notes with_scene_fallback returned
      def to_dict(self) -> dict[str, Any]: ...

  def preview_workflow(workflow: Workflow, registry: PluginRegistry, dcc: str) -> WorkflowPreview
  ```
  Static: conditions are not evaluated (a step with `when` counts as running). `skipped` is every step that needs a role (its plugin's `requires` plus the step's own) whose every upstream writer is in `unavailable` or already in `skipped`, applied until nothing changes, by the same rule the runner uses. A workflow that cannot be bound for another reason (a cycle) raises `WorkflowError` as `bind_workflow` does.

- [ ] **Step 1: Write the failing tests** with a small registry of fake plugins (model them on `tests/workflows/test_runner.py`):
  - `test_a_missing_plugin_and_what_needs_its_file`: steps `ngons` (validator), `usd` (extractor, not registered), `usd_check` (package validator, `requires=("usd",)`), `preview` (extractor, registered, step `requires: ["usd"]`), `source` not registered. Expect `unavailable == ("usd",)`, `skipped == ("usd_check", "preview")`, `fallback == ""` (an extract of the file, `preview`, is loaded).
  - `test_order_only_children_still_run`: a step that only names the missing step in `after` is in neither list.
  - `test_the_scene_fallback_is_named`: no extract of the file is registered, `source` is: `fallback == "source"` and `notes` holds the fallback's note.
  - `test_added_hooks`: a registered pre-publish hook the file does not list appears in `added` with its `stage`; one the file lists does not.
  - `test_preview_agrees_with_a_real_run`: for the first case, run the workflow with `WorkflowRunner` and assert the steps recorded `unavailable` and `skipped` are exactly the preview's two tuples.
- [ ] **Step 2: Run, expect** `ImportError`.
- [ ] **Step 3: Implement** `preview.py`. Reuse the runner's rule by calling shared code, not a copy: if `_skipped_writer` cannot be called without a run, move its role test into a small function both use.
- [ ] **Step 4: Run** `python -m pytest tests/workflows -q`, expect PASS.
- [ ] **Step 5: Commit** "Workflows: preview what a workflow does in one DCC (TM5-199)".

### Task 3: Save and delete a workflow through the sidecar

**Files:**
- Modify: `src/tik_manager5/sidecar/workflows.py`, `src/tik_manager5/workflows/library.py`
- Modify: `docs/source/developers_guide/sidecar_protocol.md`, generated reference, module docstring of `sidecar/workflows.py` (no longer read-only)
- Test: `tests/sidecar/test_workflows.py`, `tests/workflows/test_library.py` (create if absent)

**Interfaces:**
- Produces: `WorkflowLibrary.remove(name: str) -> Path`: moves `<name>.json` and its layout into `<directory>/_deleted/` as `<name>-<first 8 of the content hash, or "broken">.json` (and `.layout.json`), replacing an older copy of the same name there, and returns the new path. `names()` never lists that folder. Raises `WorkflowError` when the file does not exist.
- Produces: `workflows.save(handle, workflow: object, layout: object|null = null, expected_hash: string|null = null, overwrite: boolean = false)` returning the same shape as `workflows.get` plus `saved: bool` and `version: int`:
  - Needs `manage_settings` on the project, checked the way a project-scope `settings.set` is checked (`tik_manager5.engine.settings`), before anything is read or written. Open-mode projects pass.
  - The document is parsed with `parse_workflow`; any error problem raises `WorkflowError` carrying the problems (the sidecar's `WORKFLOW_ERROR`).
  - No file yet: `expected_hash` must be null (else `WorkflowError` "was deleted"); written with the document's `version` (1 when missing).
  - A file exists: without `overwrite`, `expected_hash` must equal the hash of the file on disk. Null means "I thought it was new": `WorkflowError` "already exists". A different hash: `WorkflowError` whose message says the workflow was changed by someone else, with `data` holding `{"conflict": true, "hash": <disk hash>}` (follow how other sidecar errors carry `data`; if `WorkflowError` cannot, add a subclass `WorkflowConflict` and map it in `sidecar/errors.py`).
  - Compared with the file on disk ignoring `version`: identical means nothing is written and `saved` is false; different means it is written with `version = disk version + 1`, whatever version the document carried.
  - `layout` is written with `write_layout` when given and different from the stored one. A layout alone never changes `version`.
- Produces: `workflows.delete(handle, name, force: boolean = false)` returning `{"deleted": true, "moved_to": str, "users": [...]}`. Needs `manage_settings`. Refuses with `WorkflowError` naming the places when the workflow is still selected anywhere (Task 4's `workflow_users`) unless `force`. `default` can be deleted (the built-in default applies again). Until Task 4 lands, write the users lookup as a private function returning `[]` with a `# Task 4` note: Task 4 replaces it.

- [ ] **Step 1: Write the failing tests** in `tests/sidecar/test_workflows.py`:
  - `test_save_a_new_workflow`: save `ANIM.to_dict()`; `workflows.get` returns it, `saved is True`, `version == 2` (the document's), the file is canonical (`library.read` has no `not_canonical` problem).
  - `test_save_bumps_the_version_only_on_a_change`: save again with `expected_hash` and no change: `saved is False`, file mtime and version unchanged. Change a step's settings: `version == 3`.
  - `test_save_refuses_a_stale_hash`: write a different file behind the sidecar's back, save with the old hash: error code `WORKFLOW_ERROR`, `data["conflict"] is True`, `data["hash"]` is the disk hash, the file is untouched. With `overwrite=True` it is written and the version is disk + 1.
  - `test_save_refuses_an_invalid_document_and_a_bad_name`: a cycle gives `WORKFLOW_ERROR` with problems; name `../x` gives `INVALID_PARAMS`; nothing is written.
  - `test_save_needs_manage_settings`: in a project that is not open-mode, a principal without the right is refused with the access error the settings methods give (reuse the fixture `tests/sidecar/test_settings.py` uses for the same check) and no file is written.
  - `test_save_writes_the_layout_alone`: same document, new layout: `saved is False`, the layout file changed, version unchanged.
  - `test_delete_moves_the_files_aside`: after delete the name is not listed, `_deleted/anim-<hash8>.json` and its layout exist, `workflows.get` of the name is an error.
  - `tests/workflows/test_library.py::test_remove_replaces_an_older_copy` and `::test_names_ignore_the_deleted_folder`.
- [ ] **Step 2: Run, expect** "method not found" failures.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `python -m pytest tests/sidecar/test_workflows.py tests/workflows -q`, expect PASS.
- [ ] **Step 5: Docs and commit** "Sidecar: save and delete publish workflows (TM5-199)".

### Task 4: Convert a category, preview, and choose who uses a workflow

**Files:**
- Modify: `src/tik_manager5/sidecar/workflows.py`
- Modify: `src/tik_manager5/commands/workflow.py` (`run_select` calls the shared function)
- Create: `src/tik_manager5/workflows/selection.py`
- Modify: protocol page, generated reference
- Test: `tests/sidecar/test_workflows.py`, `tests/workflows/test_selection.py`, existing `tests/test_cli_workflow.py` stays green

**Interfaces:**
- Consumes: `catalog_plugins` (Task 1), `preview_workflow` (Task 2), `workflow_from_category` (`tik_manager5.workflows.convert`).
- Produces in `selection.py` (engine-side, no sidecar import):
  ```python
  def select_workflow(engine, record_id: str, name: str | None, categories: Sequence[str] = ()) -> Any
  ```
  Writes the record's `publish_workflow` metadata exactly as `tik workflow select` does today (the record must be a project, subproject or task; with categories, start from the record's own or inherited value and set those categories; without, the plain name). `name=None` removes: with categories, those keys are dropped from the mapping (an empty mapping unsets the key); without, the key is unset on the record. Returns the value now stored on the record, or None.
  ```python
  def workflow_users(engine, name: str | None = None) -> list[dict[str, Any]]
  ```
  Every place whose own `publish_workflow` metadata names a workflow: `{"record_id", "kind", "label", "path", "category", "name"}`, one entry per (record, category), `category` `"*"` for every category, sorted by path then category; filtered to `name` when given. Walks the project, subprojects and tasks.
- Produces sidecar methods:
  - `workflows.from_category(handle, category: string, definition: object|null = null)` returns `{"name": str, "workflow": <document>, "existing": str|null}`. `category` is a category name as the settings list it. `definition` null reads the stored definition (project, studio or default, as the engine resolves it). `name` is `valid_name` of the lowercased category, with `_2`, `_3` when a file of that name exists. `existing` is the workflow the project-level metadata already selects for that category, when it is a file. Read-only: needs no right.
  - `workflows.preview(handle, workflow: object|null = null, name: string|null = null, dccs: array|null = null)` returns `{"dccs": [...], "previews": {dcc: WorkflowPreview.to_dict()}, "problems": [...], "unknown": [step ids]}`: exactly one of `workflow` and `name`; registries are built per DCC the way `plugins.catalog` builds them; `problems` are the structural problems plus `check_workflow` against the union (a step is a problem only when no DCC has its plugin); `unknown` lists those steps.
  - `workflows.select(handle, record_id, name: string|null, categories: array|null = null)` returns `{"value": ..., "users": workflow_users(engine)}`. The metadata write keeps the right metadata already needs. A name that is not `default` and has no file is `WorkflowError`.
  - `workflows.users(handle, name: string|null = null)` returns `{"users": [...]}`.
  - `workflows.delete` now refuses while `workflow_users(engine, name)` is not empty, unless `force`.

- [ ] **Step 1: Write the failing tests.**
  - `tests/workflows/test_selection.py`: select for every category on the project; select for `Model` on a task keeps the inherited `Rig` entry; `name=None` with a category drops only that key and unsets the key when the mapping empties; a category record is refused; `workflow_users` lists both places with path and category and filters by name.
  - `tests/sidecar/test_workflows.py`: `from_category` for a defined category returns the same steps `workflow_from_category` gives for the catalog, `name == "model"`, then `"model_2"` once `model.json` exists, and `existing` once the project selects one; `preview` of a document with a step no DCC has lists it in `unknown` and of a Maya-only step lists it under `previews["houdini"]["unavailable"]` (use plugin folders as `tests/sidecar/test_plugins.py` does); `select` then `users` round trip; `delete` refused while used, allowed with `force`.
- [ ] **Step 2: Run, expect failures.**
- [ ] **Step 3: Implement**; make `run_select` call `select_workflow` so the CLI and the hub cannot drift.
- [ ] **Step 4: Run** `python -m pytest tests/sidecar/test_workflows.py tests/workflows tests/test_cli_workflow.py -q`, expect PASS.
- [ ] **Step 5: Docs and commit** "Sidecar: convert a category, preview and select a workflow (TM5-199)".

### Task 5: The graph model reads a workflow

**Files:**
- Create: `hub/tik_manager5_hub/graph/__init__.py`, `hub/tik_manager5_hub/graph/model.py`, `hub/tik_manager5_hub/graph/layout.py`
- Test: `hub/pytests/test_graph_model.py` (plain Python, no `qtbot`)

**Interfaces:**
- Consumes: a workflow document (the `workflow` object of `workflows.get`), a layout (`{"positions": {id: [x, y]}}` or None), the catalog's `plugins` list with Task 1's keys. May import `tik_manager5.workflows` (`parse_workflow`, `Workflow.edges`, `order`, `ancestors`, `step_id_for`).
- Produces:
  ```python
  BOX = "@scene_checks"  # the id wires use for the scene checks box


  @dataclass
  class Node:
      id: str
      plugin: str
      kind: str  # "validator" | "extractor" | "action"
      label: str
      target: str  # "scene" | "package" | ""
      row: bool  # a row of the scene checks box
      inputs: tuple[str, ...]  # named roles it needs: plugin requires + needs
      needs: tuple[str, ...]  # the step's own `requires`
      outputs: tuple[str, ...]  # roles it writes
      takes_files: bool  # a package validator's unnamed "files" input
      condition: dict | None  # the step's `when`, as stored
      settings: dict
      dccs: tuple[str, ...]
      known: bool  # from the catalog; False when it has no entry
      pos: tuple[float, float]
      extra: dict  # every key of the step the model does not edit


  @dataclass(frozen=True)
  class Wire:
      source: str
      target: str  # node ids; source may be BOX
      role: str  # "" for an order wire
      direct: bool  # the source is a parent in the file


  class Graph:
      @classmethod
      def from_document(
          cls, document: Mapping, layout: Mapping | None, catalog: Sequence[Mapping]
      ) -> Graph: ...

      name: str
      label: str
      description: str
      version: int
      dcc: str
      nodes: list[Node]  # every step, file order
      rows: list[Node]  # the scene checks box, row order

      def node(self, node_id: str) -> Node: ...
      def parents(self, node_id: str) -> tuple[str, ...]: ...  # BOX stands for the box
      def wires(self) -> list[Wire]: ...
      def missing_inputs(
          self,
      ) -> dict[str, tuple[str, ...]]: ...  # node id -> roles nobody upstream writes
      def to_document(self) -> dict: ...
      def to_layout(self) -> dict: ...
  ```
  Rules, each with a test:
  - **The box.** Rows are the longest leading run of steps that are scene validators (kind `validator`; target `scene` from the catalog, or unknown plugin with kind `validator`) each following the one before it (`after` missing, or naming exactly the previous step; the first has none), shortened until no step outside the run names a row other than the run's last. A step outside that waits for the last row has `BOX` as that parent.
  - **Wires.** For each named input of a node, a file wire from the nearest upstream node that writes the role (nearest: the last in run order among its ancestors), `direct` when that node is a parent. Every parent not covered by a direct file wire is an order wire. Parents of a `takes_files` node are order wires.
  - **Reading and writing back.** `Graph.from_document(d, ...).to_document()` equals `d` for a canonical document: same steps, same order, every `after` as it was written (explicit or missing), unknown keys kept. `to_layout()` returns the positions given, and automatic ones for nodes without (`layout.py`: left to right by depth, rows not positioned, the box at the origin; deterministic).
  - The model raises `ValueError` with the problems' text for a document `parse_workflow` rejects.

- [ ] **Step 1: Write the failing tests** in `hub/pytests/test_graph_model.py`:
  - `test_no_qt_in_the_graph_package`: every `.py` under `hub/tik_manager5_hub/graph` has no `PySide6` in its source.
  - `test_a_converted_category_opens_as_a_box_and_nodes`: document from `workflow_from_category("model", "Model", {"validations": ["ngons", "names"], "extracts": ["usd", "alembic"]}, catalog)` with a catalog where `usd_check` is a default-on package validator requiring `usd`: rows are `ngons, names`; `usd` has parent `BOX`; wires hold an order wire `BOX -> usd`, an order wire `usd -> alembic`, a file wire `usd -> usd_check` with `role == "usd"` and `direct is False`, and an order wire `alembic -> usd_check`.
  - `test_round_trip_of_every_example`: `docs/examples/workflows/*.json` and three documents built in the test (a plain chain with no `after`; branches with explicit `after: []`; a step with `when`, `requires`, `produces`, `description` and an unknown key) each satisfy `to_document() == document`.
  - `test_a_later_step_waiting_for_a_middle_validator_shortens_the_box` (Review Focus 3) and `test_an_unknown_plugin_is_kept` (Review Focus 4, `known is False`).
  - `test_missing_inputs`: a step that needs `usd` with no writer upstream is reported; with the writer upstream it is not.
  - `test_automatic_layout_is_stable_and_left_to_right`: two calls give equal positions; a child's x is greater than its parent's.
- [ ] **Step 2: Run** `python -m pytest hub/pytests/test_graph_model.py -q`, expect `ModuleNotFoundError`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.** `ruff check . && ruff format --check .`.
- [ ] **Step 5: Commit** "Hub: the publish graph model reads a workflow (TM5-199)".

### Task 6: The graph model edits, undoes and writes

**Files:**
- Modify: `hub/tik_manager5_hub/graph/model.py`
- Test: `hub/pytests/test_graph_model.py`

**Interfaces:**
- Consumes: Task 5's `Graph`.
- Produces on `Graph` (every edit is one undo step and returns nothing unless said):
  ```python
  def add(self, plugin: str, *, kind: str | None = None, pos: tuple[float, float] | None = None,
          row: int | None = None) -> str            # new node id (step_id_for); row = index in the box
  def remove(self, node_ids: Iterable[str]) -> None
  def connect(self, source: str, target: str) -> None      # target runs after source; source may be BOX
  def disconnect(self, source: str, target: str) -> None
  def can_connect(self, source: str, target: str) -> str   # "" when allowed, else why not
  def move_row(self, node_id: str, index: int) -> None
  def to_box(self, node_id: str, index: int) -> None       # a scene validator node becomes a row
  def from_box(self, node_id: str, pos: tuple[float, float]) -> None
  def set_needs(self, node_id: str, roles: Sequence[str]) -> None
  def set_condition(self, node_id: str, condition: Mapping | None) -> None
  def set_settings(self, node_id: str, settings: Mapping) -> None
  def set_info(self, *, label: str | None = None, description: str | None = None) -> None
  def move(self, node_id: str, pos: tuple[float, float]) -> None   # layout only: not an undo step, not dirty
  def tidy(self) -> None                                           # automatic layout for every node
  def undo(self) -> bool; def redo(self) -> bool
  can_undo: bool; can_redo: bool
  dirty: bool            # the document differs from the one opened or last marked saved
  layout_dirty: bool
  def mark_saved(self, version: int, document: Mapping | None = None, layout: Mapping | None = None) -> None
  ```
  Rules, each with a test:
  - `add` of a scene validator without `pos` appends a row; with `pos` it is an ordinary node. Any other plugin with `row` raises `ValueError`. A plugin the catalog does not know raises `KeyError`. A new node has no parents and no children.
  - `connect` refuses (via `can_connect`, and raises `ValueError` with the same text) a wire to itself, into a row or into `BOX`, from a node to one of its own ancestors (a cycle), and a duplicate. Connecting a node that writes a role the target needs is the same call: the file wire follows from the roles.
  - `remove` of a node drops its wires; its children do not inherit its parents. Removing rows keeps the box's wires on the box (Review Focus 5).
  - **Writing.** `to_document()` lists the rows in row order first, then the other nodes in run order (parents first). Steps with no order between them keep the order of the file as opened; a node added in the editor is listed after them, in the order it was added. Positions never decide the order steps are written in. `after` is written only when a node's parents differ from "the step listed just before it" (for the first step: when it has parents, which cannot happen); a node with no parents that is not listed first gets `after: []`. `BOX` is written as the last row's id; with no rows, a wire from `BOX` writes nothing. A graph that was opened and not edited still returns the opened document, byte for byte in `json.dumps(sort_keys=True)` terms.
  - Undo and redo restore nodes, rows, wires and `dirty` exactly, and no positions: a node keeps the position it has now, and one that comes back gets the position it had when it was removed. A new edit clears redo. `tidy` is not an undo step. `mark_saved` makes the current state the clean one and sets `version`.

- [ ] **Step 1: Write the failing tests**, one per rule above, plus:
  - `test_build_the_usd_example_from_nothing`: start from `workflow_from_category` for `ngons, names` + `source, usd` (the catalog holds `usd_check`, a package validator that is not on by default, and `preview`, an extractor); `add("usd_check")`, `connect("usd", "usd_check")`, `add("preview")`, `set_needs(preview, ["usd"])`, `connect("usd", preview)`, `set_condition(preview, {"source": "metadata", "key": "stage", "op": "not_equals", "value": "blocking"})`. Then `parse_workflow(graph.to_document())` has no problems, `check_structure` none, and its edges are: `source` after the last row, `usd` after `source`, `usd_check` after `usd`, `preview` after `usd`.
  - `test_removing_the_last_row_rewires_the_box` (Review Focus 5): the written document names no removed id; with the box emptied, the former children are roots.
  - `test_an_unedited_graph_writes_the_opened_document` for the three hand-written documents of Task 5.
  - `test_undo_redo_walks_every_edit`: apply ten mixed edits recording `to_document()` after each; undo ten times and redo ten times and compare at every step.
- [ ] **Step 2: Run, expect failures** (`AttributeError`).
- [ ] **Step 3: Implement.** Undo as snapshots of the model's state is fine: a workflow has tens of steps.
- [ ] **Step 4: Run** `python -m pytest hub/pytests/test_graph_model.py -q`, expect PASS. Then `ruff check . && ruff format --check .` and `python -m pytest -q` once.
- [ ] **Step 5: Commit** "Hub: the publish graph model edits and writes a workflow (TM5-199)".
