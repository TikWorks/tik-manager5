# Developer guide

For pipeline TDs who write plugins and workflows, and for developers who drive Tik Manager 5
from their own tools. The reference for every plugin attribute is
[plugins.md](../plugins.md); this guide shows where each piece fits and points at examples
that the test suite runs, so they keep working.

## The parts

| Part | Where | Runs in |
|---|---|---|
| Engine | `src/tik_manager5` | any Python 3.9+, standard library only, never imports Qt or a DCC |
| DCC bridge | `bridge/tik_bridge` | inside each DCC (Python 3.9 syntax) |
| Hub | `hub/` | PySide6, Python 3.11+; talks to the engine through the sidecar |
| Sidecar | `tik sidecar` | a helper process: the engine over JSON-RPC on `127.0.0.1` |
| Relay, gateway | `relay/`, `gateway/` | a studio machine |

Records are write-once: a change is a new annotation record, never an edit. Versions are
ordered by their claimed number, never by a clock ([schema.md](../schema.md)).

## Plugin API v1

Five kinds, all subclasses in `tik_manager5.plugins` (`PLUGIN_API_VERSION = 1`):

| Kind | Does | Worked example | Try it |
|---|---|---|---|
| Validator | checks the scene or the written package; may fix and select | [no_todo.py](../examples/plugins/no_todo.py) | `tik plugins test no_todo shot.ma --fix` |
| Extractor | writes the files of a publish version | [notes_txt.py](../examples/plugins/notes_txt.py) | `tik plugins test notes_txt shot.ma --output out` |
| Ingestor | brings a published element into a scene | [notes_in.py](../examples/plugins/notes_in.py) | `tik plugins test notes_in shot_v001_notes.txt` |
| Hook | runs before and after a save or a publish; `pre` may veto | [delivery_freeze.py](../examples/plugins/delivery_freeze.py) | `tik plugins test delivery_freeze shot.ma` |
| Extension | a tool in the hub's Tools menu, run inside the DCC | [scene_report.py](../examples/plugins/scene_report.py) | attach the hub to a DCC, then Tools > Studio |

The examples work in any DCC whose scene is a text file, so they also run headless.
`tests/bridge/test_doc_examples.py` loads them through the plugin loader and runs each one
with `tik plugins test`, in a publish and in the Tools menu. To try them yourself, add the
folder to your plugin path:

```
set TIK_PLUGIN_PATH=C:\src\tik-manager5\docs\examples\plugins      (Windows)
export TIK_PLUGIN_PATH=~/src/tik-manager5/docs/examples/plugins    (macOS, Linux)
tik plugins list
```

### Start a plugin

1. `tik plugins new validator my_check --dcc maya --scope studio` writes a commented
   template that works as it is (`--scope project --project ROOT`, or `--folder DIR`).
2. Edit it. Import the DCC's module inside the methods, so the hub and `tik plugins list`
   can load the file outside the DCC.
3. `tik plugins test my_check scene.ma` runs it on a scene in the DCC's batch interpreter,
   with the studio's, the project's and the category's settings.
4. Bump `version` whenever its behaviour changes: each publish version records every plugin
   that ran with its version and the sha256 of its file.
5. Outside access mode `open`, an admin approves the file before it runs for anyone:
   `tik studio approve-plugins`.

### Where plugins load from

In this order; a later scope replaces an earlier plugin of the same kind, DCC and name:
Tik Manager's own (`builtin`), installed packages (the `tik_manager5.plugins` entry point
group), the studio (`<studio folder>/plugins`), the project (`<project>/.tik/plugins`), then
the user (`plugins/` beside the settings file, then each `TIK_PLUGIN_PATH` folder). A plugin
for one DCC goes in the folder's `<dcc>/` sub-folder. Details: [plugins.md](../plugins.md#where-plugins-live).

### Settings

A plugin declares `settings` as a dict; `Setting(default, label=..., choices=...,
from_metadata=...)` adds a label, choices, help and a metadata source. Studios, projects
and categories override the values in Settings; the plugin reads the merged values in
`context.settings` ([plugins.md](../plugins.md#settings)). `no_todo.py` has one.

### Hooks

A hook names the records (`work_version`, `publish_version`) and actions it follows. Its
`pre` runs before a version number is claimed and stops the save or publish with
`self.veto("why")`; a crash in `pre` also stops it. For a publish, a hook is a step of the
workflow (`stage = "before_extract"` or `"after_extract"`) and is pinned in the publish
version's provenance. `post` runs once the record exists; its returned line is shown and
kept in the record's `hooks` annotation, and a failure there never undoes the record.

### Extensions

An extension is TM4's DCC extension without Qt in the DCC: the hub draws the Tools menu and
the bridge runs the plugin inside the DCC (`dcc.extensions` and `dcc.run_extension` on the
sidecar).

- `menu` is the submenu (`"Studio"`, `"Rigging/Checks"`; `""` for the top) and `order` its
  place there.
- `needs_work = True` disables it until the scene is a work version; `available()` can give
  any other reason, shown on the disabled item.
- `needs_capabilities` names DCC handler capabilities (`fps`, `ranges`, `reload`); a DCC
  without them does not list it.
- `confirm` is a question the hub asks first. Overriding `preview()` makes the hub show
  what it would change and ask before `run()`.
- `run(context)` returns the sentence the artist reads, or raises `PluginFailure`.
  `context` has `dcc`, `session`, `scene` (the open work version: `work_name`, `number`,
  ...), `metadata`, `settings` and `project_root`.

Studio extensions go in `<studio folder>/plugins/<dcc>/extension/` or any plugin folder.

## TM4 plugins: the adapter

TM4 validators, extractors and ingestors load unchanged from `<dcc>/validation`,
`<dcc>/extract` and `<dcc>/ingest` in any plugin folder, a TM4 commons included. The adapter
(`tik_manager5.plugins.tm4_adapter`) recognises TM4 classes by shape, never imports
`tik_manager4`, installs stand-ins for TM4's base modules, and wraps each class in a TM5
validator, extractor or ingestor. Its docstring has the full mapping; the main points:

| TM4 | TM5 |
|---|---|
| file name | `name` (and an extractor's `role`) |
| `nice_name` | `label` |
| `state` passed / ignored / failed | `ok` / `warning` / `failed`, `ignorable` kept |
| `autofixable` + `fix()`, `selectable` + `select()` | `fix` and `select` |
| `checked_by_default` | `enabled_by_default` |
| `exposed_settings` | settings per category |
| `state == "unavailable"` | `PluginSkipped` |
| `bring_in` / `reference` | `ingest()` with mode `import` / `reference` |

TM4 extensions build Qt menus inside the DCC and cannot run there; they are listed as
skipped with a note to port them as an `Extension`. `tests/fixtures/tm4_plugins` holds
verbatim TM4 plugins the tests run through the adapter.

## Publish workflows

A workflow is the ordered list of steps a publish runs: validators, extractors and hook
actions, one JSON file per workflow in `<project>/.tik/workflows/<name>.json` (decision
0006, [schema.md](../schema.md#publish-workflows)). Without one, a publish runs every scene
validator, every extractor, then every package validator.

The worked example [review.json](../examples/workflows/review.json) skips the TODO check
when the `stage` metadata is `blocking`, runs the delivery freeze hook as an action, then
writes the notes. Copy it into `<project>/.tik/workflows/`, then:

```
tik workflow init PROJECT review --plugins docs/examples/plugins   # a starter file
tik workflow check PROJECT review --plugins docs/examples/plugins
tik workflow run PROJECT review --plugins docs/examples/plugins --dcc maya --dry-run --metadata stage=blocking
tik workflow select PROJECT review --path Shots/SQ010 --category Animation
tik workflow which PROJECT Shots/SQ010/SH010/anim/Animation
```

A step has `id`, `plugin`, optional `kind` (`validator`, `extractor`, `action`), `after`
(the steps it waits for), one `when` comparison (`{"metadata": "stage", "not_equals":
"blocking"}`; sources `metadata`, `setting`, `context`; operators `equals`, `not_equals`) and
`settings`. `tik workflow check` refuses broken wiring before anything runs. Every publish
version records the workflow's name, version and hash and each step's plugin version and
sha256. `tik workflow format` writes the files in their canonical form, so they diff well in
git. `tik publish --workflow NAME` runs one headless.

## Driving Tik Manager from your own tools

- **The command line.** Every command, subcommand and option:
  [reference/cli.md](../reference/cli.md). Commands print JSON with `--json` where they
  offer it, and exit 0 on success.
- **The sidecar.** `tik sidecar` serves the engine as JSON-RPC 2.0 on `127.0.0.1` with a
  per-launch token. `tik_manager5.sidecar.client.SidecarClient.from_discovery()` finds a
  running one. Every method with its params and result:
  [reference/sidecar-methods.md](../reference/sidecar-methods.md); the transport, errors,
  shared shapes and a curl session: [sidecar-protocol.md](../sidecar-protocol.md).
  `engine.describe` returns the same method list at run time.
- **Python.** `tik_manager5.headless.publish_headless(engine, work_version_id)` publishes
  without a DCC; `tik_manager5.workflows.farm.SubprocessHost` runs a workflow's package
  steps in another process.
- **Dependencies (TM5-175).** A tool that brings a publish version into a scene without a
  Tik Manager integration records it: `Engine.record_ingest(work_version_id, input_id,
  route="my_tool")` (sidecar `work_versions.record_ingest`, `tik deps ingest`), and
  `record_removal` when it takes it out. An extractor that reads a publish version names
  it in its element's meta, `self.element(path, role="cache", inputs=[pv_id])`, so the
  publish lists it. `Engine.dependency_closure(id, files=True, verify=False)` (sidecar
  `publish_versions.closure`, `tik deps closure`) returns every version an id reaches
  and every file they are, for an archive, a hand-over or a farm; `publish_headless` and
  `tik publish` check it first and warn about what is missing. The record shape and the
  rules are in [schema.md](../schema.md#dependencies).

## Keeping the docs true

The two reference pages are generated from the code:

```
python tools/gen_reference.py           # rewrite docs/reference/cli.md and sidecar-methods.md
python tools/gen_reference.py --check   # exit 1 when they are out of date
```

`tests/test_docs.py` fails when a committed page differs from what the code says, and when a
guide links to a file that does not exist. After adding a command, an option or a sidecar
method, run the generator and commit its output; describe a new sidecar method in
`docs/sidecar-protocol.md` too (`tests/sidecar/test_api.py` checks every method is named
there).

## Tests

```
ruff check . && ruff format --check .
pytest -q                                   # the engine, the bridge, the relay, the gateway
QT_QPA_PLATFORM=offscreen pytest -q hub/pytests
```

Engine and bridge code must also pass on Python 3.9. Every store implementation must pass
`tests/store_contract.py`.
