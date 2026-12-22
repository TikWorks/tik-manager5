# 0005: Production trackers: a port, links as annotations, Kitsu first

Status: accepted on 2026-10-10.

## Context

Phase 2 of the roadmap asks for Kitsu, Flow (ShotGrid), ftrack and SyncSketch sync. Tik
Manager 4 already has a Kitsu sync (`tik_manager4/management/kitsu/main.py`, on top of
`management_core.ManagementCore`). Studios moving from TM4 expect TM5 to do the same:

- Link a project.
- Pull asset types, assets, sequences and shots into subprojects and tasks, with Kitsu task
  types as categories.
- Post a comment and a status when a publish is made.

TM5 adds three constraints TM4 did not have:

- Records are write-once.
- Many machines write to the same project without a server.
- Nothing may be ordered by wall clock.

## Decision

**A tracker port.** `tik_manager5.trackers.port.TrackerPort` is everything sync and push need from a
tracker:

- `connect` and `projects` (TM4's `authenticate` and `get_projects`).
- `project` and `pull`: one snapshot of asset types, assets, episodes, sequences, shots and
  tasks, which replaces TM4's per-entity `get_*` calls.
- `statuses`.
- `post_publish` (TM4's `request_review`).

`tik_manager5.trackers.kitsu.KitsuTracker` implements it on `urllib` (no gazu, standard library only).
Flow, ftrack and SyncSketch each add one adapter and one line in `tik_manager5.trackers.TRACKERS`. The
CLI, sidecar, hub, sync and push code stays the same: every call takes a `tracker` name,
`"kitsu"` by default.

**Links are annotations.** A `tracker.<name>` annotation holds every link (`docs/source/developers_guide/schema.md`,
Production trackers):

- On the project: the server and the tracker project.
- On a subproject, task or category: the entity it mirrors, with its name and metadata at
  the last sync.
- On a publish version: what was posted, or that the post is pending.

TM4 writes a Kitsu id into each entity's own settings. TM5 cannot: records are write-once, and
existing records (made by hand, or imported from TM4) must be linkable. Annotations follow
"latest change wins" (decision 0003), show in `annotations.list` and conflicts like any
field, and need `configure` (`publish` on a publish version).

**Credentials never enter the project.** Each user's login lives in one of two places:

- The environment: `TIK_KITSU_TOKEN`, or `TIK_KITSU_LOGIN` and `TIK_KITSU_PASSWORD`.
- Their own `trackers.json` (`%APPDATA%\Tik`, `~/Library/Application Support/Tik`,
  `$XDG_CONFIG_HOME/tik`), written readable by the user only.

TM4's "remember me" also stores the password in the user's settings. TM5 keeps that, and
recommends a Kitsu bot token for shared machines and render nodes. No CLI output, sidecar
result or hub screen shows a secret.

**Sync follows TM4's layout and calls.**

- `Assets` (type asset) holds a subproject per asset type, a task per asset and a category per
  Kitsu task.
- `Shots` (type shot) holds episodes, then a subproject per sequence, with a task per shot.
- Sequence-level tasks go on a task named like the sequence.
- Shots carry `start_frame`, `end_frame` and `fps` (TM4's `metadata_pairing`).
- Records are made through the normal create calls, so naming rules, collisions,
  permissions and events all apply.

A record is found first by its link, then by an unlinked live sibling with the same label.
It is linked, not duplicated, so a project imported from TM4, or built by hand, adopts its
existing structure. Sync runs a dry run by default in the hub (the preview) and on request in
the CLI (`--dry-run`).

**Sync never deletes, and reports instead.** Where TM4 would act on its own, TM5 leaves the
record alone and lists the case as a finding:

- An entity that is gone or cancelled on the tracker.
- A record deleted in TM5 that is still live on the tracker. TM4 revives these; TM5 does
  not, because a deletion in TM5 is someone's decision.
- A name taken by another record.
- An entity that moved to another parent.

Cancelled entities are not created, as in TM4.

**Renames follow the tracker only when the tracker changed.** A link remembers the
tracker's name (and metadata) at the last sync. A new label annotation is written only when
the tracker's value differs from that memory, so a label changed in TM5 is kept until the
tracker itself changes again. A rename never moves a folder: labels are annotations, and
`body.name` stays.

**Push is a publish hook.** As in TM4, a publish posts its comment ("Published <work> v003
from Tik Manager (<author>).", plus the notes) and the link's status to the Kitsu task of the
category. It runs as an engine publish hook (`Engine.publish_hooks`), after the publish
version is recorded, with a short timeout. A tracker failure never fails a publish. The
publish version gets a `pending` link, and two things retry it: `tik tracker push`, and
Apply in the hub's Sync dialog. The DCC panel shows the outcome as a line of the publish
result.

## Consequences

**Where to do it:**

- CLI: `tik tracker login|projects|link|unlink|sync|status|push`.
- Sidecar: the `tracker.*` methods.
- Hub:
  - Project Settings, with a Production tracker section.
  - Sync with Kitsu, a dry-run preview with Apply.
  - A Kitsu badge on linked rows.

**Choices that differ from TM4:**

- The sequence task is created only when the sequence has Kitsu tasks (TM4 always creates
  it).
- Deleted records are not revived.
- Cancelled entities that were already linked are reported, not hidden.

**Tested against a local fake only.**

- `tests/trackers/fake_kitsu.py` is a standard-library HTTP server with recorded-looking
  fixtures. The tests and the hub's headless UI test run against it.
- The routes are Kitsu's documented REST API. However, the project-wide task listing
  (`data/tasks?project_id=`) and the comment route (`actions/tasks/<id>/comment`) are checked
  only against the fake. Try a real server before relying on them.

**What can follow on the same seam:**

- Flow and ftrack adapters (done: `docs/decisions/0008-ftrack-and-flow.md`), and SyncSketch.
- Pushing previews (TM4 uploads a preview with the comment).
- A two-way status view.

## New Project from a tracker (TM5-142)

TM4 made a project straight from a Kitsu or ShotGrid project. TM5 does it from the hub's New
Project ("From Production Tracker...") and from `tik tracker new-project FOLDER --url URL
--project NAME`:

- The browser lists the tracker's projects with status and dates, as a list or as
  thumbnails, with a search box. Closed projects are hidden until "Show closed" is ticked.
  Pictures load on worker threads through `tracker.thumbnail` and are cached next to the
  hub's settings, so the dialog never waits on them.
- The project folder is named after the tracker project, linked to it, given its fps and
  resolution (Kitsu) where nothing set them, and synced once.
- Every sync (not only the first) plans `define` changes: a project category definition for
  each task type no scope defines, of type asset or shot by where the task type occurs (any
  when both). Studio and project definitions are never changed, only added to.
- Binding the new project to its studio waits for the studio work (TM5-122). Mapping a
  tracker task type name onto a differently named TM category (Kitsu "Modeling" to TM4
  "Model") is not done: the category keeps the tracker's name, as in TM4.
- Project dates, closed states and pictures are read from Kitsu's, Flow's and ftrack's
  documented fields and tested against the local fakes only.

## Automatic sync (TM5-143)

TM4 synced a tracker-driven project every time it opened, pulling everything each time,
and silently left out what was cancelled or deleted. TM5's hub calls `tracker.auto_sync`
when a project opens and then every ten minutes (two while the tracker is unreachable):

- **Change detection.** Kitsu's newest project event and Flow's newest EventLogEntry id are
  the tracker's own cursor. A sync remembers it; when it has not moved nothing is pulled.
  ftrack has no cheap cursor yet, so it pulls every time. No clock is compared.
- **One machine at a time.** Each sync claims the next number of the project's
  `tracker-sync.<tracker>` claim stream (the store's exclusive create). A held claim makes
  everyone else `busy`; a sync that fails abandons it, one that dies is passed over after
  30 minutes. The highest recorded claim is the last good sync, with who ran it, where,
  the cursor and the tracker's statuses.
- **Offline is a state.** Unreachable gives `offline` with the time it was first seen, and
  the publish status picker falls back to the statuses of the last sync.
- **Findings, not deletes.** Sync still never deletes. The hub's status bar says what the
  last sync did and how many findings wait; its dialog hides a cancelled or vanished
  record (a reversible delete, stamped `hidden: {by_sync, reason}` on its link so later
  syncs stay quiet) and restores it when the tracker brings it back.
- Tested against the local fakes only: the Kitsu events route and Flow's EventLogEntry
  search follow their documented APIs.

## Publishing to the tracker (TM5-144)

TM4's publish dialog showed a tracker task and a "status to" combo and uploaded the
playblast. TM5's publish window does the same, and:

- **The task and its status.** Sync remembers each tracker task's status on its
  category's link (`status`), so the window shows "Kitsu task Animation (now Work In
  Progress)" without asking the tracker.
- **Statuses artists may set.** The studio's `publish.tracker_statuses` lists them; when it
  is empty every status the tracker lets artists set is offered except approval ones
  (approved, final, done, complete, closed). The link's `publish_status` is the default, and
  "Leave as is" keeps the task's status. A status outside the list is dropped at post time
  too, whoever asks. The choice reaches the publish hook through
  `Engine.publish_options["tracker"]` and is kept on a pending push, so a retry sets it.
- **Thumbnail and preview.** The publish version's thumbnail and its first preview movie go
  up with the post: Kitsu gets a preview revision numbered as the publish version on the
  comment (the movie, else the picture) and makes it the entity's thumbnail; Flow gets the
  Version's `image` and `sg_uploaded_movie`; ftrack gets components on the AssetVersion in
  the server location, the thumbnail as its `thumbnail_id`. An upload that fails leaves the
  post posted with `media: "pending"`, and the retry uploads only the media.
- **The right author.** The post is made as the tracker person whose email is the
  publishing person's (the project's principal record), where the tracker allows a login to
  post for someone (a Kitsu manager or bot, Flow and ftrack scripts); else as the login.
- Who counts as a supervisor (so may pick approval statuses) waits for the people and
  access work (TM5-120..126); until then the allowlist applies to every publish.
- Tested against the local fakes only.

## Tracker-driven structure (TM5-145)

TM4 let a studio say the tracker is the source of truth, then left every artist free to
add, rename and delete subprojects and tasks by hand, so the next sync either undid it or
duplicated it. In TM5 a project linked with `drives_structure` (New Project from a tracker
ticks "The tracker owns the structure" by default) is locked where the tracker owns it:

- **Refused in the engine, said in words.** Adding subprojects and tasks anywhere, and
  renaming, deleting, restoring, retyping, adding categories to or setting the tracker's
  metadata keys on a linked record, raise `StructureLocked` (a `PermissionDenied`) with
  where to do it instead: "Shots/SQ010 is managed by Kitsu: add tasks there, then sync with
  Kitsu." The check sits in the engine, so the hub, the DCC bridge, the CLI and scripts all
  meet it. Records made here and never linked stay free.
- **The sync writes as a service person.** Sync and Hide/Restore act as
  `tik-tracker-sync`, the one principal the lock lets through; its records say so in
  `created_by`, and a hide stamp keeps who pressed the button (`by`).
- **An owner can override, on the record.** `Engine.override_lock(reason)` (sidecar:
  `override_lock` on the create and structure methods) needs `configure` and a reason, and
  writes a project note "Overrode Kitsu's structure lock: <reason>". The hub shows the lock
  (disabled buttons and menu items with "Managed by Kitsu" tooltips, a read-only edit
  dialog); a hub button for the override waits for the supervisor role.
- **People mapped by email.** Each sync matches the project's people to tracker people by
  email and keeps `tracker.<name>` `{person_id, email}` on the principal record; logging in
  from a project marks the person `verified`. Publishing uses it to post as the artist.
- Who may override (owners only, or supervisors) is settled with the people and access work
  (TM5-120..126). Tested against the local fakes only.
