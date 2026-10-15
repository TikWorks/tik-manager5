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
  definitions sit between the studio's and the default.
- **What reads them.** `metadata.set` types values by the merged metadata definitions. The
  hub's New Task and Edit Task offer the merged categories (archived ones hidden), ticking
  those of the subproject's type. Work versions save their thumbnail at
  `preview.thumbnail_resolution`. DCC handlers read the preview settings through
  `settings.get` or `Engine.settings()`. The hub opens published files with the user's
  viewers.
- A studio folder that cannot be reached gives the defaults; it never stops a project
  opening or a save. Reads of the studio store are reused for a few seconds, since it is
  usually on the same slow share as the projects.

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
