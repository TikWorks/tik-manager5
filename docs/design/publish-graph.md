# Publish graph: a node editor for advanced publishes (TM5-199)

Status: built on 2026-12-23, all of it except what "Problems in the graph" says is missing and
the try-out in a real DCC. The text was brought in line with what was built, most of it in "Where
it lives". The rulings are in decision 0019, and the guide is "Advanced publishes" in the studio
guide.

## Why

A category's publish is two flat lists, validations and extracts, set up in the category
window (TM5-180). That is enough for most studios and it stays the normal way.

Some publishes need more: one step uses the file another step wrote, or a step runs only
sometimes. Example: export USD, check that USD file, make the preview from it, and skip the
preview while the shot's `stage` is `blocking`. The engine can already run this as a
*publish workflow* (decision 0006): one JSON file per workflow in
`<project>/.tik/workflows/`, where a step can wait for others (`after`), need another
step's file (`requires`), carry one condition (`when`) and have its own settings. Today the
only way to make one is to write the file by hand and manage it with `tik workflow`. The
hub has no workflow screen at all.

This design gives pipeline TDs a node graph in the hub to build and edit those workflows.

## What Arda decided

- **The graph shows the steps inside one publish** (2026-12-23). It is not a map of the
  production from task to task, which is what Pipeline Pro's designer draws. That idea is
  out of scope here.
- **The look of the first mock-up is right** ("Looks accurate", 2026-12-23): a library on
  the left, the graph in the middle, the selected step's settings on the right; scene
  checks stacked in one box; a wire is a file going from one step to the next.
- **A TD reaches it from the category window, and there is also a page listing every
  workflow** (decision card, 2026-12-23).
- Standing rules that apply: artists never see the graph and their publish window stays
  as simple as it is (decision 0012); the hub stays lightweight; TM5 is never a copy of
  another product; no TM4 feature may be lost.

Everything else below is Claude's proposal.

## Goals

- A TD builds, reads and repairs an advanced publish without opening a JSON file.
- Going from a category's lists to a graph is one click and loses nothing: the publish
  behaves the same until the TD changes something.
- Broken wiring is visible in the graph before anything runs.
- The graph and a hand-written file stay interchangeable. Either can edit what the other
  wrote.

## Non-goals

- A production map (which task's publishes feed which task).
- New abilities for a step: richer conditions (`and`, `or`), loops, new step kinds,
  running branches in parallel, a farm host. The file format stays at `schema_version` 1.
- Workflows shared between projects. A workflow belongs to one project, as today.
- Comment boxes, node groups, a minimap.
- Anything in the graph for artists.

## Anti-goals

These would make the feature a failure even if it works:

- An ordinary publish needing the graph. Categories keep working exactly as they do.
- A category that goes advanced publishing worse than before: the artist losing options
  in the publish window, or the publish refusing to run in another DCC.
- The hub opening or feeling slower. Nothing of the editor loads until it is opened.
- The editor mangling a hand-written file, or dropping fields it does not show.
- A new dependency in the installer.

## Constraints

- Engine: Python 3.9 syntax, standard library only, never imports Qt (CLAUDE.md).
- Hub: PySide6 only. The canvas is drawn with Qt's own `QGraphicsView`.
- Workflows are files, not records (decision 0006). No new record kind, no store change.
- TM4's terms exactly. In the UI a validator is a "check" where the category window says
  "validation": use the category window's words (Validations, Extracts) and add Actions.

## What must change in the engine first

Reading the code showed that a workflow *file* is not yet equal to a category publish.
The category window's "Advanced publish" door is only honest once these six gaps are
closed. They are small, but they amend decisions 0006 and 0012, so they get a new decision
record (`docs/decisions/0019-publish-graph.md`).

1. **The publish window lists the wrong checks.** `Session.validator_names` reads the
   category's `validations` even when a workflow file is selected, so the artist sees
   checks the publish will not run. Change: the plan and the Validate button use the
   selected workflow's scene validators, in its order.
2. **The artist's choices are ignored.** `_tailored` applies "switch this optional extract
   off" and the per-publish settings (TM5-169) only to built-in workflows. Change: they
   apply to workflow files too. A step is addressed by its step id; where the window sends
   a plugin name, it means every step of that plugin.
3. **A plugin this DCC does not have stops the whole publish.** `check_workflow` reports
   `unknown_plugin` as an error for the running DCC, so a workflow with one Maya-only
   check cannot publish from Houdini. A category leaves such a plugin out. Change: when a
   publish runs, a step whose plugin is not loaded in this DCC is left out and reported
   the way the category path reports it ("X is not available in Houdini", silent when the
   plugin ships only for other DCCs). `tik workflow check --dcc` reports it as a warning.
   A plugin no DCC has is still an error where every DCC's plugins are known (the hub).
4. **A skipped step makes the steps after it fail.** Gating rule 4 of decision 0006 fails
   a step whose required role was not written, even when the producer was skipped on
   purpose. Change: a skip travels down the wire. A step is *skipped*, with "Skipped: USD
   did not run", when a role it requires is missing because every producer of it was
   skipped (its condition, not in this DCC, or switched off by the artist). When a
   producer ran and failed, the step still fails as today.
5. **A workflow file has no scene fallback.** When none of a category's extracts exists in
   a DCC, the category publishes the scene file (`source`, else `scene`), as TM4 always
   did. A workflow file in the same spot writes nothing and the publish fails. Change: the
   same fallback applies to a workflow file when none of its extract steps is available in
   the running DCC.
6. **The publish gate still reads the category's list.** The engine refuses to commit a
   publish when a validator in the category's `validations` has no result
   (`engine/gates.py`). After a TD removes a check in the graph, every publish would be
   refused after the extracts ran. Change: when publishes of a category are set to use a
   workflow file, the required validators are that workflow's validator steps. A step
   skipped by its condition or not available in the DCC counts as it does today
   (`skipped`, `unavailable`). The requirement comes from the workflow the metadata
   selects, never from one named for a single run (`tik publish --workflow`), so naming a
   slimmer workflow on the command line cannot drop a required check.

**Hooks stay automatic.** `with_hooks` adds every pre-publish hook a workflow does not
list, so a studio's hook runs in every publish. That stays. In a workflow file an
unlisted hook runs at the very start or the very end, where a category runs it just
before the first extract or after the last. This one difference is kept and shown (see
"Actions the engine adds" below).

A project with no workflow file must publish exactly as before. The existing test that
compares the built-in default with the old runner stays green, and a new one compares a
category publish with the same category converted to a workflow (below): same calls,
reports and elements, for each DCC's plugin set, including a DCC that has none of the
category's extracts. With a hook installed, the test expects the hook position described
above and nothing else to differ.

## The graph

```
+------------+  +--------------------------------------------+  +-------------+
| Search     |  |                  +--------------+          |  | Preview     |
|            |  |               ..>| Source Scene |          |  | what it     |
| Validations|  | +-----------+ :  |        scene o          |  | does        |
|  ...       |  | |Scene      |.:  +--------------+          |  |             |
| Extracts   |  | |checks     | :  +--------------+  +-----+ |  | Needs       |
|  ...       |  | | N-gons    | :.>| USD          |  |USD  | |  | Runs        |
| Actions    |  | | Names     |    |          usd o->|Check| |  | (condition) |
|  ...       |  | +-----------+    +--------------+\ +-----+ |  | Settings    |
|            |  |                                   \>Preview|  |             |
+------------+  +--------------------------------------------+  +-------------+
```

**Nodes.** One node per step. Three kinds, told apart by a coloured edge and a small
label: validation, extract, action (a hook plugin). A node shows its label, the logos of
the DCCs that have the plugin, its file ports and, when it has one, its condition as a
chip ("Only when stage is not blocking").

**The scene checks box.** Validators that check the scene carry no files, so they sit as
rows in one stacked box instead of one node each. Row order is run order. A row is
selected, configured and given a condition like any node. Validators that check the
published files (`target = "package"`) are ordinary nodes with an input.

**Wires.** What is stored is only which step runs after which (`after`). The graph draws
that in two ways:

- An *order wire* (dashed, grey) goes from node to node and means "runs after". The scene
  checks box is wired this way to the first extracts.
- A *file wire* (solid, cyan) goes from an output port, named after the element role it
  writes (`usd`, `preview`), to an input port of a step that needs that role. It is drawn
  from the nearest step upstream that writes the role, even when other steps sit between
  them in a hand-written chain. When that step is a direct parent, the file wire stands
  for the order wire too.

Dragging a file wire makes the target run after the source, unless it already does.
Removing one removes that direct order. A need that no upstream step writes is a red
port.

A step's named inputs are the roles its plugin requires plus the roles the TD adds in the
side panel's **Needs** list, which is what the file's `requires` holds. A step with a
named input is skipped when that file was skipped (change 4).

A package validator also has one unnamed input, "files", that takes any number of wires.
It is given every element written by the steps it runs after, and these wires are order
only: the validator still runs when one of those steps was skipped. To tie a check to one
file, as "USD Check" is tied to `usd` in the example, the plugin declares the role or the
TD adds it under Needs.

**Actions the engine adds.** A pre-publish hook that the workflow does not list is drawn
as a locked, dimmed action node at the start or the end of the graph, labelled "Added
automatically", so the graph shows everything that runs. Dragging that hook from the
library places it as an ordinary step, and it then runs where it was placed.

**How the graph is written to the file.** The file format does not change.

- Steps are listed in run order: the scene checks in row order first, then the other
  nodes in the order the engine would run them. Steps with no order between them keep the
  order of the file as opened; a node added in the editor is listed after them, in the
  order it was added. Positions never decide the order steps are written in.
- `after` is written only where a node's incoming wires differ from "the step listed
  before it", which is the engine's default. A plain chain therefore has no `after` at
  all and a hand-written chain is not rewritten.
- The roles in a step's Needs list are written to its `requires`.
- Fields the editor does not edit (`produces`, `description`, unknown future keys the
  engine accepts) are kept as they were. The side panel shows `produces` read-only.
- Node positions go to `<name>.layout.json` as `{"positions": {"<step id>": [x, y]}}`; the
  scene checks box's is under `@scene_checks`, which is never a step id.
  A workflow without a layout file is laid out automatically, left to right by depth.
- Opening a file and saving without a change writes nothing. A test loads every example
  and test workflow into the graph model and back and compares steps and edges.

**Problems in the graph.** Every edit re-runs the engine's own check (`workflows.preview`
with the unsaved document, against every DCC's plugins) off the UI thread. A node with a
problem gets a red outline and the message; a missing input is a red port. A cycle cannot be
drawn, and one in a hand-written file does not open (marking its wires is not built). A chip
in the top bar counts problems and lists them; picking one selects its node. Save is refused while there is an error, as `WorkflowLibrary.write`
already refuses. Warnings do not block.

**Preview in a DCC.** The row of DCC logos from the category window is reused. Picking a
logo greys out the nodes that would not run there: a plugin that DCC does not have, and
everything a skip reaches down the wires. When no extract would run there, the graph says
that the scene file is published instead. This is changes 3, 4 and 5 made visible.

**Conditions.** One per step, as today. The side panel builds it from three fields: where
the value comes from (a metadata key, one of the step's own settings, or the category,
work name or DCC), "is" or "is not", and the value. No typing of JSON.

**Editing.** Drag from the library or double-click to add a node; dropping a scene
validator on the box adds a row. Drag from a port to a port for a file wire, from a
node's edge to a node for an order wire. Delete removes the selection. Undo and redo
cover every edit of the workflow. Positions are not part of undo: a node stays where it is,
and one that comes back is where it was when it was removed. Wheel zooms, middle
mouse pans, F frames everything, and a Tidy button re-runs the automatic layout.

## Where it lives

**The door from the category window.** The category window (Settings, a category's
publish editor, `views/category_publish.py`) gets one button, **Advanced publish…**,
enabled when a project is open and the person may manage its settings. On the studio's
Categories page it is disabled when the project has its own version of the category, because
those are not the lists the project publishes with. A disabled button says why.

- If publishes of this category in this project already use a workflow, the button opens
  it.
- Otherwise it opens the graph already filled in from the lists as they stand in the
  window: the validations in order in the scene checks box, the extracts, the package
  validators the category lists, then the package validators that are on by default, with
  the category's per-plugin settings on the steps. Hooks are not written into it: the
  engine keeps adding them. A category set to "Run every plugin" converts to every
  validator and extract in the catalog. The workflow is named after the
  category (`model`; `model_2` when taken). Nothing is written until Save.
- The first Save of a workflow made from the lists writes it and its layout, and sets the
  project's `publish_workflow` metadata for that category, keeping other categories'
  entries. If the category's choice changed meanwhile, it asks first. If the choice cannot
  be written, the window says so and offers to try again. Saving a workflow that was opened
  never changes who uses it.
- From then on the category window shows one line above the lists: "In this project,
  Model publishes with the advanced publish *model*", with **Open graph** and **Use these
  lists again**. The second unsets the selection and keeps the file.
- The line says more when that is not the whole truth:
  - A subproject or task has its own choice: "…, except where a subproject or task has its own
    choice. Where…". The link names the places.
  - Every category shares the workflow: "…, as every category without a choice of its own
    does". Opening it then asks first.
  - The category is on `default` by name while the others use another one: the line names
    that one too.
  - The file is missing: the line says so, and there is no **Open graph**.
- **Use these lists again** is disabled, with the reason, when the project has a
  `default.json`: the category would go to that and not to its lists.

**The Publish Workflows page.** The project's settings get a page that lists every
workflow: name, number of steps, who uses it, and its check result. Its actions are Open
graph, New (empty, or from a category), Duplicate, Used by…, and Delete. *Used by…* picks
the categories and the place (the whole project, or one subproject or task from the
existing picker) and writes the same `publish_workflow` metadata `tik workflow select`
writes. Delete asks first, and names the places that still use the workflow. It then moves the file
to `_deleted/` and removes the choices of it that the person can see.

**Who may edit.** Saving or deleting a workflow needs the right to manage the project's
settings (`manage_settings`), the right that guards the category definitions; the new
sidecar methods check it. Choosing who uses a workflow writes metadata and keeps the right
metadata already needs (`create_structure`), as `tik workflow select` does. The door
does both, so it checks both rights before the graph opens and says who holds the
missing one. The page can still save a workflow for someone who may not select it. The
`tik workflow` commands that write files are not changed.

**Saving safely.** Save sends the content hash the editor opened. If the file on disk has
a different hash, someone else changed it: the editor says so and offers to reload or to
save over it. Each save that changes the workflow raises its `version` by one, so publish
versions keep telling the old and new workflow apart.

## What the artist sees

Nothing new. The publish window lists the workflow's validations and extracts as a plain
list, in run order, with the same switches and settings as a category publish (changes 1
and 2). A step skipped by its condition is not listed as a failure.

## Pieces to build

- **Engine and bridge:** the six changes above, with their tests and decision 0019.
- **Sidecar:** `workflows.save` (workflow, layout, expected hash), `workflows.delete`,
  `workflows.from_category` (the starting graph for a category's lists, for every DCC at
  once), `workflows.users` (who selects a workflow) and selection through the existing
  metadata methods. `plugins.catalog` also returns hook plugins as actions and, for every
  plugin, its target (scene or package), the roles it requires and the roles it writes.
  All of it additive.
- **Hub, graph model:** a Qt-free module that turns a workflow document and layout into
  nodes, rows and wires and back. This is where the round-trip rules live and are tested.
- **Hub, canvas and editor window:** `QGraphicsView` scene and items, the three-column
  window. The library list, DCC strip and settings form of the category window are
  reused, moved to a shared module if needed. Imported only when the editor opens.
- **Hub, the door and the page.**
- **Docs:** a studio guide page "Advanced publishes" with pictures taken from the real
  hub, the developers guide's workflows page, and the CLI page where behaviour changed.

Suggested order, each stage leaving the product working: engine and bridge; sidecar;
graph model; canvas and editor opened from the page; the door; docs. The engine stage is
useful on its own and can be its own pull request.

## How it is checked

- Engine tests for each of the six changes, plus the category-equals-converted-workflow
  comparison.
- Hub tests (offscreen Qt, `hub/pytests`): model round trip, adding and wiring with
  simulated mouse input, undo, problems shown, save and the changed-on-disk case, the
  door and the page.
- A timing test that opening the hub does not import the editor module.
- In a real DCC on Arda's PC: convert a category in the hub, add a step that uses another
  step's file and a condition, publish from the hub in Maya, and confirm the publish
  version records that workflow and the publish window showed its steps. Repeat the
  publish in a second DCC to confirm a Maya-only step is left out.
- Screenshots of the real editor for the thread and the docs.

## Approaches considered

**What the graph shows**

- A. The steps inside one publish. *Chosen by Arda.* The engine exists and it is the
  publish itself.
- B. A production map, tasks as nodes and files between them, like Pipeline Pro's
  designer. A bigger, separate feature that would also push one project structure.
- C. Both, B opening into A. Depends on B.

**How a TD reaches it**

- From the category window, plus a page. *Chosen by Arda.* A TD starts from a publish
  that works and adds to it.
- Its own page only. Smaller, but every workflow starts empty and the page has to be
  found.
- The graph replacing the category lists everywhere. Dropped: Arda picked the list
  designer for categories on 2026-12-23, and a plain Model category would be nine nodes
  to place where the designer needs nine clicks.

**How the canvas is drawn** (Claude's call)

- The hub's own canvas on `QGraphicsView`. *Chosen.* No new dependency, the hub's own
  look, a few hundred lines for the handful of node shapes needed.
- A ready-made Qt node library (NodeGraphQt, OdenGraphQt). Dropped: OdenGraphQt's last
  release was April 2024 and upstream's PySide6 support is unclear, so it would be a
  dependency to maintain, with its own look.
- A web canvas in `QtWebEngine`. Dropped: it adds a browser engine to the installer.

**Whether the engine changes** (Claude's call)

- Close the six gaps so a workflow file equals a category publish. *Chosen.*
- Leave the engine alone and have the editor work around it (copy a condition onto every
  step after it, one workflow per DCC). Dropped: the graph would show wiring that does
  not behave the way it looks, and the artist's window would still be wrong.

## Left to the builder

- Module and class names, and how the category window's parts are shared.
- The exact node sizes, colours within the hub theme, and the automatic layout.
- The wording of messages, following the hub's existing tone.
- How `workflows.users` finds the selections (cache query or record walk).
- Whether the work lands as one pull request or as the engine stage first.
