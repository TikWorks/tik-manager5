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

TM4 extensions build Qt menus inside the DCC and cannot run there; they are listed as
skipped with a note to port them as an `Extension`. `tests/fixtures/tm4_plugins` holds
verbatim TM4 plugins the tests run through the adapter.
