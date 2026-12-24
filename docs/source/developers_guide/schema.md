# Record schema, Phase 1

## Terminology

Tik Manager 5 uses Tik Manager 4's terms exactly, in code, RPC methods, the CLI,
the hub and these documents:

| term | what it is | record kind |
|---|---|---|
| **project** | the root of a show | `project` |
| **subproject** | a nesting level under the project: assets, a character, a sequence, a shot | `subproject` |
| **task** | a unit of work under a project or subproject, holding categories | `task` |
| **category** | one kind of work in a task (`Model`, `Rig`, `Animation`, ...), in the order they were made | `category` |
| **work** | one stream of scene files for a category in one DCC | `work` |
| **work version** | one saved scene of a work (TM4's Increment Version makes the next one) | `work_version` |
| **publish** | the one publish of a work, named after it, created on its first publish | `publish` |
| **publish version** | one published package of a publish | `publish_version` |

The hierarchy:

```
project
└── subproject (nests: subproject → subproject → ...)
    └── task (also directly under the project)
        └── category
            └── work
                ├── work version
                └── publish (exactly one per work, from its first publish)
                    └── publish version
```

Every record uses the envelope in `src/tik_manager5/core/records.py`: `kind`, `id`,
`parent_id`, `schema_version`, `created_by`, `created_at`, `host`, `body`,
`meta`. Ids are UUIDv7 strings. Paths inside bodies are POSIX-style and
relative to the project root, never absolute.

`meta` is a namespaced bag for studio fields and provenance. The TM4 importer
writes `meta.tm4 = {"id": <int>, "path": <str>}`.

## Kinds and bodies

| kind | parent | body |
|---|---|---|
| `project` | none | `name`, `settings` (dict; `settings.template = {id, name}` when made from a project template, `settings.tm4` when imported) |
| `subproject` | project or subproject | `name`, `subproject_type` (`asset`, `sequence`, `shot`, `show`, `season`, `episode`, `level`, `character`, `build`, `global` for TM4's generic subprojects, or a studio type) |
| `task` | subproject or project | `name` |
| `category` | task | `name` (`Model`, `Rig`, `Animation`, ...; `create_task` makes the first ones, `create_category` adds more) |
| `work` | category | `name` (TM4's constructed name `<task>_<category>_<name>`, or `<task>_<category>` when the typed name is empty), `dcc` |
| `work_version` | work | `number` (int, claimed), `author`, `derived_from` (work version id or null), `scene_path`, `file_format`, `dcc_version`, `thumbnail` (path or null), `notes`, `inputs` (list of publish version ids, and work version ids brought in unprotected), `input_sources` (`{input id: [source, ...]}`: where each input came from, see Dependencies), `stamps: true` when the DCC stamps what it brings in, `workstation`, `scene_sha256` (the saved scene's hash; a save over it records the new one as a `scene_sha256` annotation, so the work version stays sealed), `folder: true` and `scene_files` (`{relative path: [sha256, size]}`) for a folder work version (`<work>_v<NNN>/`, TM5-107), `delivery` (`{source_path, vendor?, received, template?}`) when it was copied in from outside the project (`template: {id, scope, label}` for Work from Template, TM5-149), and `from_publish_version` (publish version id) when it was saved from a publish version's source (work from publish), and `scope: "selection"` when only the DCC's selection was saved (Export Selection as Work, TM5-150), and `ingested_from` (`{path, sha256, host}`: the scene Ingest Version took in, hashed as it was on disk, TM5-155) |
| `publish` | work | `name` (the work's name). One per work; its id is `derived_id(work_id, "publish")`, so concurrent first publishes write the same record and one wins |
| `publish_version` | publish | `number` (int, claimed), `author`, `work_version_id`, `snapshot` (`{source, delivery?}`, a Publish Snapshot or Direct Publish of the work version as it is, TM5-107), `work_version_sha256` (the scene file's hash at publish; the engine refuses a publish whose scene file no longer matches its work version's `scene_sha256`, TM5-106), `entry` (element role of the entry point), `elements` (list of `{role, path, sha256, size}`, plus what each one is: `extension`, the `extractor` that made it, `preview: true` for a playblast or turntable; a folder adds `bundled`, `files` (its file count), `sequence`/`sequences` and `pieces`, each piece with its own `extension`, `files`, `size` and `sha256`, and `pieces_from: "engine"` when the engine made the pieces, one per sequence or file keyed by relative path), `previews` (the preview roles), `thumbnail` and `thumbnail_sha256` (the image kept in the package, `v<NNN>/thumbnail.<ext>`), `inputs` (list of publish version ids), `input_sources` (see Dependencies), `notes`, `dcc`, `dcc_version`, `workflow` when a publish workflow made it (see Publish workflows), and `submission` when it was accepted from the inbox (see External seats) |
| `annotation` | the target record | `field` (`label`, `status`, `note`, `tag`, `deleted`, `subproject_type`, `parent` (subprojects and tasks: where it was moved, TM5-171), `category_order` (tasks: a list of category ids, TM5-171), `task_status` (tasks: `not_started`, `in_progress`, `review`, `retake` or `done`, null clears it; set by the lead, or short of done by the people assigned, TM5-176; a TM5 from before TM5-200 shows `retake` as Not started), `relay` (project only), `ingest` (submissions only, written by the inbox), `scene_sha256` (work versions only, written by a save over one), `purged` (written by a purge, TM5-148), `thumbnail` (`{path, sha256, size, source}` on a work or publish version: the image that replaced its thumbnail, written beside the original, TM5-151), `preview` (`{label, folder, files: [{path, role, sha256, size}], settings, modified}` on a work or publish version: one Create Preview run, in its own folder, TM5-152), `review` (`{state, review, note}` on a work or publish version: how its review stands, see Reviews, TM5-200), `resolved` (`{by}` on a `review_note`: the version that answers it, or null when ticked by hand; `false` reopens it, TM5-200), `hooks` (`{action, ran: [{hook, label, version, sha256, scope, phase, state, message}]}` on a work or publish version: what the post-save or post-publish hooks did with it, written by the engine, TM5-170), `checks` (`{scene_sha256, results: [{plugin, label, state, message, items, fixable, selectable}], issues}` on a work version: what the fast validators found right after a save, advisory, TM5-108), `storage` and `sync_request` (work and publish versions; see Local work), `metadata.<key>`, `tracker.<name>`, `setting.<section>.<key>` (project and studio only), `studio` (project only: its studio binding), `released` (a `studio_project`), `login`, `email`, `initials`, `aliases`, `restricted` (studio people), `acknowledged` (a recovery grant), `promoted`, `live_set` (a publish: the publish version promoted or set live), `tm4_commons` (the studio record: `{commons_id, commons_name, folder}` of the TM4 commons it was imported from)), `value`, `supersedes` |
| `principal` | project, or the studio record (a studio person, decision 0013) | `name`, `principal_type` (`user`, `service`, `external`), `email`, `initials` (studio people). The id is a UUIDv7 that is never reused; `label` renames, `deleted` deactivates (see People, access and studios) |
| `grant` | project, or the studio record | `principal_id`, `scope_id`, `capabilities` (see Capabilities below) and/or `role` (a role name, studio grants); a studio grant also holds `project_id` when its scope is inside a project, and `recovery` (`{os_login, host, reason}`) when `tik studio recover-owner` wrote it |
| `assignment` | task | `principal_id`, `task_id`, `capabilities` (default `read_meta`, `read_files`, `write_work_versions`, `submit`), `inputs` (publish or publish version ids outside the task the assignee may read). Derives its grant on the task; a `deleted` annotation ends it (see External seats) |
| `studio` | none | `name`, `uid` (a random UUIDv7, the studio's identity; decision 0013). The one record of a studio folder's store (`<studio folder>/.tik-studio`), id `01900000-0000-7000-8000-000000000001`; studio settings are annotations on it (see Settings) |
| `studio_identity` | studio | `uid`, `name`. Gives a studio made before decision 0013 its uid once; id `derived_id(studio id, "identity")`, so racing machines write one record and agree |
| `studio_project` | studio | `project_id`, `name`, `roots` (`{windows, linux, darwin}`: where the project was). The studio's acceptance of a bound project, id `derived_id(studio id, "project:" + project_id)`; a `released` annotation unbinds it |
| `submission` | work version | `principal_id`, `work_version_id`, `work_id`, `entry`, `elements` (list of `{role, name, path, sha256, size}`, `path` relative to `<metadata root>/inbox/<submission id>/`), `inputs`, `notes`, `dcc`, `dcc_version`. An external seat's publish, held in the inbox |
| `review` | work version or publish version | `note` (the sender's one line), `media_from` (`preview`, `publish`, `work_version` or `thumbnail`, see Reviews), `preview` (the id of the `preview` annotation sent, or null), `media` (list of `{path, role, sha256, size, first_frame, last_frame, frames, fps}`, one per movie, sequence or still; empty when there was nothing to show), `reviewers` (principal ids; empty: everyone who may review), `open_notes` (ids of the earlier notes the sender ticked as answered). One send for review (TM5-200) |
| `review_note` | review | `text`, `media` (the entry of the review's `media` it is about, from 0; null for the whole version), `media_frame` (the frame in that entry, from 0; null for a still or the whole version), `media_frame_to` (the last frame of a range, or null), `frame` (the scene frame number shown to people, or null), `strokes` (the drawing, see Reviews, or null), `image` (`{path, sha256, size}`: a PNG of the frame with the drawing burnt in, or null), `reply_to` (the id of the note it answers, or null) |

A deleted publish (a `deleted` annotation on it) refuses new publish versions:
the work's publish is never re-created, so revive it to publish again.

## Annotations

Names, statuses, notes, tags and deletion change over time, so they are
annotation records, one per change. The latest change wins, judged by what
each writer had seen (decision 0003). The rule lives in `tik_manager5.core.annotations`
(`resolve_annotations`); `ProjectIndex` and `LocalCache` both call it.

Omitting (TM4's soft hide, TM5-147) is a `status` annotation `"omitted"` on a task, work
or publish; reviving writes `status` null. It is separate from `deleted`, so restoring
never revives. The reason is a `note` "Omitted: <reason>" written right after it by the
same person. The author of a work omits it (and its publish) with `write_work_versions`
(action `omit_own`); a task, or anyone else's work, needs `review`. With the setting
`publish.omitted_closes` the engine refuses new works, work versions and publishes under
an omitted task or work, or on an omitted publish (`Omitted`, a `PermissionDenied`).

Notes (TM5-158) are optional unless the project or studio setting `publish.notes_required`
says `publish` (every publish version needs `body.notes`) or `always` (every work version
too), with at least `publish.notes_min_length` characters. The engine refuses shorter
notes (`NotesRequired`) before a number is claimed, on every path: the hub, a DCC, the
CLI, an ingest.

Deleting (TM5-148) keeps its reason as a note "Deleted: <reason>". The structure needs
`configure`; your own work or work version with nothing published from it needs
`write_work_versions` (action `delete_own`); a publish version, published work and other
people's work need `publish` (`delete_any`). A purge (`tik_manager5.engine.purge`, needs
`configure`) removes the files of a record deleted on its own and everything under it,
and writes `purged` `{at, by, files: [{path, sha256, size, folder}], missing}` on each
work version and publish version it emptied and `{at, by, files: [], versions}` on the
deleted record at the top. A record with `purged` on it or above it cannot be restored.
The records themselves stay, a version's reviews and their notes included; the pictures of
those notes go with the version's previews.

1. **Actor.** An annotation's actor is the `actor` of the `record.created`
   event that names it. An annotation no event names yet (found only by a
   scan) has actor `<created_by>@<host>`. The engine writes through a store
   whose actor is `actor_for(principal, host)` = `<principal id>@<host>` and
   stamps every record with that same `host`, so for engine writes the two
   are the same string.
2. **Latest per actor.** Within one actor the annotation with the greatest
   event `seq` wins. An annotation with a known `seq` beats one without;
   between annotations with no known `seq`, the greater `(created_at, id)`
   wins (one actor is one machine, so this compares one clock only). An
   actor's latest annotation supersedes its earlier ones.
3. **What the writer saw.** `body.supersedes` lists the ids of every actor's
   latest annotation of that (target, field) in the writer's index when it
   wrote (the engine refreshes the index first). The new annotation
   supersedes them. The engine fills it; callers never pass it. Annotations
   without it (written before this rule, TM4 imports) supersede only their
   own actor's earlier ones.
4. **Heads and the one value.** The heads are the actors' latest annotations
   that no annotation supersedes. One head is the value. Several heads are
   concurrent edits whose writers had not seen each other: the field is
   *conflicted* (`index.conflicts(target, field)` lists them, winner first),
   and the lexically greatest record id wins. Ids are UUIDv7, so this roughly
   follows creation time, but it is only a deterministic tie-break every
   reader computes alike, not a claim about which edit came last. The next
   edit by anyone who has seen the heads settles the conflict.

Wall clocks are never compared between actors, and the target's creator gets
no preference. Every actor's latest annotation is kept (the hub can show them
all). `note` is a log: every note annotation is kept and shown, and a note
supersedes nothing.

The name a record was created with (`body.name`) is its label until a `label`
annotation replaces it. `deleted` with value `true` is a tombstone; `false`
revives. A subproject's type is `body.subproject_type` until a `subproject_type`
annotation (subprojects only) replaces it.

A subproject or task sits under its `parent_id` until a `parent` annotation moves it
(TM5-171): the index's `parent_of`, `children`, `lineage` and `ancestors` follow the
annotation (null moves it back), so the tree, metadata inheritance, deletes and
permissions follow the move. Moves made on machines that had not seen each other's can
loop (S1 under S2 on one, S2 under S1 on another): then each record on the loop sits
under the parent it was created under, again until nothing loops, the same on every
machine. Each such move shows as a conflicted `parent` with its one value until someone
keeps one of the moves (the others on the loop go back) or moves one of them again. Paths never do: folders come from the names and the
`parent_id` chain records were created with, and `folder_children` lists what was created
under a record, moved away or not, for folder name collisions. A task's categories are
listed by id until a `category_order` annotation (a list of its category ids) orders them;
ones it leaves out follow by id.

### Dependencies

Every ingest made through Tik Manager is recorded by the engine at the moment it happens
(TM5-175), in any DCC or none, so a version's dependencies never rest on a DCC's stamps
alone (stamps vanish when nodes are merged, flattened or renamed, and some applications
cannot stamp).

- **The ingest record.** `input.<record id>` is an annotation on the work version whose
  scene the ingest went into (the one open): `{state: "in" | "removed", route, mode?,
  role?}`. `route` says how (`dcc.import`, `dcc.reference`, `dcc.ingest_work_version`,
  `dcc.update_input`, `scene_inventory`, `sidecar`, `cli`). Bringing something in writes
  `in`; Scene Inventory > Remove writes `removed`; the latest change wins per input, by
  the annotation rule above (never by wall clock). Only `Engine.record_ingest` and
  `Engine.record_removal` (`tik_manager5.engine.ingests`) write it, with
  `write_work_versions` on the work version (action `annotate.input`) and read access to
  the input. An ingest into a scene that is no work version yet (untitled, or a file
  from outside) is held by the DCC session and recorded on the work version that scene
  becomes (`new_work_version(ingested=...)`).
- **At save.** A new work version's `inputs` are, in order: what the work version it
  derives from stands for (its `inputs`, minus removals recorded on it: `carried`); the
  ingests recorded on that work version since it was saved, and those held for an
  unsaved scene (`ingest`); the DCC's stamps (`stamp`) and the publish versions whose
  elements its files are (`path`). Work from Publish carries the publish version's
  inputs and records the publish version itself as `ingest`. New Work from File records
  the publish version whose element the copied file is. A work version saved with no
  `derived_from` carries nothing. `input_sources` keeps every source that named each
  input. Records saved before TM5-175 read as source `recorded`.
- **Not found in scene.** A work version saved from a DCC that stamps carries
  `stamps: true`. An input it carried or recorded but found neither by stamp nor by path
  is *not found in scene*: it is kept, never dropped silently, and shown so in the
  details, the dependency tree and the Scene Inventory, whose Remove is the way to drop
  it. A DCC that cannot stamp says nothing either way.
- **What a version stands for now.** A work version's tracked inputs are its `inputs`,
  plus the ingests recorded on it after its save, minus the removals (a plain Save over
  it writes no new record). A publish version takes these from its work version
  (`work_version`, or `ingest` for one recorded after the save), plus what an extractor
  read through Tik Manager (an `ExtractedElement`'s `meta["inputs"]`: `extractor`);
  inputs a caller names (an external seat, a script) are `given`. `inputs_of`,
  `out_of_date`, the dependency tree and the closure all read the tracked inputs.
- **The closure.** `Engine.dependency_closure(id)` (sidecar `publish_versions.closure`,
  `tik deps closure`) follows tracked inputs transitively and returns every reachable
  record once, with its files (project-relative and absolute path, sha256, size from the
  records), cycles marked, unknown, deleted and purged inputs reported, unreadable ones
  counted. Index lookups only, unless asked to verify the files.

Out of scope: files a person brings into a scene outside Tik Manager (a texture dragged
in, a reference made by hand to a file that is no publish element) are their own
responsibility. A file that is a publish element is still found by its path.

### Reviews

An artist sends a work version or publish version for review, a reviewer writes notes on
its frames and approves it or asks for a retake (TM5-200, `tik_manager5.engine.reviews`).
A `review` record is one send, a `review_note` one note, and two annotations say how they
stand. A TM5 from before TM5-200 skips and counts the two kinds it does not know.

- **State.** The reserved `review` annotation on the version, `{state, review, note}`:
  `in_review`, `approved`, `retake` or `withdrawn`, the id of the `review` it is about and
  the line written with it. A version with none was never sent. One in review is not sent
  twice; sent again after a decision it gets a new `review`. A decision is changed by
  deciding again, and two at once are a conflict like any other field's.
- **What is sent** is fixed at that moment, so a later preview never changes what a note
  was about. A work version sends a `preview` run, the newest unless another is chosen
  (`media_from: "preview"`); a publish version its own preview elements (`publish`), else
  the newest preview of the work version it was made from (`work_version`); without any,
  the thumbnail as a still (`thumbnail`). `path` is relative to the project root, and a
  sequence is named by its first file.
- **Frames.** A note's truth is `media` and `media_frame`, both counted from 0.
  `first_frame` and `last_frame` come from the preview's `start_frame` and `end_frame`,
  else the first is 1. `frames` and `fps` are read from a movie with ffmpeg; a sequence
  has its file count and no `fps`; a still, or a movie sent without ffmpeg, has neither,
  and notes on it carry no frame. `frame` is `first_frame + media_frame`, or spread evenly
  over the range when the movie has another number of frames (made on twos).
- **Drawings.** `strokes` is a list of `{id, tool, colour, width, points}`: `tool` is
  `pen`, `arrow`, `box`, `circle` or `text` (which adds `text`), `colour` is `#rrggbb`,
  `points` are `[x, y]` from 0 to 1 across the picture and `width` is a fraction of its
  height. `image` is written once, as `<note id>.png` in the `reviews` folder beside the
  version's preview runs.
- **Open notes travel with the work.** A note is open until its `resolved` annotation
  names what answered it. The open notes of a work are those of every version of it and of
  the publish versions made from it, without replies and deleted versions. A reply
  (`reply_to`) is one level deep and never a thing to do. An approval resolves the notes
  still open on that version and the earlier ones. Earlier is by work version number for
  both kinds: a publish version stands at the number of the work version it was made from.
- **Order.** Never by time, which is only shown. A version's reviews follow the
  `supersedes` of its `review` annotations. Notes go by media entry and frame, then by
  author and that author's event `seq`, replies under the note they answer. The queue goes
  by the day (UTC) the sender's machine wrote on the `review`, then the versions that name the
  reviewer, then the tree (labels, then version number).
- **Who.** The version's author sends and withdraws it with `write_work_versions`
  (`review_own`); anyone else needs `review`. Notes and decisions need `review`; the
  version's author replies with `write_work_versions` (`review_note_own`). Nobody decides
  on their own version unless the project setting `review.self_approve` is on. Whoever may
  save versions where a note's version is ticks and reopens it, whoever made that version
  (`resolved_own`); with `review`, any note. The person who wrote a note deletes it with
  `review`, or with `write_work_versions` for a reply on their own version; anyone else's
  needs `create_structure`.
- **The task** moves to `review` when a version is sent and to `retake` on a retake, only
  where the person may move it; an approval leaves it, unless asked to mark it done. With
  `review.approve_promotes` on, approving a publish version also promotes it when the
  reviewer may.

### Conflicts

A conflicted field (rule 4) is shown, not hidden. `index.conflicted_fields()` lists every
conflicted (target, field) of the project, `label`, `status`, `note`, `tag`, `deleted`,
`subproject_type` and `metadata.<key>` alike; `ProjectIndex` and `CacheIndex` give the same
answers. Only a field two or more actors wrote can conflict, so it is cheap.
`Engine.conflicts(record_id=None, subtree=False)` (`tik_manager5.engine.conflicts`) describes them:
for each, the record, the field, every competing value with who wrote it (principal and
machine) and which one is shown, and a sentence such as "Renamed to “Hero” by adam and to
“Villain” by john at the same time; showing “Villain”." The sidecar serves it as
`conflicts.list` and flags conflicted fields on the hub's views; the CLI lists them with
`tik conflicts ROOT [PATH]`.

Resolving changes nothing in the rule: `Engine.resolve_conflict(target, field,
annotation_id)` writes the chosen head's value again as an ordinary annotation through the
annotate path (editing rules and capabilities included). Its `supersedes` lists every head
the writer saw, so the field has one head again. Any other new edit of the field settles it
the same way.

### Editing the structure

Subprojects, tasks and categories are created, renamed, deleted and restored by
people (the hub's tree, `tik create` / `rename` / `delete` / `restore`). The engine
(`tik_manager5.engine.project`) holds these rules for every client, `annotations.set`
included:

- A typed name is non-empty, does not start or end with a space or end with a dot,
  and has none of `< > : " / \ | ? *` or control characters.
- Labels are unique among the **live** siblings of the same kind, compared
  case-insensitively after sanitizing. A new subproject or task also must not land
  on a folder a sibling subproject or task already owns, deleted ones included.
- Renaming writes a `label` annotation. Folders and files on disk keep the name the
  record was created with; nothing moves.
- Deleting writes `deleted: true`. The record and everything under it leave
  listings; nothing on disk is deleted. Restoring writes `deleted: false` and is
  refused while a record above it is deleted or when a live sibling of the same
  kind has taken its label.

### Editing works and versions

Works, work versions and publish versions are edited from the hub too (TM4's
right-click menus), with the same machinery:

- **New Work from File** (`create_work_from_file`, TM4's `create_work_from_path`)
  copies a file in as the next work version through the normal save flow: the DCC
  comes from the extension (`standalone` for files no DCC opens) unless chosen, and a
  live work with that name and DCC gets a new work version instead of a second work.
- A work's label is unique among the live works **of the same DCC** in its category
  and follows the typed-name rules; renaming never moves its folder or files.
- Deleting a work, work version or publish version writes `deleted: true`; restoring
  is refused while anything above it is deleted. A deleted publish version cannot be
  made live or promoted.
- Editing notes writes a `note` annotation on the work version or publish version.
  The record keeps the notes it was saved with; the log is every note annotation, and
  the text shown is the one the rule above picks.

### Metadata

TM4's metadata lives on the project, subprojects and tasks: `fps`, `resolution`,
`start_frame`, `end_frame`, `mode`, `pixel_aspect`, `pre_roll`, `post_roll`,
`pre_handle`, `post_handle`, `lens`, `camera`, `exposure`, `sub_steps`, `colorspace`,
`<dcc>_version` (TM4's `defaults/metadata.json`, same names), `dcc_versions` (a
`{dcc: version spec}` table, TM5-153) and any key a studio adds.

- Setting a key on a record writes one annotation with `field` `metadata.<key>` and the
  value. Setting it again, or unsetting it (`value` null: "not set here, inherit"), is a
  newer annotation; the latest change wins as for every annotation above. Categories,
  works and versions carry none.
- **Inheritance**, as TM4 resolves it: a record sees, for each key, the value of the
  nearest record from itself up to the project that sets it. A shot's `end_frame`
  overrides the project's; a task under the shot inherits the shot's; a category, work or
  version sees its task's. `Engine.metadata(record_id)` returns every key with its value,
  the record it came from, whether this record overrides it, and what it would inherit
  without the override (`tik_manager5.engine.metadata`).
- **Types.** A key TM4 defines is checked against its type (`integer`, `float`,
  `vector2Int`, `combo` with its choices, ...). The definitions are TM4's defaults, then
  the imported commons `metadata.json` and the project's `project_metadata.json`. Other
  keys take any JSON value but null. People type values as text (`25`, `1920x1080`,
  `true`); `tik_manager5.core.metadata.parse_text` reads it by the key's type.
- **DCCs.** Save New Work applies the resolved `fps`, frame range and `resolution` to the
  scene before its first work version is saved. The playback range is
  `start_frame - pre_handle` to `end_frame + post_handle`; the animation range widens it
  by `pre_roll` and `post_roll`; a DCC with one range (Nuke, Blender, 3ds Max) takes the
  range with handles. Publish plugins get the resolved values as `context.metadata`.
- **Pre-flight (TM5-153).** Before Save, New Version, Ingest Version, Save New Work
  and Export Selection as Work, the DCC compares its scene with the metadata
  (`tik_manager5.engine.preflight`): `fps` (with a tolerance), all four frame range
  values, and the running DCC against the version the project pins: `dcc_versions[dcc]`,
  else TM4's `<dcc>_version`, read as a version spec (`2025` and `2025.*` match every
  2025.x; `>=20.5,<21`; `!=2024`; numbers compare numerically, so 20.10 > 20.9). Before
  Load only the version is checked; a work last saved in a newer major version warns.
  The project's `checks` settings (`fps`, `frame_range`, `dcc_version`) say per check
  `warn` (the default: the hub lists it with Fix, the action goes on), `block` (the DCC
  refuses the action before a version number is claimed, until the scene is fixed) or
  `off`. TM4 compared versions as exact strings and its farm and API paths skipped the
  checks; here every caller of the bridge gets the same refusal. The hub also opens a
  work's scene in an installed version the pin allows.
- **TM4 import.** The values on TM4's project root and subprojects
  (`project_structure.json`) and a task's `metadata_overrides` become these annotations
  on the same records.

### Production trackers

A project can be linked to a production tracker (Kitsu, ftrack or Flow Production
Tracking; SyncSketch later) and its structure pulled from it (`tik_manager5.trackers`, decisions 0005
and 0008). Every link is an annotation with `field` `tracker.<name>` (`tracker.kitsu`,
`tracker.ftrack`, `tracker.flow`; a name is lowercase letters,
digits and `_`), so existing records can be linked and the latest change wins as above.
The value is a JSON object, or null to unlink:

| on | value |
|---|---|
| project | `{url, project_id, project_name, push_on_publish, publish_status}`: the server, the tracker project, whether a publish posts to the tracker and which status it sets |
| subproject, task, category | `{entity, id, name, data}`: the tracker entity it mirrors (`root` for the Assets and Shots subprojects, `asset_type`, `asset`, `episode`, `sequence`, `shot`; a category mirrors one tracker `task`, the asset's or shot's task of that task type), its name and its metadata (`start_frame`, `end_frame`, `fps`) at the last sync |
| publish version | `{state, task_id, comment_id, status}` once posted (plus `version_id` for the ftrack AssetVersion or Flow Version it made), or `{state: "pending", task_id, error}` while the tracker could not be reached |

- **No credentials in the project.** Logins come from the environment or the user's
  `trackers.json` (`docs/source/developers_guide/sidecar_protocol.md`, trackers). A link names a server, never a
  login. A sign-in keeps the session the tracker gave back (or an API key) in the OS
  secret store, never a password (TM5-146); "Open in Kitsu / Flow / ftrack" pages are
  built from these links alone.
- **Sync** creates subprojects, tasks and categories through the normal create calls
  (TM4's layout: `Assets/<asset type>/<asset>/<task type>`,
  `Shots/[<episode>/]<sequence>/<shot>/<task type>`), then annotates each with its link. A
  record is found by its link first, then by an unlinked live sibling with the same label,
  so a re-sync never duplicates. It never deletes: entities gone or cancelled on the
  tracker, and records deleted in TM5, are reported. A rename on the tracker becomes a
  `label` annotation (the folder keeps its name), and only when the tracker's name changed
  since the last sync, so a label changed in TM5 stays. Metadata follows the same rule.
- **Capabilities.** Linking (`tracker.<name>` on the project, subprojects, tasks and
  categories) needs `configure`; recording a post on a publish version needs `publish`.
- **Publishing** posts a comment ("Published <work> v003 from Tik Manager (<author>).")
  and the link's status to the tracker task linked to the publish version's category, as
  TM4 does. A tracker failure never fails the publish: the publish version is marked
  `pending` and `tik tracker push` (or the hub's Sync) posts it later.

### Settings

What Tik Manager 4's Settings dialog holds (decision 0011, `tik_manager5.core.settings`). A
setting is resolved nearest first: the user's file, then the project, then the studio, then
the built-in default.

- On the project record and on the studio record, a setting is one annotation with `field`
  `setting.<section>.<key>` and the value; null unsets it there. The latest change wins as
  for every annotation above, and writing one needs `configure`.
- `preview` holds fixed keys (TM4's preview settings: `thumbnail_resolution`, `format`,
  `codec`, `crf_value`, `ffmpeg_path`, the HUD and display options...), each checked
  against its declared type. `thumbnail_resolution` (`[220, 124]`) is what a save captures at
  and what a replacement image is fitted in, up to 4096 a side (TM5-195). Maya's JPEG is
  saved again at quality 85, because playblast ignores its `quality`; Blender renders up to
  four times larger to smooth the edges, its longer side never above 1920 for that. Preview
  extractors get the section as `PluginContext.preview` (TM5-105): Maya's Multi Preview takes its HUDs, viewport, gates and size from them (the
  task's `resolution` metadata and a value set on the category win), and with
  `post_conversion` writes one H.264 mp4 per camera as a `review` element when ffmpeg is
  found (`ffmpeg_path`, then `TIK_FFMPEG`, then `PATH`; `tik_manager5.media`). The hub's
  Play preview opens those videos, one per camera. `checks` (Scene Checks, project and
  studio) holds `fps`, `frame_range` and `dcc_version`, each `warn`, `block` or `off`: the
  pre-flight's policies (TM5-153, see Metadata). `categories` and `metadata` hold definitions, merged name by name across the scopes:
  a category is `{type: "" | "asset" | "shot", archived, ticked?}` (`ticked: false` leaves it
  unticked in New Task; without it, tasks of its type start with it), a metadata key `{type, default,
  enum}` (TM4's types) with optional form rules `min`, `max`, `decimals`, `placeholder` and
  `required` (TM5-165): a value outside them is refused, as a wrong type is. Fixed keys,
  plugin settings (`Setting(23, minimum=0, maximum=51, visible_if={"key": "format",
  "equals": "video"})`) and metadata definitions share one form schema,
  `tik_manager5.core.forms`; `visible_if` (TM4's `disables`) only hides a field in the
  hub, the value still applies. Every fixed key is read by code (a test checks it), so no
  setting the Settings window shows does nothing. `plugins` (Plugin Settings, project and studio, TM5-169) holds
  one definition per plugin name, `{setting: value}` with groups as nested objects; the
  project's entry goes on top of the studio's setting by setting, never replacing it whole.
  `launch` (Launch Profiles, project and studio, TM5-174) holds one definition per profile
  name, `{dcc, version?, env?: {NAME: text}, paths?: {NAME: [folders]}, args?: [text],
  label?}`; the project's profile of a name replaces the studio's. The hub starts the DCC
  with it, and its `version` is the constraint the pre-flight's `dcc_version` check uses
  when the metadata pins none (`tik_manager5.engine.launch.version_constraint`).
  The user's own file holds `general` (`studio_folder`, `user_templates`, `log_level`) and
  `viewers`. `updates` (user or studio, TM5-162: `check` off by default, `automatic`,
  `channel`, `feed`, `pinned`) and `help` (user or studio: `docs_url`, `issues_url`,
  `support_link`) are set by the person or the studio, never per project.
  `viewers` and `projects` (the projects root per OS and the bookmarked projects, each a
  path or `{path, project_id}`) are also set at studio scope (TM5-172): everyone's
  defaults, read live rather than copied once as TM4's `user_defaults.json` was, with the
  user's own on top; a user's emptied bookmark list stays empty. Every project-level
  section is declared with `PROJECT_SCOPES` (project and studio), and a test fails for one
  that is not. The studio folder is the user's `general.studio_folder`, else `TIK_STUDIO`,
  else the installer's `defaults.json` (`tik defaults`).
- Log files (TM5-162) are not records and never part of a project: each kind of process
  (`hub`, `sidecar`, each DCC) writes its own rotating `<kind>.jsonl` in the user's Tik
  folder (`TIK_LOG_DIR` overrides it), one JSON object per line with a per-process
  `session`. The project's event log stays the data audit.
- A publish resolves each plugin's settings in this order, nearest last: the plugin's
  default, the studio's `plugins` entry, the project's, the step's own (the category's
  `settings`, or a workflow file's), the metadata a setting follows, then the artist's
  value for this publish (the Publish window). Metadata reaches a setting only through a
  declared binding, `Setting(None, from_metadata="start_frame")`: TM4 applied any metadata
  key with a setting's name, so a `resolution` key could change a texture size by
  accident. Each step of a publish version's `workflow` provenance lists the values that
  were not the plugin's default under `settings`, each with its `source` (`studio`,
  `project`, `category`, `workflow`, `metadata` with the metadata `key` and the record it
  came `from`, or `artist`). A setting a plugin does not declare, or of the wrong type, is
  not used and the publish says so.
- The studio record lives in the studio folder's own store, `<studio folder>/.tik-studio`, and
  has a fixed id so concurrent first writers create one record.

### Local work

Decision 0014 and `docs/design/local-work.md` (`tik_manager5.localization`). Every work
version and publish version is a central write-once record with a centrally claimed
number; only its file may live on one machine.

- `work_version.body.storage` and `publish_version.body.storage` are `origin` (the project
  folder) or `local` (the author's Local Cache Folder), written once when the version is
  made. Absent means `origin`. The envelope's `host` names the machine that holds a local
  file and `body.author` its owner. `scene_path` and element paths stay project-relative;
  records never hold an absolute or local path.
- `storage` (a reserved annotation on a work or publish version, written only by
  `tik_manager5.localization`): `{state: "origin", sha256, size, machine}` after a verified Send to
  Studio (a publish version also `elements: {role: sha256}`), `{state: "lost", reason}`
  when its owner or a configure holder declares the file unrecoverable (action
  `mark_lost`), `{state: "purged", sha256, size, reason}` after a purge at the studio
  (`purge_files`). The latest change wins; facts beat claims: a file found at the studio
  is reported there whatever the annotation says.
- A save with Cache Work Files in effect claims the number centrally as always, writes the
  scene into this machine's area (the thumbnail still goes to the studio) and writes
  `storage: "local"`. A Local Cache Folder that cannot take it refuses before the claim
  (`LocalCacheProblem`). Send to Studio (`Engine.send`, `send_all`; action `send_version`)
  copies to a hidden temp beside the target, checks size and sha256, links it into place
  without overwriting, and only then writes the `storage` annotation; it is safe to repeat.
  With `send_source_on_publish` a publish sends its source work version too.
- Publishes from local work. While localization is on, a publish is **staged**
  (`publish_staging: local_then_send`, the default): the package is extracted into
  `<area>/.staging/<publish id>/v<NNN>/`, copied beside its place at the studio as a hidden
  folder, every element checked against its sha256 and renamed into place in one step; only
  then are the publish version record written, the claim promoted and `live` moved. A
  failed or killed upload leaves an abandoned number and no record. With Cache Publish Files
  (the policy's and the artist's `cache_publishes`) a publish is **cached**: the package
  stays in `<area>/<package folder>`, the record is written at once with `storage: "local"`,
  `live` does not move, Set Live and Promote refuse it, other machines' `resolve` skips it,
  and tracker posts and other publish hooks wait. Sending it (`Engine.send`) copies the whole
  package the same verified way, writes `storage` `{state: origin, size, elements, machine}`,
  moves `live` forward only, and runs the hooks. Element paths are always project-relative.
  An accepted submission always publishes at the studio.
- The TM4 importer maps a work version or `.tpub` that TM4 localized and never synced
  (its file not in the project) to `storage: "local"`; `meta.tm4.localized` is kept but
  never TM4's absolute `localized_path`. Such a publish version is never made live or
  promoted, and the report lists each one (`localized`) with TM4's cache path.
- What teammates see (TM5-135) comes from records: `storage_state` gives each version a
  badge (Local (not sent), Changed since sent, At studio, On HOST (not sent), Not here yet,
  Lost, Missing) and a sentence; never a local folder or user name of another machine.
  A hub with the project open writes a presence note on the project record (`{user, name,
  host, pid, interval, hub: true}`), so "Adam's hub is open now" is known.
  `Engine.latest_work_version(work_id, reachable=True)` is the newest version this machine
  can open.
- Local Files (TM5-136): Make Available Locally (`Engine.make_available`) copies a version's
  files from the studio into the area, verified by sha256 against the record, and records a
  `pulls` row in `local.sqlite` (`{project_id, record_id, role, origin_size, origin_mtime_ns}`). The
  local copy is read only while the studio's file still has that size and mtime (or the
  studio is unreachable); otherwise the studio's file is read. A save over a version whose
  body says `origin` writes to the studio, never to a pulled copy. Free Local Space
  (`Engine.free_local_space`) lists first and removes only copies the studio holds byte for
  byte, not saved again since their send and not open on this machine; a deleted, never-sent
  version goes only when asked and gets a `storage` `{state: lost}` annotation.
  `verify_local`, `relink_local` and `unsent_report` complete the Local Files page. A
  `purged` annotation (TM5-148) reads as storage `purged`.
- The transfer queue (TM5-137): `jobs` in `local.sqlite` (`{id, project_id, project_root,
  kind: send | pull, record_id, state: queued | running | done | failed | cancelled,
  attempts, next_try, lease_owner, lease_until, bytes_done, bytes_total, error, created,
  temps}`), leased with `BEGIN IMMEDIATE` by the hub's sidecar, DCC bridges and `tik local
  run` (`tik_manager5.localization.queue`). A lease lasts 60 s and progress renews it; a
  job whose worker died is resumed once it lapses, after its partial temps (`temps`) are
  removed. Retries back off 5 s doubling to 10 min with jitter, 6 attempts. `queue_clock`,
  leases and backoff are this machine's clock; nothing is ordered across machines by them.
  Auto-send latest queues a send at each local save (`Engine.queue_transfers`); a DCC
  queues and sends for up to 30 s when it exits (`send_on_close`); the hub works the queue
  every 30 s and, after `send_when_idle_minutes` without input, queues everything of this
  person's. `Engine.unsent_summary` gives the status bar's count, size, oldest age and
  level.
  `LocalCacheTransport` (`tik_manager5.localization.transport`) is the plugins'
  `Transport` in DCC sessions: `ensure_local` reads this machine's copy, or pulls the
  version first with `pull_on_open`; `after_write` queues a send of a local unsent version
  with Auto-send latest (never publish staging).
- `sync_request` (on a work or publish version): `{note}`, Ask to Send. A log like `note`:
  every request is kept, and a send satisfies them all. Needs `read_files`
  (`request_send`).
- `Engine.locate(record_id, role=None)` answers where the file is for this machine:
  `origin`, `local`, `elsewhere` (with host and owner), `not_here_yet` (sent, not synced
  here yet), `lost` or `missing`, the path to read and a sentence.
  `Engine.storage_state(ids)` answers from records alone for lists.
- Each machine's Local Cache Folder holds one area per project,
  `<folder>/<project name>-<last 12 hex of the project id>/`, mirroring the project's
  relative paths, with a `.tik-local.json` marker (`{schema_version, project_id,
  project_name, origin_roots: {host: path}, machine_id}`), and
  `.tik-local/local.sqlite` (the local files DB and transfer queue).
- Settings: `localization` (project and studio) is the policy: `policy` (`off`,
  `optional`, `default_on`, `required`), `cache_works`, `cache_publishes`,
  `publish_staging` (`local_then_send`, `direct`), `send_source_on_publish`,
  `auto_send_latest`, `send_on_close`, `send_when_idle_minutes`, `max_unsent_days`.
  `local_cache` (the user's own file) is the artist's choice: `enabled`, `cache_folder`, `cache_works`,
  `cache_publishes`, `projects` (`{project id: bool}`), `pull_on_open`,
  `cache_limit_gb`. The effective value is the artist's choice clamped by the policy.

## Project templates

What a new project starts with: TM4's New Project "Template" (decision 0009,
`tik_manager5.engine.templates`). A template is not a record; applying one at project creation
(`tik init --template`, `project.create` with `template`, the hub's New Project) writes
ordinary records through the engine's normal create calls:

1. one `metadata.<key>` annotation on the project per template value (typed settings
   replace them);
2. the subprojects, breadth first, each with its `subproject_type` and one
   `metadata.<key>` annotation per value set on it, and its tasks (with their categories);
3. the template's tasks under the project, then TM4's `main` task with every TM4 category:
   `Model`, `Assembly`, `LookDev`, `Rig`, `Animation`, `Layout`, `Lighting`, `Fx`, `Comp`,
   `Temp`, `Garbage`.

The project record's `settings.template` names it. The built-in templates are TM4's:

| id | name | project metadata | subprojects (type, `mode` set on it) |
|---|---|---|---|
| `empty` (default) | Empty Project | none | none |
| `simple` | Simple Project | resolution 1920x1080, fps 25, mode global | none |
| `asset_only` | Asset Project | resolution 1920x1080, fps 25, mode asset | `Assets` (global) > `Characters`, `Props`, `Environment`, `Vehicles` (asset) |
| `asset_shot` | Asset-Shot Project | resolution 1920x1080, fps 25, mode global | `Assets` (global, asset) > the four groups (asset); `Shots` (shot, shot) |
| `asset_sequence` | Asset-Sequence Project | resolution 1920x1080, fps 25, mode global | as `asset_shot` with `Sequences` (shot, shot) |

Every one also makes the `main` task. A subproject's type, when a template does not give
one, is the one the TM4 importer gives the same node (an asset-mode group is `global`, an
asset-mode or shot-mode leaf `asset` or `shot`, a name like `SQ010` says `sequence`).

**Template files.** Studios add templates as `*.json` files in the folders of
`TIK_TEMPLATES_PATH` (`os.pathsep` separated), a person in their own folder
(`%APPDATA%\Tik\templates`, `$XDG_CONFIG_HOME/tik/templates` or
`~/.config/tik/templates`; `TIK_USER_TEMPLATES` names another). User templates replace
studio ones, which replace built-in ones, by id (the file name without `.json`). A file is
one template in TM5's shape:

```json
{
  "schema_version": 1,
  "name": "Studio Episodic",
  "description": "Episodes, and a lookdev task per character.",
  "metadata": {"fps": 23.976, "resolution": [2048, 858]},
  "main_task": true,
  "subprojects": [
    {"name": "Assets", "metadata": {"mode": "asset"},
     "subprojects": [{"name": "Characters",
                      "tasks": [{"name": "lookdev", "categories": ["LookDev"]}]}]},
    {"name": "EP101", "type": "episode"}
  ],
  "tasks": [{"name": "pitch", "categories": ["Layout"]}],
  "settings": {"checks": {"fps": "block"}, "categories": {"Groom": {"type": "asset"}}}
}
```

`main_task` is `true` (TM4's, the default), `false` (none) or `{name, categories,
metadata}`. A subproject takes `name`, `type`, `metadata`, `subprojects` and `tasks`; a
task `name`, `categories` and `metadata`. Or a file is in TM4's shape (`name`, `subs`, and
metadata keys on each node), or is a whole TM4 `structures.json` (one template per key).
Unknown keys, names that cannot be folders, two siblings on one folder, metadata values
that do not match TM4's definitions and invalid JSON are refused with a sentence naming the
file. `settings` (TM5-164) holds project settings, `{section: {key: value}}` as
`tik_manager5.core.settings` declares them at project scope: a new project gets one
`setting.<section>.<key>` annotation each, after its metadata and before its tasks. `tik
templates list|show|save` and `project.templates` list them; `project.save_template` (Save
as Template) writes the open project's subprojects, tasks, metadata and settings for Me (the
user's folder) or the Studio (`<studio folder>/templates`, needs `configure` on the studio;
`tik templates save --studio`). The template manager (`templates.rename`, `.duplicate`,
`.delete`; Settings > User or Studio > Templates in the hub) changes these files; a deleted
one moves to `.trash` in its folder.

## Publish workflows

Which validators and extractors a publish runs, and in what order, is a publish workflow
(decision 0006, `tik_manager5.workflows`). Workflows are project configuration, not records: one
JSON file each, edited by TDs and kept in git or the sync folder with the project.

```
<metadata root>/workflows/<name>.json          the workflow
<metadata root>/workflows/<name>.layout.json   optional editor layout, never hashed
<metadata root>/workflows/_deleted/            workflows deleted in the hub, moved here
```

| key | meaning |
|---|---|
| `schema_version` | `1` |
| `name` | equals the file name: lowercase letters, digits, `_`, `-` |
| `version` | an integer (default 1): raised by one when the hub saves a change, by the TD in a hand-written file |
| `label`, `description` | for people |
| `dcc` | the DCC it is written for, or absent for any |
| `steps` | the ordered list of steps: `{id, plugin, kind?, after?, when?, requires?, produces?, settings?}` |

A step runs after the one listed before it unless `after` names others (`[]`: none). `when`
is one comparison, such as `{"metadata": "mode", "equals": "anim"}` (sources `metadata`,
`setting`, `context`; operators `equals`, `not_equals`).
Files are written with sorted keys, a two-space indent and a final newline; the workflow's
hash is `sha256:` of its canonical JSON (`tik_manager5.core.canonical`).

**Selection.** The `publish_workflow` metadata key (inherited like every metadata key) holds
a workflow name, or `{<category name>: <workflow name>, "*": <workflow name>}`. Unset or
`default` means `default.json` if the project has one, else the built-in default: every scene
validator, every extractor, then every package validator, as before workflows.

**Provenance.** A publish version made by a workflow records it in its body and in its
`manifest.json`:

```json
"workflow": {
  "name": "anim", "version": 3, "hash": "sha256:...", "builtin": false,
  "steps": [{"id": "abc", "kind": "extractor", "plugin": "alembic", "dcc": "maya",
             "version": "2", "api_version": 1, "sha256": "<plugin source sha256>",
             "origin": "entry_point", "state": "ok", "cached": true}]
}
```

A step's `kind` is `validator`, `extractor` or `action`: an action step runs a hook plugin's
`pre` (TM5-170). Every pre-publish hook a workflow does not list is added as an action step
(before the first extractor, or after the last one for `stage = "after_extract"`), so it is
pinned like the rest. `post_hooks` lists the post-publish hooks that run once the publish
version is written, each `{hook, version, sha256, scope, origin, phase}`; what they did is
the publish version's `hooks` annotation.

`state` is what the step did (`ok`, `warning`, `failed` but ignored by the artist, `skipped`
by its condition, by the artist's switch, because a step before it did not run or by the
extract itself while it ran, `unavailable` when its plugin is not loaded in the running DCC;
decision 0019). A `skipped` or `unavailable` step says why in `message`:
`Skipped: metadata stage is "blocking".`, `Switched off for this publish.`,
`Not available in maya.`, or the plugin's own words when the extract skipped itself. The text
is for people: do not parse it, read `state`. Publish versions made before this have no
`message`. `cached` marks a step reused from an earlier, failed attempt (its inputs hash
matched). Publish versions made before workflows, or without the plugin runner, have no
`workflow` key.

Run directories (what each step did, for resuming) are per machine and outside the project
(`TIK_RUNS_DIR` or the user's cache folder); see decision 0006.

## External seats and the inbox

A freelancer (an **external seat**) works on a studio's project through the studio's gateway
and never mounts the share (decision 0007). What makes that work is in the records:

- **Principal.** Each seat is a `principal` record with `principal_type: external`. External
  principals get nothing by default.
- **Assignment.** An `assignment` record under a task names the principal. It derives its
  grant: the listed capabilities on the task and everything below it. `inputs` adds
  publishes or publish versions outside the task the seat may read. Ending it is a `deleted`
  annotation on the assignment (the latest change wins); a new task is a new assignment.
  `GrantPolicy` honours assignments for every principal type.
- **The seat's view** (`tik_manager5.engine.seats`, served by `SeatPolicy`, the gateway's policy): the
  assigned tasks with their categories, works, publishes and publish versions; of the work
  versions and submissions there only the seat's own; the names of the records above each
  task; the inputs the tasks depend on (every publish version listed in the `inputs` of a
  work version or publish version under the task, those the assignment names, and the newest
  and the live publish version of each of their publishes); and the annotations of all of
  these except `tracker.<name>` links and `relay`. Reading needs the record in the view,
  `read_files` a work version or publish version in it; writing (`write_work_versions`,
  `submit`) needs a record under an assigned task whose assignment lists the capability.
- **Capability `submit`.** A seat never has `publish`; its publish is a submission
  (`create_submission` needs `submit` on the work version, which must be the seat's own).

**Submissions.** A `submission` record under the work version holds what the seat sent; the
files are held outside the project tree, in the inbox:

```
<metadata root>/inbox/<submission id>/package/<role>/<file name>
```

Its state is the `ingest` annotation on it, an object `{state, by, reason?, validation?,
publish_version_id?}`; the latest change wins as for every annotation. Only `tik_manager5.inbox` writes
it (`annotations.set` refuses the field). States:

| state | meaning |
|---|---|
| `submitted` | the record exists and nothing has written a state yet |
| `quarantined` | the gateway checked the files against the seat's hashes and holds them (the default on arrival); also after a failed validation, with its report |
| `validated` | the category's publish workflow ran over it on a studio machine and passed; `validation.files` pins the hashes it checked |
| `live` | accepted: a publish version made through the normal publish path records it (`body.submission`); a publish version naming the submission makes it live even before its `ingest` says so. Final |
| `rejected` | turned down with a `reason` the seat sees. Final |

Validating, accepting and rejecting need `publish` on the submission (`annotate.ingest`). An
accepted publish version keeps the seat as its `author` and records
`body.submission = {id, submitted_by, submitted_by_name, accepted_by, validated_by}`; its
`created_by` is whoever accepted it. Tokens, sessions and the gateway's audit log are the
gateway's own state, never records (decision 0007).

## People, access and studios

Decision 0013 and `docs/design/people-access-studios.md`. Every change below is a write-once
record or annotation, attributed and ordered by (actor, seq) like the rest.

**The studio.** `<studio folder>/.tik-studio` holds one `studio` record with a random `uid`
and a `name`. It is created only on purpose (`tik studio init PATH --name`, the hub's
Create studio here, `tik studio import-tm4`); writing a studio setting to a folder with no
studio raises `StudioNotFound`, and reading a studio folder never writes. A studio from
before the uid gets it once from its `studio_identity` record. A rename is a `label`
annotation on the studio record. Nothing per user is written there.

**Known studios.** `studios.json`, next to the user's settings file, lists the studios this
machine has opened, most recent first: `{studios: [{uid, name, folders: {windows, linux,
darwin}, last_seen}]}` (`tik_manager5.engine.studios.KnownStudios`). A studio joins it only
after its folder opened and its uid was read. `general.studio_folder` stays the default
studio (the one personal projects and new projects use). `TIK_STUDIO` overrides the default
for one process and is never saved.

**The studio lock.** A project is bound to its studio from both sides:

- project side, a `studio` annotation on the project record: `{uid, name, roots}` (`roots`:
  where the studio folder was, per OS), or null for a personal project (TM4's
  unrestricted). It is a hint: it finds the studio.
- studio side, a `studio_project` record under the studio record. It is the authority: a
  known studio that lists the project binds it whatever the project's own annotation says,
  and a `released` annotation (true) on it unbinds the project.

After a release the project's own `studio` annotation still names the studio, so the project is
bound but unconfirmed. The studio's roles, grants and access mode no longer apply: the
project's own `access.mode` (open unless it sets one), roles and grants do, and its creator owns
it. The studio's other settings, templates and people still resolve, and a machine that cannot
find the studio still opens the project read-only. The release never writes the project. Making
it personal as well (`Engine.bind_studio(None)`) is a separate choice: with no studio to name
its people, a login no longer matches the person id in the records it wrote before. Accepting
the project again (`Engine.bind_studio(studio)`, needs `create_project`) restores the binding
with the grants it had, and so does undoing the release from the studio alone
(`engine.studios.take_back`, needs `manage_access`): `released` becomes false, and the project
is not written.

The engine picks a studio per project (`Engine.studio()`): an explicit one; the known
studio that accepted the project; the known studio the `studio` annotation names (found by
uid, then through its roots); `TIK_STUDIO` (refused when its uid differs from the binding);
the default studio for a personal project. A project bound to a studio this machine does
not know opens read-only until Locate studio is given a folder with the matching uid.

**People.** Studio people are `principal` records under the studio record. Annotation
fields on them: `login` (a list of casefolded OS logins, `DOMAIN\user` kept as it is),
`email`, `initials`, `aliases` (older ids that are this person too: a bare login,
`tm4:<name>`, a project principal id), `restricted` (true: only their grants, never the
member role), `label` (a rename) and `deleted` (deactivated; false reactivates). Live names
and every login are unique case-insensitively. No password or hash is ever stored.

**Identity.** `tik_manager5.engine.identity.resolve` is the one identity source for the
hub, sidecar, CLI and bridge. The login is read from the process token (`pwd` on POSIX,
`GetUserNameExW` on Windows), never from `USERNAME`, `LOGNAME` or `USER`. A login bound to
a person acts as that person (`created_by` is the person id); an unknown login is a
newcomer `login:<login>` with the studio's `access.newcomer_role`; a personal project keeps
the casefolded login as the id. `TIK_USER` and the sidecar's `principal` are honoured only
in open mode, or for a service principal that holds `act_for`; every record written then
carries `meta.identity` (`{login, host, source, acting_for?}`: who really wrote it). The
sidecar takes RPC `principal` and `policy` as given only when started with `--test-mode`
(`policy` also with `--service`). A deactivated person's login is a newcomer again.
`Principal.is_me(author)` accepts the id and every alias, so work versions saved before a
person existed stay theirs.

**Capabilities.** `read_meta`, `read_files`, `write_work_versions`, `publish`, `submit`,
`review`, `create_structure` (create, rename, restore subprojects, tasks and categories,
delete empty ones), `delete` (other people's works and work versions), `delete_nonempty`
(structure holding works or publishes, publishes and publish versions, purge), `promote`
(promote and set live), `assign`, `manage_settings`, `manage_access`, `manage_integrations`,
`create_project` and `act_for`. `configure` stays as an alias for the admin group
(`create_structure`, `delete`, `delete_nonempty`, `promote`, `assign`, `manage_settings`,
`manage_access`, `manage_integrations`, `create_project`), so older grants keep their meaning.

**Roles.** The `roles` settings section (studio and project, definitions merged by name)
holds `{label, capabilities, description}` per role. A studio project uses only the
studio's: artists can write the project store, so its `roles` apply to personal projects
alone. The presets reproduce TM4's levels:

| role | TM4 | capabilities |
|---|---|---|
| `observer` | level 0, Observer | `read_meta`, `read_files` |
| `artist` | level 1, Generic | observer + `write_work_versions`, `publish` |
| `lead` | level 2, Experienced | artist + `create_structure`, `review`, `assign` |
| `supervisor` | | lead + `promote` (TM4 left promote to admins) |
| `admin` | level 3, Admin | lead + `delete`, `delete_nonempty`, `promote`, `manage_settings`, `manage_integrations`, `manage_access`, `create_project` |
| `owner` | | admin's, and the only role that grants `owner` or edits roles |
| `external` | | nothing; rights come from assignments |
| `tik-farm` | | `read_meta`, `read_files`, `write_work_versions`, `publish`, `act_for` |
| `tik-tracker-sync` | | `read_meta`, `read_files`, `create_structure`, `manage_integrations` |

**Grants.** A studio grant gives a role (or capabilities) on its `scope_id`: the studio
record (every project the studio accepted), or a project, subproject, task or category
(with `project_id`). Rights are resolved when checked, so a role edit applies at once.
Revoke is a `deleted` annotation; a role change writes the new grant and revokes the old.
Assignments still derive rights, capped to `read_meta`, `read_files`,
`write_work_versions`, `submit`, `publish` and `review`. Engine rules: every studio keeps
one live owner; nobody edits their own grants or deactivates themselves; you grant only
what you hold there, and only owners grant `owner` or `manage_access`. Whoever creates a
studio gets the owner grant in the same operation (a founder person with a derived id, so
two machines founding the same folder agree). Creating a project in a studio writes its
creator an owner grant on that project (`creator_grant_id(project_id)`); a personal
project's owner is simply its `created_by`. Grants written in a studio project's own store
are capped like assignments: only the studio's own records can give admin rights. `tik
studio recover-owner` writes an owner grant with `recovery`; an `acknowledged` annotation
(true) on it by another owner clears the banner.

**Access mode.** The `access` settings section (studio and project): `mode` (`open`,
`guardrails` or `enforced`), `newcomer_role` (default `artist`), `member_role` (default
`artist`). The studio's mode is a floor: a project may raise it, never lower it. `open`
allows everything (personal projects, solo work); `guardrails` checks roles, grants and the
ownership rules in every local engine ("prevents mistakes, not a lock"); `enforced` opens
local engines read-only, since the gateway or server is the only writer.

**From a TM4 commons** (TM5-126, `tik studio import-tm4 COMMONS`, the hub's Settings >
Studio > Import a TM4 commons...). The commons folder becomes the studio by default (`--into`
picks another; an existing studio is added to). Its `category_definitions.json`,
`metadata.json` and `preview_settings.json` become `categories`, `metadata` and `preview`
studio settings, only where they differ from the defaults and each value checked; what TM5
has no place for is listed as a note, never guessed. Structures beyond TM4's five go to
`templates/tm4_structures.json`. `management_settings.json`'s `commons_id` goes in the
studio record's `meta.tm4: {commons_id, commons_name, folder}` (a studio that already
existed gets a `tm4_commons` annotation instead). `users.json` becomes people: the name,
initials, email and level only (the password hash is never read), TM4's level as a studio
role grant (0 Observer, 1 Artist, 2 Lead, 3 Admin), aliases `NAME` and `tm4:NAME` so the
work they made in TM4 shows their name, and a proposed login (`John Smith` ->
`john.smith`) bound only when the admin confirms it (`--login NAME=LOGIN`,
`--accept-proposed-logins`). A confirmed login that is already a person's (the founder's,
usually) matches that person instead of adding one. TM4's four seeded accounts (Admin,
Experienced, Generic, Observer at their seeded levels) arrive deactivated with no alias, so
their work reads "unknown (TM4: Generic)". Person ids derive from the commons id and the TM4
name: re-running adds only what is new. Then `tik import-tm4` binds a TM4 project the way TM4
had it: locked to a commons (`commons_id` in its `project_settings.json`) means bound to the
studio imported from that commons and accepted by it; unrestricted means personal; a commons
no known studio came from is reported ("import it first"), not guessed.

**Plugin approval.** The `plugin_approval` studio settings section (definitions): one entry
per approved plugin file, keyed by its sha256, `{file, scope}` (the path inside the plugin
folder, `studio` or `project`). Outside access mode open a studio or project plugin file is
imported only when its hash is there (`tik_manager5.plugins.folders`); the user's own folders
and installed packages are theirs. Writing it needs `manage_integrations`.

**Read-only publish files.** `publish.write_protect` (project and studio, default on): once a
publish version's files are hashed, every file of its package (each file of a folder
element, the manifest and the thumbnail) loses its write bits; on Windows that is the
read-only attribute. Folders keep theirs. Purge and the LIVE/PROMOTED folders remove them
anyway; `tik verify` notes packages whose files became writable again.

**History.** Every change to a record is an annotation, so `Engine.history(record_id)`
(sidecar `records.history`, the hub's History...) lists the record's creation and then its
annotations in causal order: each actor's (`created_by@host`) own order, and a change after
the ones it `supersedes`; never by wall clock across machines. Two changes of the same field
neither of which superseded the other are marked concurrent.

## Streams, claims and pointers

| stream | stream id | numbers |
|---|---|---|
| work versions | the work id | `work_version.body.number` |
| publish versions | the publish id | `publish_version.body.number` |

Pointers:

- `latest/<work_id>` holds the latest work version id of a work.
- `live/<publish_id>` holds the live publish version of a publish. Every publish moves
  it forward to the new publish version; Set Live (`set_live_publish_version`, TM4's
  Set Live) points it at any publish version, forward or back, until the next publish.
  Consumers resolve through it by default; while it names a deleted publish version
  they get the newest one left.
- `promoted/<publish_id>` holds TM4's promoted publish version, set by
  `promote_publish_version` to any publish version of the publish, forward or
  back. Consumers may resolve through it instead (`via="promoted"`).

`latest` is a hint: it can always be recomputed from records. So are `live` and `promoted`
(TM5-125): Promote and Set Live first write a `promoted` or `live_set` annotation on the
publish, `{publish_version_id, number, latest_number, reason}` (who, from which machine, why;
latest change wins, conflicts shown), and only then move the pointer. A pointer a sync
folder lost or reverted is rebuilt from them (`tik verify --repair-pointers`): `promoted`
from the latest `promoted`; `live` from the latest `live_set`, moved on to a publish version
numbered above its `latest_number` (published or sent after it: cached publish versions not
yet sent are left out of it), as `publish.auto_live` would have.
A pointer with no annotation behind it (an import, an older project) is left as it is.
Promote and Set Live need `promote` (Supervisor and up).

### Claiming through a relay

A project can name a relay (decision 0004): a `relay` annotation on the project record whose
value is the relay's address (`http://host:port`), or null to stop. The latest change wins as
for any annotation, and every engine reads it again before each claim. The relay's shared
secret is never in a record; each machine keeps it in its own settings file
(`tik_manager5.relay.local`).

With a relay, `Engine` claims a number in three steps (`tik_manager5.engine.numbering`):

1. Ask the relay for the next number of the stream (`claim(stream, owner_token, hint,
   request_id)`). `hint` is the highest number this machine's claim files show, so the relay
   starts above claims made before it or in offline mode. Retries reuse the `request_id` and
   get the same number back.
2. Write the claim file `v<NNNNN>.claim` with that number, exactly as without a relay. Its
   `extra.relay` is `"issued"`. If a claim file already holds the number (claimed offline
   elsewhere and synced here), the relay's number is given back (`abandon`) and step 1 runs
   again above both.
3. Everything else (the record, `promote_claim`, pointers) is unchanged. Readers never ask
   the relay; the folder layout is the same with or without one.

When the relay does not answer, the claim fails (`RelayUnreachable`) and nothing is written:
there is no silent fall back to claim files. Offline mode (`tik relay offline ROOT on`, per
machine) claims with claim files alone and marks them `extra.relay = "offline"`; on a sync
folder that can produce duplicates again, which the conflict-copy detection reports.
`abandon_claim` through the engine also tells the relay, when it is reachable.

Claim states: `claiming` (number reserved, the DCC is saving or the extractors
are writing), `recorded` (the record exists), `abandoned`. A claim becomes
`abandoned` either because its owner released it (`abandon_claim`, used by
`Engine.abandon_publish` when an extraction fails; the reason goes in
`extra.abandon_reason`, and the claim can no longer be promoted) or because
readers derive it (still `claiming` long after, or a higher number is
recorded). An abandoned number is never reused.

## Presence

"Who has this open." Opening a work (Load, Save New Work, New Version) writes a note.
While a hub is attached to the DCC, the DCC's sidecar keeps the note on the open scene,
also one opened with the DCC's own File > Open, and heartbeats it every 60 s from its own
thread (`tik_bridge.scene_presence`). An untitled scene, or one outside the project, clears
the note; so do closing the hub and closing the DCC. ZBrush runs Python only while a button
does, so there only the actions write the note and nothing refreshes it. The hub shows
"Adam has had this open since 10:02". Presence is advisory: it never blocks a save, an open
or a publish, and a presence failure never fails an action.

Notes are not records: they are small documents each actor replaces in place.

```
<metadata root>/presence/<work_id>/<actor>.json
```

Each actor writes only its own note, by atomic replace (temp file, then
rename), so no lock is needed. Two DCCs of one actor on one workstation share
the note; the last write wins.

| field | meaning |
|---|---|
| `user` | principal id |
| `host` | workstation name |
| `pid` | writer's process id |
| `since` | when this open began, writer's wall clock (ISO-8601 UTC), display only |
| `heartbeat_at` | when the note was last written, writer's wall clock, display only |
| `beat` | write counter: 1 on open, +1 on every heartbeat |
| `info` | display fields: `name` (display name), `work_version_id`, `dcc`, `interval` (seconds between heartbeats) |

A new open replaces the note (`beat` 1, fresh `since`); a heartbeat keeps
`since` and bumps `beat`.

**Liveness rule.** Readers never compare their clock with the writer's to
decide whether a note is live. Each reader (`PresenceTracker`, one per engine)
remembers per note the `(beat, heartbeat_at, since)` it last saw and when it
first saw it, on its own monotonic clock:

- **live**: the reader saw the note change, and the last change is younger
  than the liveness window (3 x the writer's `interval`, 180 s by default) on
  the reader's monotonic clock;
- **assumed**: the reader has not watched a full window yet, and the writer's
  `heartbeat_at` is within 10 minutes of the reader's wall clock. This is the
  one cross-machine clock comparison, a display fallback for the first sight
  only; the window is generous so ordinary skew cannot flip it, and it hides
  notes left behind by a crash;
- **stale**: anything else: the note stopped changing for a full window while
  the reader watched, or it was first seen with a `heartbeat_at` more than
  10 minutes old.

Live and assumed notes are shown; stale ones are hidden (the hub may list them
as "probably closed"). A reader that polls less often than the window still
sees a live writer as live, because every poll sees a new `beat`.

## Events

The engine appends one event per record it writes: `type = "record.created"`,
`record_id = <id>`, `payload = {"kind": <kind>, "parent_id": <id or null>}`.
The cache uses events to catch up without rescanning records.

## Work files on disk

Work files keep human-readable paths generated by the engine, in TM4's
layout:

```
<project_root>/<subprojects...>/<task>/<category>/<dcc>/<work>/<work>_v<NNN>.<ext>
<project_root>/<subprojects...>/<task>/<category>/<dcc>/thumbnails/<work>_v<NNN>_thumbnail.jpg
<project_root>/<subprojects...>/<task>/<category>/<dcc>/previews/<work>_v<NNN>/<run>/<files>
<project_root>/<subprojects...>/<task>/<category>/<dcc>/previews/<work>_v<NNN>/reviews/<note id>.png
<project_root>/<subprojects...>/<task>/<category>/<dcc>/publish/<work>/v<NNN>/<files>
<project_root>/<subprojects...>/<task>/<category>/<dcc>/publish/<work>/v<NNN>/manifest.json
```

`<work>` is the work's constructed name (`anim_Animation_main`), so a work
version file reads `anim_Animation_main_v003.ma`. `publish`, `thumbnails` and
`previews` are reserved work folder names. Names go through the sanitizer (reserved
Windows names, case, NFC) before they reach the disk. Renaming a record never
moves these files.

Where this differs from TM4:

- Each publish version is its own `v<NNN>/` folder with a `manifest.json`
  (roles, sizes, SHA-256); TM4 writes publish files flat into
  `publish/<work>/`, next to its `.tik` database. The manifest also keeps each
  folder element's per-file hash tree (`files: {<role>: {<relative path>:
  [sha256, size]}}`), so `verify` names the file that changed, went missing or
  was added. The publish's thumbnail is copied into the folder too
  (`thumbnail.<ext>`), so the package carries everything that describes it.
- Thumbnails live in the project tree next to the DCC folder; TM4 keeps them
  in its database folder.
- TM4 keeps work and publish metadata in per-work JSON files; TM5 keeps
  write-once records and moves `live/` and `promoted/` pointers.
