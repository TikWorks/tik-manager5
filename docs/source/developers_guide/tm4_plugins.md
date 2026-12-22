# Tik Manager 4 plugins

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

## TM4's DCC helpers

`from tik_manager4.dcc.maya import utils` works inside the DCC without TM4 installed, with
TM4's function names, arguments and results:

| Module | Functions |
|---|---|
| `tik_manager4.dcc.maya.utils` | `get_ranges`, `set_ranges`, `get_scene_fps`, `set_scene_fps`, `keepselection`, `unique_name` |
| `tik_manager4.dcc.houdini.utils` | `get_ranges`, `set_ranges`, `get_scene_fps`, `set_scene_fps`, `set_environment_variable`, `resolve_extension` |
| `tik_manager4.dcc.blender.utils` | `get_ranges`, `set_ranges`, `get_scene_fps`, `set_scene_fps`, `keep_scene_settings`, `get_override_context`, `get_usd_export_kwargs` |

Two results are more exact than TM4's: Houdini Indie gives `.hiplc`, and Blender's fps counts
`fps_base` (29.97, not 30). When TM4 itself can be imported, its own modules are used.

No other TM4 helper is there (`fbx_utility`, `panels`, `tik_manager4.external.fileseq`...). A
plugin that imports one does not load, and its error names the module: port what the plugin
uses of it into the plugin.

The helpers are in `bridge/tik_bridge/tm4_helpers/<dcc>/utils.py`. To add a module, put it there
and in `TM4_HELPERS` of the adapter.

## Extensions

TM4 extensions build Qt menus inside the DCC and cannot run there; they are listed as
skipped with a note to port them as an `Extension`. `tests/fixtures/tm4_plugins` holds
verbatim TM4 plugins the tests run through the adapter.
