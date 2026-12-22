# 0011: Settings at user, project and studio scope

Status: accepted on 2026-10-14 (TM5-85). Amended by 0013: a project bound to a studio this
machine does not know opens read-only.

## Context

Tik Manager 4 has one Settings dialog with three groups:

- **User**: the common folder, the user templates folder, viewer executables (Alembic, USD,
  FBX, image, sequence, video), localization and the password. Stored in the user's
  folder.
- **Project** (admins): preview settings (`preview_settings.json`: thumbnail resolution and
  ratio, playblast HUD and display options, format, codec, CRF, resolution), category
  definitions, metadata definitions and the branching mode. Stored in the project's
  database folder.
- **Common** (admins): category definitions, metadata definitions, users and tracker
  platform settings. Stored in the commons folder every project shares.

A project's definition replaces the common one of the same name; anything the project does
not define comes from the commons, then from TM4's defaults.

TM5 had none of this. The hub kept a per-user `hub.json` (theme, DCC paths, projects root,
bookmarks) that only the theme menu and Set Project changed; an error even told artists to
edit `dcc_executables` by hand.

## Decision

**Three scopes, nearest first: user, project, studio, then the built-in default.** The
sections, their keys, types, defaults and the scopes each is set at are declared in
`tik_manager5.core.settings`; `tik_manager5.engine.settings` reads and writes them and
resolves them. Every resolved value says where it comes from and what each scope sets, so
the hub shows the source and offers a reset, as the metadata editor does.

- **User** settings are the person's own file, `settings.json` next to `hub.json`
  (`TIK_USER_SETTINGS` names another). It is rewritten in place, like `hub.json`: nobody
  else writes it. Sections: `general` (studio folder, user templates folder) and `viewers`.
  The hub's own preferences (theme, DCC executables, projects root, bookmarks) stay in
  `hub.json`; the Settings window edits both.
- **Project** settings are annotations on the project record, field
  `setting.<section>.<key>`. Records stay write-once: a change is a newer annotation, a null
  value unsets the key (it inherits again), the latest change wins and concurrent edits are
  conflicts like any other field (decision 0003). Writing one needs `configure`.
- **Studio** settings are the same annotations on the one `studio` record of the studio
  folder's own store, `<studio folder>/.tik-studio`. The studio folder is TM4's commons
  folder: the user's `general.studio_folder`, else `TIK_STUDIO`. The studio record has a
  fixed id, so two admins setting up a studio folder at once write one record. The store is
  not a project (`.tik-studio`, not `.tik`), so Set Project never lists it. Studio project
  templates are read from `<studio folder>/templates` as well as `TIK_TEMPLATES_PATH`.
- **Fixed keys** (`preview`: TM4's preview settings in snake case) resolve to the nearest
  scope that sets them. **Definitions** (`categories`, `metadata`) merge name by name: a
  project adds a category to the studio's list, or archives one, without copying the list.
  TM4's definitions are the default; a TM4 import's commons and project metadata
  definitions sit between the studio's and the default. A category's definition is
  replaced whole, never merged key by key: a project that defines `Rig` keeps its own
  extracts.
- **Where TM5's defaults differ from TM4's** (`TM5_CATEGORY_EXTRACTS` in
  `core/settings.py`): `Rig` extracts `source`, `rig` and `rig_extras` (TM4: `source`
  only), so a Trigger rig publish carries the session `.tr`, the rig `.mb` and the Rig
  Extras bundle without a settings edit (Arda, 13 Dec 2026). A DCC without those
  extractors leaves them out and says so; Maya's `source` still publishes the scene. A
  TM4 commons import compares against TM4's own defaults (`tm4_default_categories`), so a
  `Rig` the commons never changed is not copied and resolves to TM5's.
- **What reads them.** `metadata.set` types values by the merged metadata definitions. The
  hub's New Task and Edit Task offer the merged categories (archived ones hidden), ticking
  those of the subproject's type, less the ones with `ticked: false` (TM5-194; only "not
  ticked" is stored, so older settings mean what they did). Work versions save their
  thumbnail at `preview.thumbnail_resolution`. Its default stays TM4's 220 x 124: 960 x 540
  was tried and turned down, because every version of every project would pay for it (Arda,
  22 Dec 2026, TM5-195). DCC handlers read the preview settings through
  `settings.get` or `Engine.settings()`. The hub opens published files with the user's
  viewers.
- A studio folder that cannot be reached gives the defaults; it never stops a project
  opening or a save. Reads of the studio store are reused for a few seconds, since it is
  usually on the same slow share as the projects.

## Path roots (TM5-138)

The `paths` section (user, project and studio) lists the projects root as each OS mounts it:
`windows`, `linux` and `darwin`, each a `;`-separated list (`P:/Projects; //server/projects`).
Every scope's aliases count, nearest first, so a user's own mount is tried before the
studio's; this machine's root is the first alias of its OS that exists
(`tik_manager5.core.paths.RootMap`). TM4 stored absolute paths and lost a project when a drive
letter changed or another OS opened it. Now:

- `Engine.context_for_path` finds the open scene through links and every alias, so a scene
  opened from `/mnt/projects/show` is still the work version saved at `P:/Projects/show`.
- The bridge points the DCC at the project on open, Save New Work, save and Increment
  Version (`DccHandler.set_project_context`, TM4's set project): Maya's workspace plus a
  `dirmap` from every other alias, Houdini's `$JOB` plus `HOUDINI_PATHMAP`, Nuke's project
  directory plus a filename filter, Blender's file paths remapped after each load, and 3ds
  Max's project folder. Every DCC also gets `TIK_PROJECT`. What changed shows in the action's
  details; a DCC that cannot set it never stops the open or the save.
- The hub keeps each recent project's id. A project opened at a new path replaces its old
  recent entry, bookmark and last selection; an unreachable one is tried through the path
  roots, then offers "Moved? Locate it...".

Mapping paths inside other DCCs (Substance 3D Painter, Mari, Katana, Gaffer, Krita) and the
local work area (decision 0014's `.tik-local.json`) come with the local work tickets. The DCC
calls above are written from each DCC's documentation and tested against fakes; they are not
yet tried in the real applications.

## Not in this change

- Users management (TM4 `users.json`): in TM5 it is grants and seats; a screen for them
  comes with sign-in (TM5-58).
- Change password: TM5 has no passwords until sign-in.
- Localization (local cache of works and publishes) and the branching mode: TM5 has neither
  feature yet, and a setting that does nothing is not shown.
- Tracker platform settings: with the tracker screens (TM5-89).

## Consequences

- One new record kind, `studio`, used only in a studio folder's store.
- `IndexPort.annotated_fields(target, prefix)` lists a record's annotated fields by prefix
  (both index implementations).
- The engine's `thumbnail_size` defaults to the preview setting instead of a constant.
