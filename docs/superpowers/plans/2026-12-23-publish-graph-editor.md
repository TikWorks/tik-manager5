# Publish Graph Editor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The part of the publish graph (TM5-199) a TD sees: a node editor window in the hub, a Publish Workflows page in the project's settings, and an **Advanced publish…** button in the category window that opens a category's lists as a ready graph.

**Architecture:** Stage 3 of the publish graph design. Everything below the window exists: the sidecar's `workflows.*` methods and the Qt-free `tik_manager5_hub.graph.Graph`. This plan adds three Qt modules under `hub/tik_manager5_hub/views/`: a canvas (`QGraphicsScene` items that draw a `Graph` and turn mouse gestures into `Graph` edits), an editor window around it (library, side panel, top bar, save), and a settings page. The canvas never keeps its own copy of the structure: after every edit it redraws from the model. None of these modules is imported until the editor or the page is opened.

**Tech Stack:** PySide6 (the hub's bundled one), pytest-qt with `QT_QPA_PLATFORM=offscreen`; the hub's theme (`tik_manager5_hub.theme`).

**Spec:** `docs/design/publish-graph.md`, sections "The graph", "Where it lives", "What the artist sees" and "How it is checked". As built so far: `docs/decisions/0019-publish-graph.md`, and the model's interface in `hub/tik_manager5_hub/graph/model.py`.

## Global Constraints

- New Qt code lives in `hub/tik_manager5_hub/views/`. `hub/tik_manager5_hub/graph/` stays free of `PySide6` (a test asserts it).
- No new dependency: `QGraphicsView` only, no node library, no `QtWebEngine`.
- Opening the hub must not import `tik_manager5_hub.views.graph_canvas`, `graph_editor` or `workflows_page`: import them inside the functions that open them. A test asserts it.
- The canvas holds no structure of its own. Every structural change goes through a `Graph` method, and the scene is rebuilt from `graph.nodes`, `graph.rows` and `graph.wires()` afterwards. Look nodes up by id after an edit, an undo or a redo: the model replaces its `Node` objects.
- Call `plugins.catalog` with `actions: true`. Refuse to open a workflow whose `workflows.get` answer has an error problem or a null `hash`, showing the problems instead: opening it would drop the steps the engine could not read.
- Send the layout to `workflows.save` only when `graph.layout_dirty` (or the workflow is new). Call `graph.mark_saved(version, document, layout)` with the document and layout that were sent, not the live ones.
- Colours, fonts and spacing come from `tik_manager5_hub.theme` (`current()` palette, `set_role`). Orange marks a validation, cyan an extract and a file wire, as in the hub's publish mode. No hard-coded colour that the theme already names.
- LIGHTWEIGHT: no animation, no timers that run while the window is idle, no call to the sidecar on a mouse move. One debounced `workflows.preview` after an edit (400 ms), run off the UI thread.
- Wording follows the hub's tone: plain sentences, TM4's terms exactly (project, subproject, task, category, work, work version, publish, publish version). In the UI a workflow file is called an "advanced publish"; the page is "Publish Workflows".
- Placeholder names in tests and docs are universal ones only (John Smith, Jane Doe).
- Hub tests: `QT_QPA_PLATFORM=offscreen python -m pytest hub/pytests/<file> -q`. Before each commit: `ruff check .`, `ruff format --check .` and the task's test files. Before a task's last commit: the hub's whole folder, `QT_QPA_PLATFORM=offscreen python -m pytest hub/pytests -q`.
- Commit subjects end with `(TM5-199)`; messages end with the two attribution lines this repository's sessions use.

## Review Focus

1. A wire dragged onto a node that already runs before its source (a cycle): nothing changes, and the reason from `Graph.can_connect` is shown near the pointer. (Task 1)
2. Someone else saved the workflow while it was open: Save says so and offers Reload and Save over it; it never overwrites without the person choosing. (Task 2)
3. Closing the editor with unsaved changes asks to save, discard or keep editing; Escape does not silently close it. (Task 2)
4. A workflow whose file has errors: the page lists it with its problems, Open graph is refused with the reason, and Delete still works. (Task 3)
5. The person may manage settings but may not change metadata (or the reverse): **Advanced publish…** says which right is missing before anything is written, and writes nothing. (Task 4)

---

### Task 1: The canvas draws a graph and edits it with the mouse

**Files:**
- Create: `hub/tik_manager5_hub/views/graph_canvas.py`
- Test: `hub/pytests/test_graph_canvas.py`

**Interfaces:**
- Consumes: `tik_manager5_hub.graph.model` (`BOX`, `Graph`, `Node`, `Wire`).
- Produces:
  ```python
  PLUGIN_MIME = "application/x-tik-publish-plugin"   # payload: JSON {"kind": ..., "name": ...}

  class GraphView(QGraphicsView):
      edited = Signal()                 # the structure changed (also by undo and redo)
      moved = Signal()                  # a node or the box was moved
      picked = Signal(str)              # the selected node's id, "" when none or several
      refused = Signal(str)             # why a gesture did nothing (Graph.can_connect's text)

      def __init__(self, parent=None): ...
      def set_graph(self, graph: Graph) -> None        # draw it; frames everything
      def refresh(self) -> None                        # rebuild the scene from the model, keep selection by id
      def selected(self) -> list[str]                  # node ids, rows included
      def select(self, node_ids: Iterable[str]) -> None
      def remove_selected(self) -> None                # nodes and rows via Graph.remove, wires via disconnect
      def frame_all(self) -> None
      def set_preview(self, unavailable: Iterable[str], skipped: Iterable[str]) -> None   # greys nodes; () clears
      def set_problems(self, problems: Mapping[str, Sequence[str]]) -> None   # node id -> messages: red outline + tooltip
      def set_added(self, added: Sequence[Mapping[str, str]]) -> None         # hooks the engine adds: locked, dimmed nodes at the start or end
      def node_rect(self, node_id: str) -> QRectF      # scene coordinates; BOX for the box
      def port_pos(self, node_id: str, role: str, output: bool) -> QPointF   # role "" is the order edge / the "files" input
  ```
- Drawing rules (spec "The graph"): one item per node with its label, a kind tag ("validation", "extract", "action"), small DCC logos (`tik_manager5_hub.views.dcc_icons.dcc_logo`), named input ports on the left and output ports on the right, and its condition as a chip under the node using `Graph.condition` ("Only when stage is not blocking"). The scene checks box is one item titled "Scene checks" with one row per `graph.rows` entry; it is drawn even when empty ("Drop a scene check here"). An order wire is dashed and muted; a file wire is solid cyan and labelled by its port; a role in `graph.missing_inputs()` is a red port. A node with `known` false gets a "not installed" tag.
- Gestures: drag a node or the box to move it (`Graph.move` on release, then `moved`); drag from an output port, or from a node's right edge, to another node to `Graph.connect(source, target)` (from the box's right edge the source is `BOX`); the wire follows the pointer while dragging; a refused drop emits `refused` and changes nothing. Click selects, Shift-click adds, rubber band selects several; a wire can be selected. Delete and Backspace call `remove_selected`. Dragging a row up or down in the box calls `Graph.move_row`; dragging a row out of the box calls `Graph.from_box`; dropping a scene validation node on the box calls `Graph.to_box`. A drop of `PLUGIN_MIME` adds the plugin: on the box, a scene validator becomes a row at the drop position's index; elsewhere `Graph.add(name, kind=kind, pos=...)`. Wheel zooms around the pointer (10% to 300%), middle mouse or Space-drag pans, F frames everything.

- [ ] **Step 1: Write the failing tests** in `hub/pytests/test_graph_canvas.py` (use `qtbot`; build graphs by hand with a small catalog as `hub/pytests/test_graph_model.py` does; drive gestures with `QTest.mousePress/Move/Release` on `view.viewport()` at `view.mapFromScene(...)` of `port_pos` and `node_rect` centres):
  - `test_draws_every_node_row_and_wire`: item counts match `graph.nodes`, `graph.rows`, `graph.wires()`; the box exists for a graph with no rows.
  - `test_drag_from_a_port_connects`: drag from `usd`'s output port to `usd_check`: `graph.parents("usd_check")` holds `usd`, `edited` was emitted once, the scene shows the new wire.
  - `test_a_cycle_is_refused_with_the_reason` (Review Focus 1): `refused` carries `graph.can_connect`'s text, the document is unchanged.
  - `test_drag_from_the_box_edge_connects_the_box`.
  - `test_moving_a_node_is_not_an_edit`: `moved` emitted, `edited` not, `graph.dirty` false, `graph.layout_dirty` true, `graph.node(id).pos` is the new place.
  - `test_delete_removes_nodes_and_wires`: select a node and press Delete; select a wire and press Delete (`disconnect`).
  - `test_drop_a_plugin_adds_a_node_or_a_row`: send a drop event with `PLUGIN_MIME` over empty canvas and over the box.
  - `test_rows_reorder_and_leave_the_box`.
  - `test_refresh_keeps_the_selection_after_undo`: add, select, `graph.undo()`, `graph.redo()`, `view.refresh()`: no exception, the selection is the same id when it still exists.
  - `test_preview_problems_and_added_hooks_are_shown`: `set_preview` greys exactly those ids (an item property the test can read, for example `item.dimmed`), `set_problems` marks the node and sets its tooltip, `set_added` adds locked items that are not in `selected()` and cannot be deleted.
  - `test_zoom_stays_in_range_and_f_frames`.
- [ ] **Step 2: Run** `QT_QPA_PLATFORM=offscreen python -m pytest hub/pytests/test_graph_canvas.py -q`, expect `ModuleNotFoundError`.
- [ ] **Step 3: Implement** `graph_canvas.py`.
- [ ] **Step 4: Run the file, expect PASS**; then the hub's whole folder and ruff.
- [ ] **Step 5: Commit** "Hub: a canvas that draws and edits the publish graph (TM5-199)".

### Task 2: The editor window

**Files:**
- Create: `hub/tik_manager5_hub/views/graph_editor.py`
- Modify: `hub/tik_manager5_hub/views/category_publish.py` only to make its library list, DCC strip and settings form importable under public names if they are not (`_Library`, `_DccStrip`, `_SettingsForm`); no behaviour change there
- Test: `hub/pytests/test_graph_editor.py`

**Interfaces:**
- Consumes: `GraphView` and `PLUGIN_MIME` (Task 1); `Graph`; the sidecar through `HubApi` (`api.call("workflows.get", name=...)`, `workflows.save`, `workflows.preview`, `plugins.catalog` with `actions=True`). A refusal is a `HubError` whose `data` has `reason`: `"conflict"` (with `hash`), `"deleted"`, `"exists"`, `"in_use"`.
- Produces:
  ```python
  class GraphEditor(QDialog):
      saved = Signal(str)                                  # the workflow's name, after each save that wrote something

      def __init__(self, api: HubApi, catalog: Mapping, *, parent=None): ...
      def open_workflow(self, name: str) -> bool           # False (and a message shown) when it cannot be opened
      def open_document(self, document: Mapping, *, name: str) -> None   # unsaved: a conversion or a new workflow
      def save(self) -> bool                               # True when the file now holds the graph
      graph: Graph
      view: GraphView
  ```
- Layout, as the mock-up Arda approved: the library on the left (search field, then Validations, Extracts and Actions; dragging an entry carries `PLUGIN_MIME`, double-click adds it), the canvas in the middle, the side panel on the right. Top bar: the workflow's label (editable, `Graph.set_info`), "Preview in" with the DCC strip, a problems chip, Undo, Redo, Tidy, Save. Standard shortcuts: Ctrl+Z, Ctrl+Shift+Z, Ctrl+S.
- Side panel for the picked node: its label and description from `Graph.entry`, the DCCs that have it, **Needs** (the roles it must get from a step before it: a checklist of every role an upstream node writes plus the plugin's own, which are ticked and locked; writes `Graph.set_needs`), **Runs** (the condition built from three fields: where the value comes from (a metadata key, one of the step's settings, or the category, the work's name or the DCC), "is" or "is not", and the value; "Always" clears it; writes `Graph.set_condition`), **Settings** (the category window's settings form for the plugin's schema; writes `Graph.set_settings`), and what it writes (`outputs`, read-only). With nothing picked: the workflow's description (editable) and a short "what this publish does" text.
- After `edited`: refresh the view, then one debounced `workflows.preview` (400 ms, on a worker thread, results applied on the UI thread, a stale answer dropped by a counter) with `graph.to_document()`. Its `problems` feed `set_problems` and the chip ("3 problems"; clicking lists them, picking one selects its node); the picked DCC's preview feeds `set_preview` and `set_added`, and a `fallback` shows "No extract of this publish runs in Houdini: the scene file is published." under the strip. Save is disabled while a problem with severity `error` exists.
- Save: `workflows.save` with `expected_hash` (None for a new workflow), the layout only when `layout_dirty` or new, then `mark_saved`. On `reason == "conflict"`: a message that someone else changed it, with **Reload** (reopen from disk, dropping the edits after a second confirmation) and **Save over it** (`overwrite=True`). On `"deleted"`: offer to save it as new. Other errors: the message, nothing written.
- Closing with `graph.dirty`: ask Save, Discard or Cancel (also for Escape and the window's close button).

- [ ] **Step 1: Write the failing tests** in `hub/pytests/test_graph_editor.py` (fixtures as `hub/pytests/test_hub_settings.py`: `window`, `project`, `opened`; write workflow files with `WorkflowLibrary`; the `dialogs` fixture answers message boxes):
  - `test_opens_a_workflow_and_draws_it`; `test_a_workflow_with_errors_is_not_opened` (returns False, shows the problems).
  - `test_double_click_in_the_library_adds_a_node_and_enables_undo`.
  - `test_needs_condition_and_settings_write_to_the_model`: pick a node, tick a need, set the three condition fields, change a setting; `graph.to_document()` holds `requires`, `when` and `settings`; the chip on the node reads "Only when stage is not blocking".
  - `test_save_writes_the_file_and_bumps_the_version`; `test_saving_without_a_change_writes_nothing`; `test_a_hand_written_workflow_gets_no_layout_file_until_a_node_moves`.
  - `test_a_conflict_offers_reload_or_save_over` (Review Focus 2): change the file behind the editor; Save with the dialog answered "Reload" reopens the disk version; answered "Save over it" writes.
  - `test_closing_with_changes_asks` (Review Focus 3): Cancel keeps it open, Discard closes without writing.
  - `test_the_preview_greys_what_a_dcc_cannot_run`: a workflow with a Maya-only plugin (project plugin folder, as `tests/sidecar/test_plugins.py` builds one); pick Houdini in the strip; `qtbot.waitUntil` the node is dimmed.
  - `test_an_error_disables_save_and_the_chip_selects_the_node`.
- [ ] **Step 2: Run, expect** `ModuleNotFoundError`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the file, then the hub's whole folder and ruff.
- [ ] **Step 5: Commit** "Hub: the publish graph editor window (TM5-199)".

### Task 3: The Publish Workflows page

**Files:**
- Create: `hub/tik_manager5_hub/views/workflows_page.py`
- Modify: `hub/tik_manager5_hub/views/settings_dialog.py` (add the page to the project group, after "Categories"; imported when the settings window builds its project pages is acceptable only if it does not import `graph_editor` or `graph_canvas` itself)
- Test: `hub/pytests/test_workflows_page.py`, the navigation list asserted in `hub/pytests/test_hub_settings.py`

**Interfaces:**
- Consumes: `GraphEditor` (imported inside the functions that open it); `workflows.list`, `workflows.users`, `workflows.from_category`, `workflows.select`, `workflows.delete`, `workflows.save`.
- Produces: `class WorkflowsPage(QWidget)` built as `WorkflowsPage(dialog)` like `AccessPage`; settings page key `"project/workflows"`, label "Publish Workflows". Methods the tests call: `refresh()`, `rows() -> list[dict]`, `open_graph(name)`, `new(category: str | None = None)`, `duplicate(name)`, `used_by(name)`, `delete(name)`.
- The page: one line of help ("An advanced publish is a publish built as a graph. A category uses one when it is chosen here or in the category's window."), then a table: Name, Steps, Used by (for example "Model in the whole project; every category in Characters/Bolt"; hidden places as "and 2 selections you may not see"), Check ("OK", "2 warnings", "1 error"). Buttons: Open graph, New…, Duplicate, Used by…, Delete. Read-only for a person without `manage_settings` (buttons disabled, the page's usual "Managed by …" line).
- New… asks for a name and offers "Empty" or "From the category" with a category picker (then `workflows.from_category`); it opens the editor on the unsaved document. Duplicate asks for the new name and saves a copy. Used by… lists the selections of that workflow and lets the person add one (the categories, and the place: the whole project, or a subproject or task from the hub's existing picker dialog) or remove one, each through `workflows.select`. Delete asks first, naming the places that still use it; when it is in use the question says the places go back to their category's lists, and it calls `workflows.delete` with `force=True` only after that yes. It says the file is kept in the project's `_deleted` folder.

- [ ] **Step 1: Write the failing tests** in `hub/pytests/test_workflows_page.py`:
  - `test_the_page_lists_workflows_with_users_and_check`; `test_the_page_is_in_the_project_group` (in `test_hub_settings.py`, extend the expected navigation list where it is asserted).
  - `test_a_broken_workflow_is_listed_refused_and_can_be_deleted` (Review Focus 4).
  - `test_new_from_a_category_opens_the_editor_with_its_lists` (the editor is not exec'd in tests: the method returns it).
  - `test_duplicate_saves_a_copy`; `test_used_by_adds_and_removes_a_selection`.
  - `test_delete_asks_names_the_places_and_moves_the_file` (answer No: nothing changes; Yes: the row is gone and `_deleted/` holds the file).
  - `test_read_only_without_the_right`.
- [ ] **Step 2: Run, expect failures.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** both files, then the hub's whole folder and ruff.
- [ ] **Step 5: Commit** "Hub: the Publish Workflows settings page (TM5-199)".

### Task 4: The door from the category window

**Files:**
- Modify: `hub/tik_manager5_hub/views/category_publish.py`, `hub/tik_manager5_hub/views/settings_dialog.py` (`edit_publish` passes the api and what the dialog needs)
- Test: `hub/pytests/test_hub_settings.py` (the category window's tests live there) or a new `hub/pytests/test_category_advanced.py`

**Interfaces:**
- Consumes: `GraphEditor`; `workflows.from_category` (with `definition` = the lists as they stand in the window, unsaved changes included), `workflows.select`, `workflows.selected`/`workflows.users`.
- Produces on `CategoryPublishDialog`: an optional keyword `api: HubApi | None = None` (None keeps today's behaviour and hides the new parts); `advanced_button: QPushButton` ("Advanced publish…"); `advanced_line: QWidget` with `open_graph_button` and `use_lists_button`; `open_advanced() -> GraphEditor | None`; `use_lists_again() -> None`.
- Behaviour (spec "The door from the category window"):
  - The button is enabled when a project is open and the person may manage its settings; otherwise its tooltip says why.
  - `workflows.from_category` answers `existing`: when it names a workflow file, the editor opens that workflow. When it is `default`, the editor opens it and says first that every category without its own choice shares it. Otherwise the editor opens the converted document under the proposed name; nothing is written until Save.
  - The first Save from the door writes the workflow and then selects it for this category on the project (`workflows.select(record_id=<project id>, name=..., categories=[category])`), keeping other categories' entries. Before writing anything it checks both rights (settings and metadata) and, when one is missing, says which and who holds it (Review Focus 5), and writes nothing.
  - Once a workflow is selected for the category in this project, the window shows one line above the lists: "In this project, Model publishes with the advanced publish *model*." with **Open graph** and **Use these lists again**. The second asks, then removes the selection (`name=None` for that category) and keeps the file. The lists stay editable: they are what the category falls back to and what other projects use.

- [ ] **Step 1: Write the failing tests:**
  - `test_advanced_publish_opens_the_lists_as_a_graph`: a category with two validations and two extracts; `open_advanced()` returns an editor whose graph has those rows and nodes; no file exists yet.
  - `test_unsaved_list_changes_are_in_the_graph`: add a validation in the window without OK; it is a row in the graph.
  - `test_saving_from_the_door_selects_the_workflow_for_the_category`: after `editor.save()`, `workflows.selected` for a category record of that name answers the workflow, another category's entry in the project's metadata is kept, and the line appears.
  - `test_use_these_lists_again_unselects_and_keeps_the_file`.
  - `test_a_missing_right_is_named_and_nothing_is_written` (Review Focus 5), for each of the two rights.
  - `test_without_a_project_the_button_is_disabled` and `test_the_window_without_an_api_is_unchanged`.
- [ ] **Step 2: Run, expect failures.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the files, then the hub's whole folder and ruff.
- [ ] **Step 5: Commit** "Hub: Advanced publish from the category window (TM5-199)".

### Task 5: The publish window with an advanced publish, lazy import, and the docs

**Files:**
- Modify: `hub/tik_manager5_hub/views/publish_window.py` and, where the plan it reads lacks what it needs, `bridge/tik_bridge/session.py` (Python 3.9 syntax)
- Create: `docs/source/studio_guide/advanced_publishes.md` (follow the studio guide's existing pages for the exact folder and toctree), pictures under the docs' image folder
- Modify: `docs/source/developers_guide/workflows.md`, `docs/design/publish-graph.md` (status line: what is built), `docs/decisions/0006-publish-workflows.md` (the sentence that calls the sidecar's workflow methods read-only), `docs/decisions/0019-publish-graph.md` (a short "The editor" section: the rulings below)
- Test: `hub/pytests/test_hub_startup.py` or `test_hub_launch.py` (lazy import), the publish window's existing test file, `tests/bridge/test_session.py`

**Interfaces:**
- Consumes: the bridge's `publish_plan` entries, which carry `step` (the step id) beside `plugin` since stage 1.
- Produces:
  - The hub's publish window addresses a workflow file's extracts and checks by step id when the plan gives one: switching one of two steps that share a plugin off, or changing its settings for one publish, affects that step only; ignoring a failed check keeps its reason. A category publish (no step ids that differ from plugin names) behaves as before.
  - A test that importing `tik_manager5_hub.app` (or whatever module the hub's entry point imports; see how the existing startup tests start the hub) leaves `tik_manager5_hub.views.graph_canvas`, `graph_editor` and `workflows_page` out of `sys.modules`. Run it in a subprocess so other tests' imports do not hide a regression.
  - Docs. The studio guide page explains, starting easy: what an advanced publish is and when a category's two lists are enough; opening one from a category; the graph (scene checks box, order wires, file wires, a step that needs a file, a condition); Preview in a DCC; saving, versions and what happens when two people edit; the Publish Workflows page; what the artist sees. Its pictures are real captures of the hub's windows, taken offscreen with `QWidget.grab()` from a script kept beside the docs' other capture scripts (see `docs/maintaining/documentation.md` for how pictures are retaken) and labelled as such. Decision 0019 gains the editor's rulings: steps with no wire between them keep the file's order; moving a node is not an undo step; a save raises `version` by one; delete moves the file to `_deleted/`; the layout is written only when a node was moved.

- [ ] **Step 1: Write the failing tests:** the publish window with a file that has two steps of one extractor plugin (switch one off: the publish call names that step id only); ignoring a failed check by step id keeps the reason; the lazy-import test; `python -m pytest tests/test_docs.py -q` must keep passing after the docs change.
- [ ] **Step 2: Run, expect failures** for the first three.
- [ ] **Step 3: Implement**, then write the docs and take the pictures.
- [ ] **Step 4: Run** `QT_QPA_PLATFORM=offscreen python -m pytest -q` (the whole suite, once), `ruff check .`, `ruff format --check .`, and build the docs if `sphinx` is installed (`python -m sphinx -W --keep-going -b html docs/source build/docs`); if it is not, say so in the report.
- [ ] **Step 5: Commit** "Hub: the publish window addresses a workflow's steps by id (TM5-199)" and "Docs: advanced publishes (TM5-199)".
