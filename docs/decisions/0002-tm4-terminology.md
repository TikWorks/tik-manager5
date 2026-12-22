# 0002: Tik Manager 4's terms and layout

Status: accepted on 2026-09-26.

## Decision

TM5 uses TM4's eight terms exactly, everywhere: record kinds, engine and RPC
methods, the CLI, the hub, the DCC panel and the documents. The terms and the
hierarchy are defined once, in `docs/source/developers_guide/schema.md` (Terminology).

| before | now |
|---|---|
| folder, `folder_type` | subproject, `subproject_type` |
| `task.body.step` | category, its own record kind under a task; a work's parent is a category |
| version | work version (`work_version`) |
| product (many per task, named by the artist) | publish: exactly one per work, named after the work, created on the work's first publish |
| publish | publish version (`publish_version`) |

What follows from it:

- `create_task(parent, name, categories)` makes the task's first categories, in
  order; `create_category` adds more.
- A work's name is TM4's constructed name, `<task>_<category>_<name>`.
- The publish record's id is derived from its work's id, so two machines
  publishing a work for the first time at once write the same record: the
  store's exclusive create lets one win and the other reads the winner.
- A publish has two pointers: `live/` (the newest publish version, forward only)
  and `promoted/` (TM4's promote, set to any publish version). Consumers resolve
  through either.
- Files on disk follow TM4's layout (`docs/source/developers_guide/schema.md`, Work files on disk).
- DCC stamps (`tikPublishVersionId`, `tikPublishVersionNumber`, ...) use the new
  names; the TM4 importer maps TM4 objects one to one.
- The sidecar protocol went to version 2; the local cache schema to version 3.

## Differences from TM4 that remain

- Each publish version is its own `v<NNN>/` folder with a `manifest.json`.
- Thumbnails live in the project tree, not in TM4's database folder.
- `live` and `promoted` are pointers beside write-once records, not fields
  rewritten in a JSON file.
- A deleted publish refuses new publish versions until it is revived; TM4 has
  no separate publish object to delete.
- TM4 subprojects with no type import with `subproject_type = "global"`.

## Cost of changing

No data migration was written: projects made before this change must be
re-imported or re-created. Renaming again would touch every layer, as this one
did.
