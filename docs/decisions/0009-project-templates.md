# 0009: Project templates: TM4's structure templates, written as ordinary records

Status: accepted on 2026-10-10.

## Context

Tik Manager 4's Create New Project dialog has a "Template" choice. The templates are the
entries of the commons' `structures.json`, which TM4 copies from `defaults/structures.json`
on first run:

| TM4 key | name | what it holds |
|---|---|---|
| `empty` | Empty Project | nothing (the default choice) |
| `simple` | Simple Project | `resolution` 1920x1080, `fps` 25, `mode` global |
| `asset_only` | Asset Project | the same settings with `mode` asset; `Assets` with `Characters`, `Props`, `Environment`, `Vehicles` |
| `asset_shot` | Asset-Shot Project | `mode` global; `Assets` (`mode` asset) with the four groups, and `Shots` (`mode` shot) |
| `asset_sequence` | Asset-Sequence Project | as Asset-Shot, with `Sequences` (`mode` shot) in place of `Shots` |

Each entry is a `project_structure.json` root: metadata keys on the root and on each
subproject, nested subprojects under `subs`. Picking one also fills the dialog's root
properties with its metadata. `Main.create_project` writes the structure, then always adds
one task, `main`, under the project root with every key of the project's category
definitions: TM4's defaults are `Model`, `Assembly`, `LookDev`, `Rig` (type asset),
`Animation`, `Layout`, `Lighting`, `Fx`, `Comp` (type shot), `Temp` and `Garbage` (any
type; `Garbage` ships `archived`). A studio adds templates by editing the commons'
`structures.json`, or with "Set Project as A Structure Template" (`Main.
add_project_as_structure_template`), which copies the open project's structure (subprojects
and their metadata, without ids; tasks are not part of it) into the commons under a name.

TM5's New Project made an empty project: TM4's templates were not part of it.

## Decision

**Templates are data; applying one writes ordinary records.** `tik_manager5.engine.templates` reads
templates and applies one through the engine's normal calls: `set_metadata` for the
project's values, `create_subproject` breadth first (with `set_metadata` for each one's
values), `create_task` for the tasks, then the `main` task. No store operation was added and
nothing is updated: a template-made project is indistinguishable from one a person built by
hand, apart from `project.body.settings.template = {id, name}`, which records what it was
made from. Applying is refused before anything is written when a template does not check out
(names, sibling collisions, metadata values by TM4's definitions).

**The built-ins are TM4's five, key for key.** Same ids, names, metadata and subprojects as
TM4's `defaults/structures.json` (kept in TM4's own shape in the module and read by the
same reader as a studio's TM4 file). The default choice is TM4's: Empty Project.

**The `main` task, as TM4 makes it.** Every template gets a `main` task under the project
root with TM4's eleven default categories in TM4's order, `Garbage` included (TM4 lists every
definition key, archived or not). A TM5-shaped template can name another task and other
categories (`"main_task": {"name": "admin", "categories": ["Temp"]}`) or turn it off
(`"main_task": false`). `tik init` and `project.create` without a template still make an
empty project, as before; the hub always sends a template (Empty Project by default), so a
project made in the hub matches one made in TM4.

**Subproject types follow the TM4 importer.** TM4 has no subproject types, only the inherited
`mode`; TM5 subprojects have a `subproject_type`. A template subproject without an explicit
`type` gets the type the TM4 importer gives the same node (`infer_subproject_type`): a name
like `SEQ_010`/`SH0010`/`EP101` says it; an asset-mode leaf is `asset`, an asset-mode group
`global`; a shot-mode leaf is `shot`; anything else `global`. So `Assets` is `global`, the
four groups `asset`, and `Shots`/`Sequences` `shot`, exactly what importing a TM4 project
made from that template gives (a test checks it). `mode` itself stays metadata, where TM4
keeps it.

**Where studios put their own.** Built-in, then studio, then user; a later template with the
same id replaces an earlier one (so a studio can redefine `asset_shot`, as editing TM4's
commons does):

- studio: `*.json` in each folder of `TIK_TEMPLATES_PATH` (the commons' counterpart);
- user: `*.json` in `%APPDATA%\Tik\templates`, `$XDG_CONFIG_HOME/tik/templates` or
  `~/.config/tik/templates` (`TIK_USER_TEMPLATES` names another folder).

A file holds one template in TM5's shape (`name`, `description`, `metadata`, `subprojects`
with `type`/`metadata`/`subprojects`/`tasks`, root `tasks`, `main_task`) or TM4's (`subs`,
metadata keys on each node), or is a whole TM4 `structures.json` (one template per key), so
a studio's TM4 commons file works as it is. Its id is the file name (or the TM4 key). A file
that cannot be read is listed with a plain sentence (file, line, what is wrong) and never
hides the others; asking for it gives that sentence.

**Save as template**, as TM4's: `tik templates save`, `project.save_template` and the hub's
Projects menu write the open project's live subprojects (labels, types, the metadata set on
each) and its own metadata to the user's folder. Tasks are not kept, as in TM4; a project
made from it gets the `main` task. An existing name is refused unless replacing is asked
for.

**No project-local templates.** A template is picked before the project exists, so a folder
inside a project cannot offer one; the user and studio folders cover TM4's commons.

## Consequences

- The New Project dialog lists the templates with a preview of the tree (subprojects with
  their types and `mode`, tasks with their categories) and fills the project settings from
  the template, as TM4 fills its root properties. A setting typed there replaces the
  template's; a setting emptied drops it.
- Records only: the store contract, the relay, sync and the latest-change-wins rule need
  nothing new. Metadata values from a template are annotations like any other.
- Departures from TM4: subproject types (TM4 has none); templates may also hold tasks under
  subprojects and the root, and a different or no `main` task; templates live in files per
  template rather than one `structures.json` (which is still read); the user folder exists
  besides the studio one.
