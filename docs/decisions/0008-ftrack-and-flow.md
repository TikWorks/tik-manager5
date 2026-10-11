# 0008: ftrack and Flow Production Tracking on the tracker port

Status: accepted on 2026-10-10.

## Context

0005 put production trackers behind one port (`tik_manager5.trackers.port.TrackerPort`) and shipped
Kitsu. Phase 2 also asks for ftrack and Flow Production Tracking (formerly ShotGrid). Tik
Manager 4 has a ShotGrid sync (`tik_manager4/management/shotgrid/main.py`, through
shotgun_api3) and no ftrack sync. Studios moving from TM4 expect the same three jobs as with
Kitsu: link a project, pull its structure, post publishes.

The engine is standard library only, so neither `ftrack_api` nor `shotgun_api3` can be used.

## Decision

**Two adapters, one line each in `TRACKERS`.** `tik_manager5.trackers.ftrack.FtrackTracker` and
`tik_manager5.trackers.flow.FlowTracker` implement the port on `urllib`. Sync, push, links, the CLI,
the sidecar and the hub are the same code as for Kitsu: every call already takes a `tracker`
name (`"kitsu"`, `"ftrack"`, `"flow"`). The links are `tracker.ftrack` and `tracker.flow`
annotations, exactly like `tracker.kitsu`.

**The same layout as Kitsu, from each tracker's own entities:**

| TM5 (TM4's layout) | Kitsu | ftrack | Flow |
|---|---|---|---|
| `Assets/<type>` subproject | asset type | AssetBuild's `type` | Asset's `sg_asset_type` |
| `Assets/<type>/<asset>` task | asset | AssetBuild | Asset |
| `Shots/<episode>` subproject | episode | Episode | Episode (when the site has it) |
| `Shots/[<episode>/]<sequence>` | sequence | Sequence (parent: an episode) | Sequence (`episode`) |
| `.../<sequence>/<shot>` task | shot | Shot (parent: a sequence) | Shot (`sg_sequence`) |
| category | task, by task type | Task, by `type.name` (ordered by `type.sort`) | Task, by `step` (ordered by `list_order`; `content` when it has no step) |
| `start_frame`, `end_frame`, `fps` | `frame_in`, `frame_out`, `fps` | custom attributes `fstart`, `fend`, `fps` | `sg_cut_in`, `sg_cut_out` (TM4's pairing) |
| cancelled | `canceled` | status named Omitted (or Cancelled) | `sg_status_list` `omt` |

Flow ids are numbers unique only per entity type, so the Flow adapter names every entity
`<Type>:<id>` (`Shot:1234`, `Task:5678`, `AssetType:Character`); sync tells entities apart
by id, and a bare number could be a shot and a task at once. ftrack ids are UUIDs and are
used as they are. A project id stays the tracker's own.

TM4 also pairs ShotGrid's `sg_head_in`/`sg_tail_out` with `pre_handle`/`post_handle`. Those
are frames, not handle lengths, so TM5 does not copy them.

**Logging in: a key and whose key it is.**

- ftrack authenticates every request with the `ftrack-user` and `ftrack-api-key` headers.
  The login is the API user, the token is the API key.
- Flow takes an OAuth token from `POST /api/v1/auth/access_token`. A script's name and key
  (`client_credentials`, TM4's "Script" login) are the login and token, a person's login and
  password (`password` grant, TM4's "User" login) are login and password. A token that
  expires mid-session is renewed once, as with Kitsu.
- `Credentials` keeps its shape (`login`, `password`, `token`); a token can now be saved
  with the login it belongs to. The environment adds the trackers' own names:
  `TIK_FTRACK_API_USER`/`TIK_FTRACK_API_KEY` and `TIK_FLOW_SCRIPT_NAME`/`TIK_FLOW_SCRIPT_KEY`,
  besides `TIK_<NAME>_LOGIN`, `_TOKEN` and `_PASSWORD`. Still never in the project.

**Push: a version, a note and the status, where the tracker has them.** 0005's push posts a
comment and sets the task's status. ftrack and Flow have versions, so a publish makes one:

- ftrack, in one batch: an `Asset` named after the work beside the task (found again on the
  next publish), an `AssetVersion` on the task with the comment, a `Note` on the task, and
  the task's `status_id` when the link sets a status.
- Flow: a `Version` on the task's entity (`code` `<work>_v003`, `description` the comment,
  `sg_task`, `sg_status_list` the status when set, `user` for a person's login), a `Note`
  linked to the entity and the version and attached to the task, then the task's
  `sg_status_list`.
- `PostedComment` gains `version_id`. The publish version's `tracker.<name>` annotation
  records it next to the note's id (`comment_id`).

Statuses: ftrack lists its `Status` names. Flow lists the task status field's display names
(`Pending Review`) and accepts a code (`rev`) wherever a status is typed.

**One tracker at a time in the hub.** Project Settings → Production tracker offers Kitsu,
ftrack and Flow Production Tracking, each with its own fields:

- Kitsu: address, email, password.
- ftrack: server URL, API user, API key.
- Flow: site URL, script name, script key.

Once linked, the choice is locked until Unlink, and Sync with <tracker> follows the link.
The CLI's `sync`, `push` and `unlink` use the tracker the project is linked to when
`--tracker` is not given.

## Consequences

- `tik tracker login|projects|link|sync|status|push|unlink --tracker ftrack|flow`, the
  `tracker.*` sidecar methods with `tracker` set, and the hub's tracker choice.
- Flow's user login is CLI and sidecar only. The hub asks for a script, which is what a
  studio gives a pipeline tool.

**Tested against local fakes only.**

- `tests/trackers/fake_trackers.py` holds a fake ftrack (`POST /api` with `query`,
  `create`, `update`) and a fake Flow (`/api/v1`: token, `_search`, read, create, update,
  schema). Both serve the same project as the fake Kitsu. The engine tests, and the hub's
  headless UI tests (`TrackerKindsUiTests`), run against them.
- The routes and fields follow ftrack's and Flow's published API documentation. They have
  **not** been tried against a real ftrack server or Flow site. Before relying on them, check
  on a real server:
  - ftrack: the `Note` fields (`parent_id`, `parent_type`, `user_id`) and how invalid
    credentials are reported.
  - Flow: setting `sg_status_list` on a Version to a task status code, and the `episode`
    field on Sequence.

**What can follow:** previews and thumbnails with the version (TM4 uploads them to ShotGrid),
SyncSketch, and asking for the artist's own Flow user when a script posts.
