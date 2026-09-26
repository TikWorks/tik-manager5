# Record schema, Phase 1

Every record uses the envelope in `src/tik/core/records.py`: `kind`, `id`,
`parent_id`, `schema_version`, `created_by`, `created_at`, `host`, `body`,
`meta`. Ids are UUIDv7 strings. Paths inside bodies are POSIX-style and
relative to the project root, never absolute.

`meta` is a namespaced bag for studio fields and provenance. The TM4 importer
writes `meta.tm4 = {"id": <int>, "path": <str>}`.

## Kinds and bodies

| kind | parent | body |
|---|---|---|
| `project` | none | `name`, `settings` (dict) |
| `folder` | project or folder | `name`, `folder_type` (`asset`, `sequence`, `shot`, `show`, `season`, `episode`, `level`, `character`, `build`, or a studio type) |
| `task` | folder or project | `name`, `step` (TM4's category: `model`, `rig`, `animation`, ...) |
| `work` | task | `name`, `dcc` |
| `version` | work | `number` (int, claimed), `author`, `derived_from` (version id or null), `scene_path`, `file_format`, `dcc_version`, `thumbnail` (path or null), `notes`, `inputs` (list of publish ids), `workstation` |
| `product` | task | `name`, `product_type` (the stable handle consumers reference) |
| `publish` | product | `number` (int, claimed), `author`, `work_version_id`, `entry` (element role of the entry point), `elements` (list of `{role, path, sha256, size}`), `inputs` (list of publish ids), `notes`, `dcc`, `dcc_version` |
| `annotation` | the target record | `field` (`label`, `status`, `note`, `tag`, `deleted`), `value` |
| `principal` | project | `name`, `principal_type` (`user`, `service`, `external`), `email` |
| `grant` | project | `principal_id`, `scope_id`, `capabilities` (subset of `read_meta`, `read_files`, `write_versions`, `publish`, `review`, `configure`) |

## Annotations

Names, statuses, notes, tags and deletion change over time, so they are
annotation records, one per change. The rule lives in `tik.core.annotations`
(`pick_annotation`); `ProjectIndex` and `LocalCache` both call it.

1. **Actor.** An annotation's actor is the `actor` of the `record.created`
   event that names it. An annotation no event names yet (found only by a
   scan) has actor `<created_by>@<host>`. The engine writes through a store
   whose actor is `actor_for(principal, host)` = `<principal id>@<host>` and
   stamps every record with that same `host`, so for engine writes the two
   are the same string.
2. **Latest per actor.** Within one actor the annotation with the greatest
   event `seq` wins. An annotation with a known `seq` beats one without;
   between annotations with no known `seq`, the greater `(created_at, id)`
   wins (one actor is one machine, so this compares one clock only).
3. **The one value.** Every actor's latest annotation is kept (the hub can
   show them all). When one value must be picked: the annotation whose
   `created_by` equals the target's `created_by`; among several such, or
   when there is none, the lexically greatest record id.

Wall clocks are never compared between actors. `note` is a log: every note
annotation is kept and shown, not just the picked one.

The name a record was created with (`body.name`) is its label until a `label`
annotation replaces it. `deleted` with value `true` is a tombstone; `false`
revives.

## Streams, claims and pointers

| stream | stream id | numbers |
|---|---|---|
| work versions | the work id | `version.body.number` |
| publishes | the product id | `publish.body.number` |

Pointers:

- `latest/<work_id>` holds the latest version id of a work.
- `live/<product_id>` holds the publish id consumers resolve "latest" to.

Pointers are hints. They can always be recomputed from records.

Claim states: `claiming` (number reserved, the DCC is saving or the extractors
are writing), `recorded` (the record exists), `abandoned`. A claim becomes
`abandoned` either because its owner released it (`abandon_claim`, used by
`Engine.abandon_publish` when an extraction fails; the reason goes in
`extra.abandon_reason`, and the claim can no longer be promoted) or because
readers derive it (still `claiming` long after, or a higher number is
recorded). An abandoned number is never reused.

## Presence

"Who has this open." Opening a work (the panel's open, New Work, Version Up)
writes a note; the panel heartbeats it every 60 s and clears it on close. The
hub and panel show "Anil has had this open since 10:02". Presence is advisory:
it never blocks a save, an open or a publish, and a presence failure never
fails an action.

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
| `info` | display fields: `name` (display name), `version_id`, `dcc`, `interval` (seconds between heartbeats) |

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

Work files keep human-readable paths generated by the engine:

```
<project_root>/<folder names...>/<task name>/<step>/<dcc>/<work name>_v<NNN>.<ext>
<project_root>/<folder names...>/<task name>/<step>/publish/<product name>/v<NNN>/<files>
```

Names go through the sanitizer (reserved Windows names, case, NFC) before they
reach the disk. Renaming a record never moves these files.
