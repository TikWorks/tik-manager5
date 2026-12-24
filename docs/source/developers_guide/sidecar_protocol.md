# Sidecar protocol, version 2

The sidecar is the TM5 engine running as a helper process, inside a DCC or beside it. The
hub (PySide6) talks to it with JSON-RPC 2.0 over HTTP on `127.0.0.1`; on its own, the hub
runs the same methods in its own process. This document is the whole contract: a client
can be written from it alone.

- Engine side: `src/tik_manager5/sidecar/` (`api.py` holds the methods, `server.py` the
  HTTP transport). The machine-readable form of the method list is the
  `engine.describe` method.
- Decision: `docs/decisions/0001-stage-0-defaults.md`, decision 3.
- `protocol_version` (from `engine.hello` and the discovery file) is `2`. It is
  bumped only when a method's params or result change incompatibly. New methods
  and new result fields may appear without a bump: ignore fields you do not know.
- Version 2 took Tik Manager 4's terms (see `docs/source/developers_guide/schema.md`, Terminology):
  folder became subproject, a task holds categories and works live in a
  category, version became work version, product became the work's one publish
  and publish became publish version. The methods were renamed to match.

## 1. Starting and finding the sidecar

Launch:

```
tik sidecar [--port 0] [--runtime-dir DIR] [--idle-timeout SECONDS] [--parent-stdin]
            [--principal ID] [--principal-name NAME] [--service] [--test-mode]
            [--max-body BYTES] [--log-level LEVEL]
python -m tik_manager5.sidecar ...   # same arguments
```

(`tik sidecar` is wired by the CLI calling `tik_manager5.sidecar.serve.run(argv)`; until
then use `python -m tik_manager5.sidecar`.)

| option | default | meaning |
|---|---|---|
| `--port` | `0` | TCP port on 127.0.0.1; `0` picks a free ephemeral port. Always use 0 from the hub. |
| `--runtime-dir` | per-user (below) | Where the discovery file goes. |
| `--idle-timeout` | `0` (never) | Exit after this many seconds with no request in flight and none received. |
| `--parent-stdin` | off | Exit when stdin reaches end of file. The hub launches with a stdin pipe and never writes to it; when the hub dies the OS closes the pipe and the sidecar exits. |
| `--principal` | none | Who to act as when `project.open`, `project.create` or `tm4.import` names no one: only a request, honoured in access mode `open` or for a service person (below). Without it, who acts comes from the OS login (`access.whoami`). |
| `--service` | off | A service (the farm): when its login is a studio `service` person it may act for others; records carry `meta.identity`. |
| `--test-mode` | off | Tests only: `--principal`, RPC `principal` and `policy` are trusted as given. |
| `--max-body` | `1048576` | Largest accepted request body in bytes. |
| `--log-level` | `WARNING` | Logs go to stderr. Tracebacks are logged there, never sent to clients. |

**Recommended hub launch:** `--parent-stdin --idle-timeout 300`, stdin a pipe the
hub keeps open, stdout read for the ready line, stderr to the hub's log.

When it is listening the sidecar prints one line to stdout and flushes:

```json
{"event": "ready", "pid": 4242, "port": 51234, "discovery": "/run/user/1000/tik/sidecar.json"}
```

The line deliberately has no token. Read the token from the discovery file.

### Discovery file

`sidecar.json`, written atomically (temp file + rename) before the ready line and
removed on a clean shutdown (only if it still holds this sidecar's token):

```json
{
  "pid": 4242,
  "port": 51234,
  "protocol_version": 1,
  "started_at": "2026-09-26T10:15:02Z",
  "token": "q3V...43 url-safe base64 characters...",
  "version": "5.0.0.dev0"
}
```

Location (unless `--runtime-dir` is given):

| platform | directory | permissions |
|---|---|---|
| Linux/macOS | `$XDG_RUNTIME_DIR/tik` if `XDG_RUNTIME_DIR` is set, else `~/Library/Caches/Tik/run` (macOS) or `$XDG_CACHE_HOME/tik/run` (default `~/.cache/tik/run`); never under `~/.tik`, which would make the home folder look like a project | directory `0700`, file `0600`; the sidecar refuses a directory owned by another user |
| Windows | `%LOCALAPPDATA%\Tik\run` | inherits the user profile ACL |

A stale file may survive a crash (`kill -9`, power loss). Before trusting a file,
check that `pid` is alive and `engine.ping` answers; if not, launch a new sidecar.
A new sidecar overwrites the file.

## 2. Transport

- `POST http://127.0.0.1:<port>/rpc`, HTTP/1.1, keep-alive supported.
- Request headers:
  - `Host: 127.0.0.1:<port>` (or `localhost:<port>`). HTTP clients set this from the
    URL; use the literal `127.0.0.1` URL.
  - `Authorization: Bearer <token>`
  - `Content-Type: application/json` (a `; charset=utf-8` suffix is fine)
  - `Content-Length: <n>`. Chunked bodies are refused, so send a buffered
    `ByteArrayContent`/`StringContent`, not a stream of unknown length.
- Bodies are UTF-8 JSON.
- Do **not** send `Origin` or any `Sec-Fetch-*` header.
- Bypass any system proxy (`HttpClientHandler.UseProxy = false`).

### Transport-level rejections

These are plain HTTP errors with body `{"error": "<text>"}` (not JSON-RPC) and
`Connection: close`. They mean the client is misconfigured or the request is
hostile, not that a method failed.

| status | cause |
|---|---|
| 401 | missing or wrong `Authorization: Bearer <token>` (header `WWW-Authenticate: Bearer`) |
| 403 | peer not loopback; `Host` not exactly `127.0.0.1:<port>`/`localhost:<port>`; `Origin` or `Sec-Fetch-*` present |
| 404 | path is not `/rpc` |
| 405 | method is not `POST` (header `Allow: POST`) |
| 411 | no `Content-Length`, or `Transfer-Encoding` present |
| 413 | body larger than `--max-body` |
| 415 | `Content-Type` is not `application/json` |

Checks run in the order of the table rows 403 (peer, Host, browser headers),
404/405, 401, 411, 413, 415.

Successful exchanges return `200` with a JSON-RPC response, or `204` with no body
when every request in the body was a notification (no `id`).

## 3. JSON-RPC

Standard JSON-RPC 2.0:

```json
{"jsonrpc": "2.0", "id": 7, "method": "records.get", "params": {"handle": "p-1a2b3c4d5e6f7a8b", "record_id": "0192..."}}
```

```text
{"jsonrpc": "2.0", "id": 7, "result": { ... }}
{"jsonrpc": "2.0", "id": 7, "error": {"code": -32003, "message": "record not found: 0192...", "data": {"type": "RecordNotFound"}}}
```

- `params` must be an **object** (by-name). Positional arrays are refused with
  `-32602`. Unknown param names are refused with `-32602` (catches typos).
- `id` may be a string, a number or null. Omit `id` for a notification (no reply).
- Batches (a JSON array of requests) are supported; the reply is an array of the
  non-notification responses, in request order.
- Calls on one connection are answered in order; calls on different connections
  run concurrently. Calls on one project handle are serialized inside the sidecar.

### Errors

Every error has `data.type`: a stable identifier (the engine exception class
name). Switch on `code` for broad handling and on `data.type` for the exact case.
`message` is a human sentence to show or log; do not parse it.

| code | `data.type` values | meaning |
|---|---|---|
| -32700 | `ParseError` | body is not valid JSON |
| -32600 | `InvalidRequest` | not a JSON-RPC 2.0 request object (or an empty batch) |
| -32601 | `MethodNotFound` | unknown method |
| -32602 | `InvalidParams`, `ProjectRootNotFound`, `ValueError` | missing/unknown/mistyped param, bad id, value refused by the engine (e.g. an empty label) |
| -32603 | `InternalError` | a bug. `data.incident` (8 hex chars) matches a traceback in the sidecar's stderr log |
| -32000 | any other engine error name | other engine error |
| -32001 | `PermissionDenied` | the principal lacks the capability; do not retry |
| -32002 | `IncrementVersionRequired` | plain save refused; the user must increment the version. `data.reason` |
| -32003 | `RecordNotFound` | no such record |
| -32004 | `RecordNotReady` | the record file exists but is not fully written/synced yet; retry shortly |
| -32005 | `RecordExists` | write-once record id already taken |
| -32006 | `NameCollision` | a sibling already uses this name on disk (case-insensitive). `data.name`, `data.existing`, `data.existing_id` |
| -32007 | `InvalidName`, `WrongKind`, `ParentDeleted`, `SourceFileError`, `InvalidMetadata`, `NotConflicted`, `ProjectNotCreated`, `NotATM4Project` | a name cannot become a path, an id of the wrong kind was given (category id where a work id belongs), a record under a deleted one was restored on its own, New Work from File was given no usable file, a metadata key or value was refused (wrong type, nothing to unset), a conflict was resolved with a value that no longer competes, a new project cannot go where it was asked (`data.code`), or a folder is not a TM4 project that can be imported |
| -32008 | `ClaimCollision` | `data.stream_id`, `data.number` |
| -32009 | `ClaimNotOwned` | |
| -32010 | `PointerConflict` | `data.name`, `data.expected`, `data.actual` |
| -32011 | `StoreBusy` | filesystem kept failing (antivirus, open handle); `data.retryable = true` |
| -32012 | `SchemaTooNew` | the project was written by a newer TM5 |
| -32013 | `PublishError` | malformed publish version package, or the work's publish is deleted |
| -32014 | `DccMismatch` | |
| -32015 | `TrackerError`, `TrackerNotFound`, `TrackerNotLinked` | a production tracker answered something unusable (not a Kitsu server, an unknown tracker project or status), or the project is not linked to that tracker |
| -32016 | `TrackerAuthError` | the tracker refused the login, or this machine has none: log in again (`tracker.login`) |
| -32017 | `TrackerUnavailable` | the tracker could not be reached (down, wrong address, timeout, 5xx); `data.retryable = true` |
| -32018 | `WorkflowError` | a publish workflow cannot be read or would not run (missing file, broken graph, unknown plugin); `data.problems` lists `WorkflowProblem`s. `WorkflowConflict`: someone else changed the file, `data.conflict` is true and `data.hash` is its hash now. `data.reason` tells the refusals of `workflows.save` and `workflows.delete` apart: `"conflict"`, `"deleted"`, `"exists"`, `"in_use"` |
| -32019 | `SubmissionError` | an inbox submission cannot be validated, accepted or rejected now (its state, changed files, a missing reason) |
| -32021 | `SeatError` and its kinds (`SeatUnreachable`, `SeatUnauthorized`, ...) | an external seat's gateway could not be reached or refused; `data.code` says why (`revoked`, `expired`, ...) |
| -32022 | `StudioNotFound` | the folder holds no studio: studios are made only on purpose (`studio.init`); `data.folder`, and `data.damaged` when it has a studio store without its record |
| -32030 | `Veto` | a save or publish hook said no before anything was claimed (TM5-170); the message reads `<hook label> stopped the publish: <reason>` in the hub, the DCC and headless runs alike, and `data.hook` and `data.reason` say who and why |
| -32020 | `UnknownHandle` | the project handle was never opened here or was closed (for example the sidecar restarted): reopen the project |

`PermissionDenied` (-32001) and `IncrementVersionRequired` (-32002) always have distinct
codes; the hub must never treat one as the other.

## 4. Shared shapes

Types below use TypeScript-like notation. `Id` is a UUIDv7 string in canonical
lowercase form (`"0192f0c4-7b1e-7c3a-8d2e-3f4a5b6c7d8e"`). Timestamps are
ISO-8601 UTC strings, for display only: never order anything by them.

```ts
Record = {
  kind: "project" | "subproject" | "task" | "category" | "work" | "work_version"
      | "publish" | "publish_version" | "annotation" | "principal" | "grant",
  id: Id,
  parent_id: Id | null,
  schema_version: number,
  created_by: string,        // principal id
  created_at: string,        // display only
  host: string,
  body: object,              // per kind, see docs/source/developers_guide/schema.md
  meta: object               // namespaced studio fields, e.g. meta.tm4
}

RecordState = { label: string, status: string | null, tags: string[], deleted: boolean }

OpenProject = {
  handle: string,            // "p-" + 16 hex; pass to every project-scoped method
  project_root: string,      // absolute path as given
  metadata_root: string | null,  // "<project_root>/.tik"
  actor: string,             // "<principal id>@<host>": names this writer's event log
  principal: Principal
}

Principal = { id: string, name: string, type: "user" | "service" | "external" }

Event = {
  actor: string, seq: number, type: string,   // "record.created"
  at: string, record_id: Id | null,
  payload: object                              // {kind, parent_id} for record.created
}

Cursor = { [actor: string]: number }          // last seen seq per actor

Claim = {
  stream_id: Id, number: number, state: "claiming" | "recorded" | "abandoned",
  user: string, host: string, pid: number, claimed_at: string,
  record_id: Id | null, conflicted: boolean, extra: object
}
```

Record bodies (see `docs/source/developers_guide/schema.md`): subproject `{name, subproject_type}`,
task `{name}`, category `{name}`, work `{name, dcc}` (`name` is TM4's
`<task>_<category>_<name>`), work_version `{number, author, derived_from,
scene_path, file_format, dcc_version, thumbnail, notes, inputs, workstation}`,
publish `{name}` (the work's name; one per work), publish_version `{number,
author, work_version_id, entry, elements, inputs, notes, dcc, dcc_version}`,
annotation `{field, value, supersedes}` (`supersedes`: the annotation ids the
writer had seen, filled by the engine; absent on notes and older annotations).
Paths in bodies are POSIX-style and relative to the project root.

The display name of a record is **not** `body.name` once renamed: use
`records.label` / `records.state`.

## 5. Methods

Params marked `?` are optional; the default is shown. Every project-scoped
method takes `handle: string` (from `project.open`); it is listed as `handle`
below.

### engine

#### `engine.hello`
Call first. Params: none. Result:
```ts
{
  name: "tik-sidecar", protocol_version: 2, engine_version: string,
  python_version: string, platform: string, pid: number, host: string,
  principal: Principal,             // default principal for project.open
  capabilities: {
    methods: string[],              // every method name served
    batch: true,
    events_wait: true,              // events.poll supports wait_ms
    policies: ["allow_all", "grants"],
    in_process_only: ["work_versions.new_work_version", "work_versions.save",
                      "publish_versions.publish"]
  },
  dcc?: {                           // only from a sidecar running inside a DCC
    name: string, version: string, pid: number, formats: string[],
    can_import: boolean, can_reference: boolean,
    can_save_selection: boolean,    // Export Selection as Work works here (TM5-150)
    can_capture_thumbnail: boolean, // dcc.capture_thumbnail works here (TM5-151)
    can_preview: boolean, // Tik Manager ships a preview extractor for this DCC (TM5-152)
    // What the DCC's handler declares it does (TM5-155): save_selection, thumbnail,
    // import, reference, ingest, fps, ranges, resolution, project, cameras, preview.
    capabilities: string[],
    hub_attached: boolean,          // a hub follows this DCC already (one hub per DCC)
    window_handle: number | null    // the DCC's main window (HWND, X11 id): the hub's owner
  }
}
```

#### `engine.ping`
Params: none. Result `{pong: true}`. Resets the idle timer (so does any request).

#### `engine.describe`
Params: none. Result `{methods: [{name, summary, params: [{name, type, required,
nullable, description, default?, enum?}], result}]}`. Param `type` is one of
`string`, `id`, `integer`, `number`, `boolean`, `object`, `array`, `principal`, `any`.

#### `engine.shutdown`
Params: none. Result `{shutting_down: true}`; the process exits about 0.2 s later,
removing the discovery file. All handles are closed.

### project

#### `project.open`
| param | type | |
|---|---|---|
| `project_root` | string | absolute path of an existing project folder |
| `principal?` | string \| Principal \| null = sidecar default | who to act as: a request (see `access`), honoured in access mode `open` or for a service; `PermissionDenied` otherwise. A string is a user id. `type` defaults to `"user"` |
| `policy?` | `"allow_all"` \| `"grants"` = `"allow_all"` | only with `--service` or `--test-mode` (`PermissionDenied` otherwise): the policy comes from the project's access mode |

Metadata lives at `<project_root>/.tik` and is created on the first write. Who acts is
resolved from the OS login and the project's studio (`access.whoami`); the store's actor is
`<principal id>@<host>`. Every `open` returns a new handle, even
for the same root.

Result: `OpenProject & { projects: Record[] }`: the project records found at the
root (empty for a new folder; then call `create.project`).

Errors: `-32602 ProjectRootNotFound` if the folder does not exist; `-32602` for a
malformed principal.

#### `project.check_new`
`{parent_folder: string, name: string, folder?: string | null}` → `NewProjectCheck`. Needs
no open project and writes nothing. The hub calls it as the user types in New Project.

With `folder` (TM5-158, Set Project's "Make This Folder a Project"), that existing folder
becomes the project as it is: its files stay, `.tik` is added, and `parent_folder` is
ignored. It is refused for a drive or filesystem root (`drive_root`), the user's home
folder (`home_folder`), a folder inside another project (`inside_project`, also refused
for a new project's folder), a missing folder (`folder_missing`) and a folder that already
is a TM5 or TM4 project. A folder that is not empty is fine.

A new project is the folder `<parent_folder>/<name made safe>`: TM4 names the project
folder after the project, so TM5 does too. The record keeps the name as typed (trimmed);
only the folder name goes through the engine's sanitizer (`< > : " / \ | ? *` and
control characters become `_`, a trailing dot or space is dropped, Windows device names
such as `CON` get `_`).

```ts
NewProjectCheck = {
  ok: boolean,
  name: string,                 // trimmed
  folder_name: string | null,   // null when nothing usable is left of the name
  project_root: string | null,  // <parent_folder>/<folder_name>
  renamed: boolean,             // folder_name differs from name
  code: null | "empty_name" | "invalid_name" | "no_parent" | "parent_not_absolute"
      | "parent_missing" | "parent_not_folder" | "not_folder" | "already_project"
      | "tm4_project" | "not_empty",
  problem: string | null        // a sentence a person can act on
}
```

The folder may be missing (it is made) or empty. A folder that is already a TM5
project (`already_project`: a non-empty `.tik`), a TM4 project (`tm4_project`:
`tikDatabase/project_structure.json`; use `tm4.preview`) or holds anything else
(`not_empty`) is refused. The parent folder must exist and be an absolute path.

#### `project.templates`
Params: none. Needs no open project and writes nothing. The project structure templates
New Project offers (decision 0009; docs/source/developers_guide/schema.md, Project templates): TM4's five built-in
ones, then the studio's (`TIK_TEMPLATES_PATH`) and the user's own; a later one with the
same `id` replaces an earlier one in place.

```ts
{
  templates: Template[],
  default: "empty",             // TM4's default choice (Empty Project)
  problems: {source: string, message: string}[],   // files that could not be read
  user_folder: string,          // where project.save_template writes for Me
  studio_folders: string[],
  studio_folder: string | null  // where it writes for the Studio; null: no studio folder
}
Template = {
  id: string,                   // "asset_shot"; a file's name without .json
  name: string,                 // "Asset-Shot Project"
  description: string,
  origin: "builtin" | "studio" | "user",
  source: string | null,        // the file it was read from
  metadata: {[key]: string},    // project metadata as text: {"fps": "25", "resolution": "1920x1080", "mode": "global"}
  main_task: {name, categories: string[]} | null,  // TM4's automatic main task
  counts: {subproject: number, task: number, category: number},
  summary: string,              // "6 subprojects, 1 task, 11 categories"
  settings: {[section]: {[key]: any}},  // project settings it sets (TM5-164)
  editable: "user" | "studio" | null,   // the template manager may change its file
  preview: PreviewRow[]         // the tree it makes, in tree order
}
PreviewRow = {depth: number, kind: "subproject", name, type: string, metadata: {[key]: string}}
           | {depth: number, kind: "task", name, categories: string[]}
```

#### `project.create`
| param | type | |
|---|---|---|
| `parent_folder` | string | absolute path of the folder the project goes in |
| `name` | string | the project's name |
| `folder?` | string \| null | an existing folder to make the project, as for `project.check_new` |
| `metadata?` | object \| null | key → typed text, TM4's project settings: `{"fps": "25", "resolution": "1920x1080", "start_frame": "1001", "end_frame": "1100"}`. Empty texts set nothing |
| `template?` | string \| null | a template `id` or `name` from `project.templates`. Null or absent: no structure |
| `principal?` | string \| Principal \| null = sidecar default | who creates it |
| `personal?` | boolean = false | a personal project (TM4's unrestricted). Otherwise the project is bound to the user's studio from both sides: the studio accepts it (a `studio_project` record) before the project record is written, then the project's `studio` annotation names it (decision 0013) |
| `tracker?` | object \| null | `{tracker, url, project_id, push_on_publish?, publish_status?}`: make it from a tracker project (TM5-142). It is looked up before anything is written; after the project (and template) the project is linked to it, takes its `fps` and `resolution` where nothing set them, and is synced once. The answer's `sync` is that sync's result (`tracker.sync`'s shape), else null |

Needs no open project. Runs `project.check_new`, reads every metadata text by TM4's
definitions and finds and checks the template, and only then makes the folder and the
project record (`settings.template = {id, name}` when made from one). With a template it
then writes, through the normal create calls: one `metadata.<key>` annotation per project
value (the template's, each replaced by a typed text for that key; a key typed empty drops
the template's value), the subprojects breadth first with their metadata and tasks, and
TM4's `main` task under the project with every category. Without one it writes one
`metadata.<key>` annotation per typed value and nothing else. Project metadata is inherited
down the tree like any other.

Result: `{project_root: string, metadata_root: string | null, project: Record,
metadata: Record[], template: Template (without preview) | null, structure: Record[]}`:
`metadata` the project's metadata annotations, `structure` every other record the template
wrote. Open it with `project.open` (`project_root`).

Errors: `-32007 ProjectNotCreated` with `data.code` (the check's code) and the check's
sentence as `message`; `-32007 InvalidMetadata` naming the key for a value that does
not read (`fps: expected a number…`); `-32007 InvalidTemplate` for an unknown template
(the message lists the ids) or a template file that does not read. Nothing is written in
any of these cases.

#### `project.save_template`
| param | type | |
|---|---|---|
| `handle` | string | the open project |
| `name` | string | the template's name; its id (and file name) is the name in lowercase with `_` |
| `description?` | string = "" | one line for New Project |
| `overwrite?` | boolean = false | replace a template of that id |
| `scope?` | `"user"` \| `"studio"` = `"user"` | save for Me or for the Studio (TM5-164) |
| `keep_tasks?` | boolean = true | keep the tasks with their categories and metadata |
| `keep_settings?` | boolean = true | keep the project's own settings (`settings` in the file) |

TM4's Set Project as A Structure Template, better (TM5-164): writes `<folder>/<id>.json`
with the project's own metadata, its live subprojects (labels, types and the metadata set
on each), its live tasks with their live categories and own metadata, and its project
settings. `<folder>` is `user_folder`, or `studio_folder` for `scope: "studio"`, which
needs `configure` on the studio (as studio settings do) and sets the studio record up when
the studio folder has none. With `keep_tasks` false only the structure is kept, as in TM4,
and a project made from it gets the `main` task. Result: `{path, scope, template:
Template}`. Errors: `-32007 InvalidTemplate` when a template of that id exists there (or is
a built-in one) and `overwrite` is false, the name is empty, or there is no studio folder.

#### `templates.rename`
`{handle?, source, name, description?: string | null}` → `{path, template: Template &
{editable}}`. The template manager's Rename: `source` is a template file in the user's or
the studio's templates folder (`project.templates`' `source` with `editable` set). The file
is rewritten under the new name's id and the old one moves to `.trash` in the same folder.
A studio file needs `configure` on the studio.

#### `templates.duplicate`
`{handle?, source, name, scope?: "user" | "studio" = "user"}` → `{path, template}`. Copy any
template, a file or a built-in one by id, under a new name into the user's or the studio's
folder.

#### `templates.delete`
`{handle?, source}` → `{trashed: string}`. Move a user or studio template file into its
folder's `.trash` folder; nothing is removed, so it can be put back by hand. Every
`Template` in `project.templates` carries `editable`: `"user"` or `"studio"` when these may
change its file, else null (a built-in template, a file elsewhere, a whole TM4
`structures.json`).

### tm4 (importing a Tik Manager 4 project)

Needs no open project. The TM5 project is the TM4 project folder itself: the import
writes TM5 records to `<tm4_path>/.tik` (beside `tikDatabase`) and never changes TM4's
files; work files and publish files stay where they are. Re-importing brings over only
what is new (see `src/tik_manager5/importers/tm4/importer.py`). The command line equivalent is
`tik import-tm4 <tm4_path> [--dry-run]`.

Shared params: `tm4_path: string` (absolute), `database?: string | null` (TM4's
`tikDatabase` when it is not `<tm4_path>/tikDatabase`), `commons?: string | null`
(TM4's commons folder with `users.json`). A missing folder, a relative path or a folder
without `tikDatabase/project_structure.json` fails with `-32007 NotATM4Project` and a
plain sentence.

#### `tm4.preview`
`{tm4_path, database?, commons?}` → `TM4Preview`. The importer's dry run; writes nothing.

```ts
TM4Preview = {
  tm4_path: string, project_name: string,
  project_root: string,            // = tm4_path
  metadata_root: string | null,    // <tm4_path>/.tik
  found: {[tm4 kind]: number},     // what TM4 holds: subproject, task, category, work,
                                   // work_version, publish, publish_version, user
  to_create: {[kind]: number},     // TM5 records an import would write (annotation and
                                   // principal included); earlier imports left out
  skipped_existing: number, already_imported: boolean,
  problems: {code, severity: "error" | "warning" | "info", message, path}[],
  errors: number, warnings: number,
  can_import: boolean,
  blocked: string | null           // why not: everything is imported already, or the
                                   // folder holds a TM5 project no import made
}
```

#### `tm4.import`
`{tm4_path, database?, commons?, principal?}` → `ImportStatus`, at once: the import runs
on a thread of the sidecar so a large project neither blocks other calls nor runs into the
client's request timeout. Poll `tm4.import_status`. Refused (`NotATM4Project`) while an
import of the same folder runs, and when the folder holds a TM5 project no import made.

#### `tm4.import_status`
`{job: string}` → `ImportStatus`; an unknown job is `-32602`.

```ts
ImportStatus = {
  job: string, tm4_path: string, project_root: string,
  state: "running" | "done" | "failed",
  done: number, total: number,          // planned records handled so far, of all
  created: {[kind]: number}, skipped: {[kind]: number},   // when done
  problems: {code, severity, message, path}[],             // when done
  error: {message: string, type: string} | null,           // when failed
  studio: string   // when done (TM5-126): "bound to studio Studio X and accepted by it
                   // (TM4 commons ...)", "TM4 project was unrestricted: imported as a
                   // personal project", or what to do first (import its commons)
}
```

Jobs live in the sidecar's memory: a restarted sidecar forgets them (re-run the import;
it continues where the store left off).

#### `project.close`
`{handle}` → `{closed: boolean}` (false if it was not open). Idempotent.

#### `project.list`
No params → `{projects: OpenProject[]}`.

#### `project.refresh`
`{handle}` → `{refreshed: true}`. Catches the index up with records other writers
(other machines, a DCC) created. `events.poll` does this automatically.

### records

#### `records.get`
`{handle, record_id: Id}` → `Record`. Errors: `RecordNotFound`, `PermissionDenied`.

#### `records.children`
| param | type | |
|---|---|---|
| `handle` | string | |
| `parent_id` | Id \| null | required; `null` lists project (root) records |
| `kind?` | string \| null = null | only children of this kind |
| `include_deleted?` | boolean = false | include records with a `deleted` tombstone |

→ `{records: Record[]}`, oldest first (by id). Annotations are never returned.

#### `records.label`
`{handle, record_id}` → `{label: string}`: the current `label` annotation, else `body.name`.

#### `records.state`
`{handle, record_ids: Id[]}` (at most 5000) → `{states: {[id]: RecordState}}`.
Use after `records.children` to fill a tree in one call.

#### `records.search`
| param | type | |
|---|---|---|
| `handle` | string | |
| `query?` | string = `""` | case-insensitive substring of the label or `body.name`; empty matches all |
| `kind?` | string \| null = null | |
| `under_id?` | Id \| null = null | only this record and its descendants |
| `include_deleted?` | boolean = false | |
| `limit?` | integer = 200 | 1..5000 |

→ `{records: Record[], truncated: boolean}`. Records the principal may not read
are silently left out. Linear scan: fine for Phase 1 project sizes.

#### `records.delete_impact`
`{handle, record_id}` → `{counts: {subproject, task, category, work, work_version,
publish_version}}`: the live records under it that deleting it hides (it excluded), for a
confirmation that says what goes ("Hides 34 works, 12 publish versions"). TM5-148.

#### Deleting, restoring and purging (TM5-148)
Every delete (`structure.delete`, `works.delete`, `work_versions.delete`,
`publish_versions.delete`) takes `reason?: string = ""`, kept as a note "Deleted:
<reason>"; every restore takes `with_parents?: boolean = false`, which restores the deleted
records above it first, top down (TM4's Resurrect), after checking every name, so a clash
writes nothing. `project.tree` nodes and the `work_versions.details` and
`publish_versions.details` entries carry `deleted_info: {by, at, reason, purged?} | null`
for a record deleted itself.

Who may delete: the structure needs `configure`; your own work or work version with
nothing published from it needs `write_work_versions`; a publish version, a work with
publishes, a work version something was published from, and other people's work need
`publish`. Restoring needs the same.

#### `purge.plan`
`{handle, under_id?: Id | null, older_than_days?: number | null}` → `{items: PurgeItem[],
size}`, a dry run. One item per record deleted on its own (nothing above it deleted, not
purged yet), deleted more than `older_than_days` ago, oldest first. An owner (`purge`:
`delete_nonempty`) sees every item; anyone else sees only what they may purge themselves
(`purge_own`: their own work version, or work, with nothing published from it):

```ts
PurgeItem = {
  record_id: Id, kind: string, path: string,   // "SEQ01/SH010/anim", labels from the top
  deleted_by: string, deleted_at: string, reason: string,
  versions: number,                            // work and publish versions with files
  files: {path: string, size: number | null, sha256: string | null, folder: boolean}[],
  size: number,                                // bytes, from the records' manifests
  action: "purge" | "purge_own",               // what purging it needs
  // Work and publish versions outside the purge, not deleted, that still use its versions
  // (their inputs, or an ingest recorded on a work version, TM5-175):
  used_by: {id, kind, number, path, uses: string, current: boolean}[],
  live: {number: string, others: number}[],    // its publish version that is LIVE now
  deleted: boolean                             // false only in purge.preview
}
```

#### `purge.run`
`{handle, record_ids: Id[], older_than_days?, allow_used?: boolean = false}` →
`{purged: Id[], removed: PurgeFile[], missing: string[], failed, freed: number, blocked:
{record_id, path, used_by}[]}`. Removes the files `purge.plan` lists for these records
(skipping any no longer deleted, or not the person's to purge), prunes the emptied folders,
and writes a `purged` annotation on each work and publish version (`{at, by, files: [{path,
sha256, size}], missing}`) and on the deleted record at the top. An item still used by
other versions is left alone and listed in `blocked` unless `allow_used`. A purged record
can no longer be restored (-32602 saying when and by whom).

#### `purge.preview`, `purge.delete_permanently`
Delete Permanently, for a big accidental save or publish. `purge.preview` `{handle,
record_ids}` → `{items: PurgeItem[], size}` for works, work versions and publish versions
deleted or not (a record under another one named is part of it), writing nothing; refused
when the person may not purge one of them. `purge.delete_permanently` `{handle,
record_ids, reason?, allow_used?}` → `PurgeResult`: deletes what is not deleted yet (the
reason kept as with `*.delete`), then purges it. Refused before anything is written while
other versions still use it, unless `allow_used`.

#### `records.replace_thumbnail`, `records.thumbnails`
`records.replace_thumbnail` `{handle, record_id, source_path, source?: "viewport" |
"screen" | "file" | "clipboard" = "file"}` → `{path, abs_path, annotation}`. Makes the image at
`source_path` (a .jpg, .jpeg, .png, .gif or .webp on this machine) a work or publish
version's thumbnail (TM5-151): it is copied in beside the original under a new name,
never over it, and a reserved `thumbnail` annotation `{path, sha256, size, source}` names
it. The version's author replaces it with `write_work_versions`, anyone else needs
`review`. `records.thumbnails` `{handle, record_id}` → `{thumbnails: {path, abs_path,
exists, by, at, source, current}[]}`: every thumbnail it had, the current one first and
the one it was saved with (`source` `saved` or `published`) last. `thumbnail_path` in
`work_versions.details` and `publish_versions.details` is the current one.

#### `records.previews`
`{handle, record_id}` → `{previews: {label, by, at, modified, settings, folder, movies:
{path, abs_path, exists}[], sequences: {folder, name, pattern, first_file, first, last,
count, abs_folder, abs_first_file, exists}[]}[]}`: a work or publish version's previews
(TM5-152), the newest first. Each Create Preview writes a new folder
(`<category>/<dcc>/previews/<work>_v<NNN>/<run>/`, `<work>_v<NNN>_publish/` for a publish
version) and a reserved `preview` annotation `{label, folder, files: {path, role, sha256,
size}[], settings, modified}` records it; nothing is written over. `modified` says the
scene had unsaved changes when it was made. `work_versions.details` adds `previews` (how
many) and `preview_media` (what Play Preview opens: the newest run's first movie, else its
first image).

#### `records.omit`, `records.revive`
`{handle, record_id, reason?: string = ""}` → the `status` annotation `Record`
(`"omitted"`); `records.revive` `{handle, record_id}` writes `status` null. TM4's soft
hide for a task, a work or a publish (`WrongKind` for anything else), separate from
`deleted`: restoring never revives. The reason is a note "Omitted: <reason>". The author
of a work (or of the work a publish is of) omits it with `write_work_versions`; anyone
else, and any task, needs `review`. Reviving something not omitted is -32602.
`project.tree` reports `omitted: {by, at, reason}` on each task, work and publish.

With the project or studio setting `publish.omitted_closes`, the engine refuses new works,
work versions and publishes under an omitted task or work, or on an omitted publish:
`PermissionDenied` (-32001, `data.type` `Omitted`, `data.record_id` the omitted task,
work or publish, so a client can offer Revive) with a sentence such as "The task anim
was omitted by john on 2026-10-15 (cut): revive it to save new work versions." Without
it, omitting only marks and hides.

### work_versions

#### `work_versions.list`
`{handle, work_id: Id, include_deleted?: boolean = false}` → `{records: Record[]}`
ordered by `body.number`. Errors: `WrongKind` if `work_id` is not a work.

#### `work_versions.latest`
`{handle, work_id}` → `Record | null`.

#### `work_versions.open`
`{handle, work_version_id}` → `WorkVersionLocation`:

```ts
WorkVersionLocation = { work_version_id: Id, work_id: Id, number: number,
                        scene_path: string, abs_path: string }
```

`scene_path` is project-relative POSIX; `abs_path` is the absolute path on this
machine. Nothing is claimed; the DCC opens the file.

#### `work_versions.abandoned_claims`
`{handle, work_id?: Id | null = null, stale_after_seconds?: number = 3600}` →
`{claims: Claim[]}`: work version numbers claimed but never recorded (a DCC
crashed mid-save). `work_id: null` checks every work.

#### Not served: `work_versions.new_work_version`, `work_versions.save`, `publish_versions.publish`
These write scene files and need a live DCC scene handler, so they are not
exposed to the hub in this phase (`works.create_from_file` only copies a file that
already exists). The DCC bridge runs its own in-process
`tik_manager5.engine.Engine` and calls `Engine.new_work_version` (TM4's Increment
Version), `Engine.save` and `Engine.publish` directly. The hub sees the results
through `events.poll`. A sidecar running inside a DCC serves them as the
`dcc.*` methods below.

### publishes and publish_versions

Every work has at most one publish, named after the work and created on its
first publish. Its publish versions are numbered in the publish's stream.

#### `publishes.of_work`
`{handle, work_id}` → `Record | null`: the work's publish, null before its first
publish.

#### `publish_versions.list`
`{handle, publish_id, include_deleted?: boolean = false}` → `{records: Record[]}` ordered by number.

#### `publish_versions.resolve`
`{handle, publish_id, pinned_number?: integer | null = null, via?: "live" | "promoted" = "live"}`
→ `Record | null`. With `pinned_number`, that exact publish version
(`RecordNotFound` if absent); otherwise the live publish version (`via: "live"`)
or the promoted one (`via: "promoted"`). Null when there is none.

#### `publish_versions.promote`
`{handle, publish_version_id, reason?}` → the promoted publish version `Record`. Writes a
`promoted` annotation on the publish (`{publish_version_id, number, latest_number, reason}`:
who, from which machine and why), then moves `promoted/<publish_id>` to it, forward or back
(TM4's Promote). Needs `promote` (Supervisor, Admin, Owner; TM4 left it to admins).

#### `publish_versions.consumers_of`
`{handle, publish_version_id}` → `{records: Record[]}`: work versions and publish
versions whose `inputs` include it.

#### `publish_versions.inputs_of`
`{handle, record_id}` → `{records: Record[]}`: publish versions a work version or
publish version consumed. `WrongKind` for other kinds.

#### `publish_versions.out_of_date`
`{handle, record_id}` → `{items: [{input: Record, current: Record | null}]}`:
consumed publish versions that are no longer their publish's live publish
version.

#### `publish_versions.dependencies`
`{handle, record_id, direction?: "up" | "down" = "up", depth?: integer = 6}` →
`{root: DependencyNode, hidden: integer, out_of_date: integer}`: the dependency tree
(TM5-30), from record indexes only (no file is read). `up` starts at a work version or
publish version and follows `inputs`; each child is a publish version it consumed, then
that one's inputs. `down` starts at the publish of `record_id`'s work (any of a work,
publish, work version or publish version) and lists the works whose work versions or
publish versions consumed any of its publish versions, one node per work with its newest
consumer of each kind, then the works using that work's publish, and so on. `depth` is
clamped to 1..20. A node reached again on its own branch (a cycle) or across branches has
`repeated: true` and no children. `hidden` counts records left out because the user
cannot read them; `out_of_date` counts nodes behind their publish's live version.

```ts
DependencyNode = {
  id: Id | null, kind: "work_version" | "publish_version" | "publish" | "work" | "unknown",
  work_id: Id | null, work_name: string, category: string, category_id: Id | null,
  path: string,                      // the subprojects and task above the work: "Assets / Hero / model"
  children: DependencyNode[], repeated?: boolean,
  // up, kind publish_version:
  number?: number, publish_id?: Id, live_id?: Id | null, live_number?: number | null,
  out_of_date?: boolean, deleted?: boolean, known?: boolean,  // known false: id not in project
  unsafe?: boolean,                  // a work version brought in unprotected (TM5-166)
  // down, kind work:
  work_version?: {id, number, uses_id, uses_kind, uses_number, out_of_date} | null,
  publish_version?: {id, number, uses_id, uses_kind, uses_number, out_of_date} | null,
                                     // uses_kind "work_version": an unsafe input
  current?: boolean,                 // the work's newest work version is the consumer
  latest_work_version_number?: number | null
}
```

Up nodes also carry `sources` (where the input came from, see `publish_versions.tracked_inputs`)
and, for a publish version input of a work version, `in_scene`. A work version's inputs are
the ones it stands for now: recorded at its save, plus ingests recorded since, minus
removals (TM5-175).

#### `publish_versions.closure`
`{handle, record_id, files?: boolean = true, verify?: boolean = false}` →
`{root, records: ClosureRecord[], files: ClosureFile[], missing, cycles, hidden, totals}`:
every dependency of a work version or publish version, each once (TM5-175). It follows the
inputs transitively with no depth limit and reaches every publish version and every work
version brought in unprotected; a record reached twice is listed once, with every version
that listed it in `via`. An input that leads back to a version on the way is a cycle:
`{from, to, path}` in `cycles`, its members marked `cycle: true`, not followed again.
Inputs that cannot be followed are reported in `missing` as `{id, reason, via}` (`unknown`:
not in this project or not synced here; `deleted`; `purged`: its files were removed from
disk), never skipped silently; deleted and purged ones stay in `records` too. `hidden`
counts inputs the user cannot read (left out, not followed). Index lookups only; with
`verify` every file is checked on disk and hashed.

```ts
ClosureRecord = {
  id: Id, kind: "publish_version" | "work_version", number: number, depth: number,
  via: Id[], work_id, work_name, category, category_id, path,
  deleted: boolean, purged: boolean, cycle: boolean,
  unsafe: boolean,                   // a work version brought in unprotected
  out_of_date: boolean, live_number: number | null, publish_id?: Id
}
ClosureFile = {
  record_id: Id, role: string,       // the element role, or "scene"
  path: string, abs_path: string,    // project-relative, and absolute at the studio
  sha256: string | null, size: number | null, folder: boolean, files?: number,
  storage: "studio" | "local",       // "local": saved on a machine, maybe not sent yet
  exists?: boolean, ok?: boolean, problem?: string | null   // with verify
}
root = ClosureRecord & {files: ClosureFile[]}   // the version itself and its own files
totals = {records, files, size, with_root, problems?}
```

#### `publish_versions.tracked_inputs`
`{handle, record_id}` → `{inputs: TrackedInput[]}`: what a work version or publish
version stands for now (TM5-175). `TrackedInput` is `{id, kind, number, known, deleted,
sources, in_scene}`. `sources` lists where it came from, in order: `carried` (the work
version it derives from had it), `ingest` (brought in through Tik Manager), `stamp` (the
DCC's input stamp), `path` (a file the scene reads is its element); for a publish version
`work_version`, `extractor`, `given`; `recorded` for a version saved before TM5-175.
`in_scene` is false when the DCC stamps what it brings in and found no stamp of it at the
save (kept, shown "not found in scene"), null when there is nothing to say.

#### `work_versions.record_ingest`
`{handle, work_version_id, input_id, mode?, role?, route?: string = "sidecar"}` → the
`input.<input_id>` annotation `Record`, or null when it was already recorded so. Records
that a publish version (or a work version, unprotected) was brought into the work
version's scene through Tik Manager, for a tool with no Tik Manager integration of its
own. The DCC bridge records its own ingests (Import, Reference, Ingest Work Version,
Update and Switch in the inventory) the same way. Needs `write_work_versions` on the work
version and read access to the input; `WrongKind` for an input that is no publish version
or work version of the project.

#### `work_versions.record_removal`
`{handle, work_version_id, input_id, route?: string = "sidecar"}` → the annotation
`Record`, or null when the work version does not have that input. Records that the input
was taken out of the scene (the inventory's Remove does this): the next work version no
longer carries it.

#### `publish_versions.verify`
`{handle, publish_version_id}` → `{ok: boolean, problems: string[]}`. Re-hashes
every file. Can be slow for large packages; use a longer HTTP timeout.

#### `publish_versions.headless`
`{handle, work_version_id, workflow?, notes?, ignore?, skip?, python?}` →
`{ok, message, details: string[], publish_version_id, number, steps, returncode}`.
Publishes a work version without its DCC open (TM5-109): the sidecar starts the DCC's
batch interpreter (`mayapy`, `hython`, `Nuke -t`, `blender -b`; `python` overrides it,
else `TIK_<DCC>_BATCH`, else the installed DCC's), which opens the scene and runs the
category's workflow (or `workflow`) with the same validators, extracts, gates and hooks
as the DCC's Publish button. `ignore` is `{plugin: reason}` for failed checks that may be
ignored; `skip` names optional extracts. A failed check, extract or hook veto comes back
as `ok: false` with the message the DCC shows (`returncode` 1); no batch interpreter is
`-32602`. Before the run the work version's dependency closure is checked: inputs that
are unknown, deleted or purged and dependency files not on disk come first in `details`
as `Warning: ...` lines (they do not stop the publish). Needs the `publish` permission. Runs for as long as the publish does: use a
long HTTP timeout.

### annotations

#### `annotations.set`
| param | type | |
|---|---|---|
| `handle` | string | |
| `target_id` | Id | the record to annotate (not an annotation) |
| `field` | `"label"` \| `"status"` \| `"note"` \| `"tag"` \| `"deleted"` \| `"relay"` \| `"subproject_type"` \| `"parent"` \| `"category_order"` | |
| `value` | any | `label`: non-empty string; `status`, `note`: string or null; `tag`: string or string[] (stored sorted, deduplicated; replaces the tag set); `deleted`: boolean (`true` tombstones, `false` revives); `subproject_type`: non-empty string, subprojects only; `relay`: the relay's address (`http(s)://host:port`) or null to stop using one, the project only (see `relay.status`); `parent`: a project or subproject id, subprojects and tasks only, checked as `structure.move`; `category_order`: a list of the task's category ids (`structure.order_categories`) |

→ the new annotation `Record`. Capabilities: `label`/`deleted`/`subproject_type`/`relay`/`parent`/`category_order` need `configure`;
`status`/`note`/`tag` need `review`. A submission's `ingest` state is not set here: the
`inbox.*` methods write it (`annotations.list` reads its history).
The engine fills `body.supersedes` (never pass it); the latest change wins, as
`docs/source/developers_guide/schema.md` (Annotations) describes.

#### `annotations.list`
`{handle, target_id, field}` → `{records: Record[]}`: every annotation of that
field on the target, by id. Notes are a log, so read them here. `field` is one of the
annotation fields or `metadata.<key>`, which lists that key's history on the record
(each set, and each unset as a null value). `tracker.<name>` lists a record's link history to that production
tracker (see trackers below); links are written by the `tracker.*` methods, not `annotations.set`.

### conflicts

Latest change wins (`docs/decisions/0003-latest-change-wins.md`): when two people change
the same field of the same record without having seen each other's change, both values
are kept as competing *heads*, the one with the greatest record id is shown and the field
is *conflicted*. Nothing is lost; these methods show it and let someone settle it.

#### `conflicts.list`
`{handle, record_id?: Id | null = null, subtree?: boolean = false}` →
`{conflicts: Conflict[]}`, ordered by record id, then field. With `record_id` null, the
whole project; else that record's conflicted fields, and with `subtree` also those of every
record under it. Records the principal may not read are left out; deleted records are
included (`deleted: true`), since a conflict on `deleted` itself is one of them. Fields:
`label`, `status`, `note`, `tag`, `deleted`, `subproject_type` and `metadata.<key>`, and
`parent` for a move that loops with a move made on another machine (`looped`).

```ts
Conflict = {
  target_id: Id, kind: string, label: string,   // the record whose field is conflicted (a version: "v003")
  parent_id: Id | null,       // its parent (a work version's work, a publish version's publish)
  path: string[],             // labels from the project down to the record
  deleted: boolean,           // the record is deleted now
  field: string,              // e.g. "label", "metadata.fps"
  key: string | null,         // the metadata key for metadata.<key>
  shown_id: Id | null,        // the annotation whose value is shown (values[0]); null when looped
  values: {                   // the competing values, the shown one first, then by descending id
    annotation_id: Id, value: any,
    by: string, host: string, // the writer's principal id and machine
    shown: boolean,
    text: string              // the value as it reads in a sentence: “Hero”, deleted, 25
  }[],
  text: string,               // e.g. "Renamed to “Hero” by adam and to “Villain” by john at the
                              // same time; showing “Villain”."
  looped: boolean             // a `parent` move (its one value) that loops with a move made on
                              // another machine: the record stays where it was created
}
```

#### `conflicts.resolve`
`{handle, target_id, field, annotation_id}` → the new annotation `Record`. Keeps the value
of `annotation_id` (one of the conflict's `values`) by writing it again through the ordinary
annotate path, editing rules and capabilities included (the same as `annotations.set` or
`metadata.set`/`metadata.unset` for that field). The engine fills `body.supersedes` with
every head it sees, so the field has one value again; the rule itself does not change.
`NotConflicted` (-32007) when `annotation_id` is not a competing value any more (someone
settled it meanwhile): refresh and look again. Writing any new value with `annotations.set`
settles a conflict the same way. Keeping a `looped` move writes null `parent` annotations
on the other moved records on its loop instead (each goes back where it was created) and
returns the last of them; refused with a sentence when no such set lets the move stand.

The hub's views carry the cheap part: `TreeNode`, `WorkVersionDetail` and
`PublishVersionDetail` each have `conflicts: string[]`, the conflicted fields of that record
(empty when none), so a client can badge them without another call.

### create

Each returns the new `Record`. Name clashes with a sibling on disk (compared
case-insensitively) fail with `NameCollision`; unusable names with `InvalidName`.

| method | params |
|---|---|
| `create.project` | `handle`, `name: string`, `settings?: object \| null`, `personal?: boolean` (see `project.create`) |
| `create.subproject` | `handle`, `parent_id: Id` (project or subproject), `name`, `subproject_type` (`asset`, `sequence`, `shot`, ... or a studio type) |
| `create.task` | `handle`, `parent_id: Id` (subproject or project), `name`, `categories?: string[] = []` (its first categories, in order, e.g. `["Model", "Rig"]`) |
| `create.tasks` | `handle`, `parent_ids: Id[]` (subprojects or the project), `name`, `categories?: string[] = []`. The same task under each parent; every parent is checked first, and one refusal writes nothing (`BatchRefused`, `data.problems: [{record_id, message}]`). Returns `{tasks: Record[]}` |
| `create.category` | `handle`, `task_id: Id`, `name` |
| `create.work` | `handle`, `category_id: Id`, `name` (may be empty; the record's name becomes `<task>_<category>_<name>`), `dcc` (`maya`, `houdini`, `nuke`, `blender`, ...) |

There is no `create.publish`: a work's publish is created by its first publish.

Names typed for a subproject, task or category must be non-empty, must not start or
end with a space or end with a dot, and must not contain `< > : " / \ | ? *` or
control characters (`InvalidName`). They must also be unique among the live siblings
of the same kind by label, and a new one must not land on a folder a sibling
subproject or task (deleted ones included) already owns on disk (`NameCollision`,
case-insensitive). `message` says which rule refused it, in words a person can act on.

### structure (editing subprojects, tasks and categories)

Records are write-once, so every edit is an annotation on the record. Each method
returns the annotation `Record`, needs `configure`, and emits a `record.created`
event, so other hubs see the change through `events.poll`. `WrongKind` if the id is
not a subproject, task or category.

| method | params | |
|---|---|---|
| `structure.rename` | `handle`, `record_id: Id`, `label: string` | a `label` annotation. Only the label changes: folders on disk keep the name the record was created with. Same name rules as above, against the live siblings of the same kind (the record itself excluded, so a case-only rename is fine) |
| `structure.delete` | `handle`, `record_id: Id` | a `deleted: true` annotation. The record and everything under it leave `project.tree` (unless `include_deleted`), `records.children` and `search.works`. No file is deleted or moved |
| `structure.restore` | `handle`, `record_id: Id` | a `deleted: false` annotation. Refused with `ParentDeleted` (-32007) while a record above it is deleted (restore that first), and with `NameCollision` when a live sibling of the same kind now has its label |
| `subproject.set_type` | `handle`, `subproject_id: Id`, `subproject_type: string` | a `subproject_type` annotation; `project.tree` reports the new type. Non-empty, no outer spaces |

`annotations.set` with `field` `label`, `deleted` or `subproject_type` on these kinds
applies the same rules, so no client can get around them.

#### A tracker-driven structure (TM5-145)

When a project's tracker link has `drives_structure` (see `tracker.link`), the tracker
owns the structure: `create.subproject` and `create.task` anywhere in the project, and
`create.category`, `structure.rename`, `structure.delete`, `structure.restore`,
`subproject.set_type` and the tracker's metadata keys (`metadata.set`, e.g.
`start_frame`) on a record linked to that tracker, fail with `PermissionDenied`
(-32001, `data.type` `StructureLocked`, `data.tracker` the tracker, e.g. `kitsu`) and a
message saying where to make the change,
e.g. "Shots/SQ010 is managed by Kitsu: add tasks there, then sync with Kitsu."
Records made here (not linked) stay free. Only the tracker sync (and Hide/Restore from
`tracker.resolve_finding`) writes there, as the service person `tik-tracker-sync`.

`create.subproject`, `create.task`, `create.category`, `structure.rename`,
`structure.delete` and `structure.restore` take `override_lock?: string`: a reason, from
someone with `configure`. The change goes through and the project gets a note
"Overrode Kitsu's structure lock: <reason>", so the history shows who and why.

### works, work versions and publish versions (editing from the hub)

Everything below a category, as TM4's right-click menus offer it. Every edit except
`works.create_from_file` is one annotation (records stay write-once, nothing on disk
moves or is deleted) and emits a `record.created` event, so other hubs see it through
`events.poll`. `WrongKind` (-32007) when an id is not of the kind the method names.

#### `works.create_from_file`
TM4's New Work from File (`create_work_from_path`) and Save Folder as Work.

| param | type | |
|---|---|---|
| `handle` | string | |
| `category_id` | Id | |
| `name` | string | what the artist typed; may be empty. The work is named `<task>_<category>_<name>` |
| `file_path` | string | absolute path of an existing file or folder on this machine; it is copied, never moved |
| `dcc?` | string \| null = null | `maya`, `houdini`, `nuke`, `blender`, `standalone`, ...; null: from the extension (`.ma .mb` Maya, `.hip .hipnc .hiplc` Houdini, `.nk .nknc` Nuke, `.blend` Blender, anything else and folders `standalone`) |
| `notes?` | string = `""` | the work version's notes |
| `vendor?` | string = `""` | who delivered it, recorded in the work version's `delivery` |

→ `{work: Record, work_version: Record, created: boolean}`. The file is copied to the
generated path in TM4's layout (`<subprojects>/<task>/<category>/<dcc>/<work>/<work>_v001.<ext>`)
through the normal save flow (claimed number, record, `latest` pointer, event). As in
TM4, when a live work with that name and DCC already exists, the file becomes its next
work version and `created` is false. A folder becomes a folder work version
(`<work>_v001/`, `folder: true`, each file's sha256 and size in `scene_files`). Every copy
is checked against its source by sha256 (TM5-107), the work version records `delivery`
(`{source_path, vendor?, received}`), and an image file (or a folder's first image) is the
thumbnail. Errors: `SourceFileError` (-32007) when the path is missing, unreadable, an
empty folder, a file with no extension, or the copy does not match (nothing is recorded); `InvalidName`
for a typed name the name rules refuse; `ParentDeleted` when the category or anything
above it is deleted; `NameCollision` when a deleted work still owns that folder (restore
it instead). Needs `write_work_versions`.

#### `templates.scenes`
`{handle, dcc?: string | null, category_id?: Id | null}` → `{templates: SceneTemplate[],
folders: {scope, path, exists}[]}`. Scene templates for Work from Template (TM5-149), from,
in the order they win: the project (`<project>/.tik/templates/scenes`, and TM4's
`<project>/_templates`), the studio (`<studio>/templates/scenes`, and TM4's
`<commons>/_templates`) and the user (`general.scene_templates`, `TIK_SCENE_TEMPLATES`,
else `scene_templates` beside the user's settings), searched to any depth. `dcc` keeps one
DCC's templates (`standalone` keeps all); `category_id` drops templates whose sidecar lists
other categories. `folders` says where it looked, for "no templates found in ...".

```ts
SceneTemplate = {
  id: string,            // "<scope>:<path in its folder>", e.g. "studio:maya/light_rig.ma"
  scope: "project" | "studio" | "user", label: string, dcc: string,
  path: string, folder: string, description: string,
  categories: string[],  // from <file>.template.json; [] suits every category
  thumbnail: string | null,
  shadowed_by: string    // the id of the template with the same label and DCC that wins
}
```

A template is a file plus an optional `<file>.template.json` beside it: `{label,
description, dcc, categories, thumbnail}` (the thumbnail relative to the file).

#### `works.create_from_template`
`{handle, category_id, template_id, name?: string = "", notes?: string = ""}` → `{work,
work_version, created}`, as `works.create_from_file` with the template's file and DCC.
The work version's `delivery` carries `template: {id, scope, label}`; notes default to
"From the template <label>". -32602 when the template is gone.

#### `works.direct_publish`
`{handle, category_id, name, file_path, notes, dcc?: string | null, vendor?: string = ""}` →
`{work, work_version, publish_version: Record, validations: object[] | null}`. TM4's Direct
Publish: `works.create_from_file`, then `publish_versions.snapshot` of the new work version.
Notes are required (checked before anything is copied). Needs `write_work_versions` and
`publish`.

#### `publish_versions.snapshot`
`{handle, work_version_id, notes}` → `{publish_version: Record, validations: object[] |
null}`. TM4's Publish Snapshot: the work version's file or folder, as it is, becomes a
publish version with one `snapshot` element (a folder records its sequences and pieces like
any bundle), copied and compared with the work version's `scene_sha256` before the commit;
`body.snapshot` records `{source, delivery?}`. The category's validators, or the selected
publish workflow's checks when a workflow file is selected, run first in the hub's process
with no DCC (plugins written for `standalone` or any DCC, given the file through
`get_scene_file()`); one that needs a DCC is recorded `unavailable`, and the engine's
publish gates decide. Notes are required. Errors: `SceneChanged`
(`PUBLISH_ERROR`) when the file changed since its save, `PublishGateError` when a required
validator failed. Needs `publish`.

#### `works.rename`, `works.delete`, `works.restore`
| method | params | |
|---|---|---|
| `works.rename` | `handle`, `work_id`, `label` | a `label` annotation. The name rules above apply; the label must be unique among the live works **of the same DCC** in the category (works of another DCC live in another folder). The folder and files keep the constructed name |
| `works.delete` | `handle`, `work_id` | a `deleted: true` annotation. The work, its work versions and its publish leave `project.tree` (unless `include_deleted`) and `search.works`; no file is touched |
| `works.restore` | `handle`, `work_id` | `deleted: false`. `ParentDeleted` under a deleted category/task/subproject; `NameCollision` when a live work of the same DCC took its label |

Each returns the annotation `Record` and needs `configure`.

#### `work_versions.delete`, `work_versions.restore`, `publish_versions.delete`, `publish_versions.restore`
`{handle, work_version_id}` / `{handle, publish_version_id}` → the annotation `Record`.
A deleted work version or publish version leaves `work_versions.details`,
`publish_versions.details` and friends unless `include_deleted`; its files stay. Restore
is refused with `ParentDeleted` while its work (or anything above it) is deleted. A
deleted publish version cannot be made live or promoted (`PublishError`); while the live
one is deleted, `live` resolves to the newest one left, and while the promoted one is
deleted nothing is promoted. Needs `configure`.

#### `publish_versions.set_live`
`{handle, publish_version_id, reason?}` → the publish version `Record`. Writes a `live_set`
annotation on the publish, then moves `live/<publish_id>` to it, forward or back (TM4's Set
Live). The next publish makes the new publish version live again. `PublishError` when it or
its publish is deleted. Needs `promote`. The pointers are a cache of these annotations:
`tik verify --repair-pointers` rebuilds one a sync folder lost.

#### `notes.add`
`{handle, record_id, text: string}` → the `note` annotation `Record`. Edits the notes of a
work version or publish version (TM4 lets you edit version notes). The record keeps the
notes it was saved with; `work_versions.details` and `publish_versions.details` report the
current text in `notes`. Needs `review`.

#### `notes.list`
`{handle, record_id}` → `{notes: NoteEntry[]}`: the notes it was saved with first, then
every edit (by record id: display order only, never a cross-machine order).

```ts
NoteEntry = { id: Id, text: string, author: string, at: string,   // at: display only
              original: boolean,     // the notes the record was saved with
              current: boolean }     // the text shown now (docs/source/developers_guide/schema.md, Annotations)
```

### metadata

TM4's metadata: `fps`, `resolution`, `start_frame`, `end_frame`, `mode`, `pre_roll`, ...
(TM4's `defaults/metadata.json`) and any studio key. The project, subprojects and tasks
carry it; everything below inherits the nearest value (docs/source/developers_guide/schema.md, Metadata). Every
change is one `metadata.<key>` annotation on the record (latest change wins) and emits a
`record.created` event, so other hubs see it through `events.poll`.

#### `metadata.get`
`{handle, record_id}` → `ResolvedMetadata`. Any record: a category, work or version sees
its task's metadata (`owner_id` names the task). Needs `read_meta`.

```ts
ResolvedMetadata = {
  record_id: Id, owner_id: Id,
  values: {[key: string]: any},          // what a DCC applies: {"fps": 25, "resolution": [1920, 1080]}
  items: MetadataItem[],                 // TM4's defined keys first (its order), then custom ones by name
  definitions: {key: string, type: string, default: any, default_text: string, enum?: string[]}[]  // keys an editor offers
}
MetadataItem = {
  key: string, value: any, text: string,       // text: how to show it ("1920x1080", "25", "true")
  type: string,                                // string, combo, boolean, integer, float, vector2Int, ...
  source: {id: Id, kind: string, label: string},   // the record that sets it (nearest up the tree)
  overridden: boolean,                         // source is this record
  inherited: any | null, inherited_text: string,   // what it would be without this record's value
  inherited_from: {id, kind, label} | null,    // null: nothing above sets the key
  conflicted: boolean,                         // concurrent edits; the shown value won the tie-break
  defined: boolean                             // a TM4 definition types the key
}
```

#### `metadata.set`
`{handle, record_id, key, value?, text?}` → the `metadata.<key>` annotation `Record`. Give
exactly one of `value` (JSON) or `text` (what a person typed, read by the key's type:
`25`, `23.976`, `1920x1080`, `true`, `[1, 2]`, or plain text). A key TM4 defines must match
its type (`start_frame` a whole number, `resolution` two whole numbers, `mode` one of
`global`, `asset`, `shot`); a custom key takes any JSON value except null. Only a project,
subproject or task (`WrongKind` otherwise). `InvalidMetadata` (-32007) for a refused key or
value. Needs `configure`.

#### `metadata.unset`
`{handle, record_id, key}` → the annotation `Record` (value null). The record's own value is
dropped and it inherits again (TM4's reset). `InvalidMetadata` when the record does not set
the key itself. Needs `configure`.

### hub views

Read-only calls shaped for the hub's browser, so it draws a page in one or two
round trips. Paths in results are absolute on this machine; a relative path that
would leave the project root is reported as `null`.

#### `project.tree`
`{handle, include_deleted?: boolean = false}` → `{nodes: TreeNode[]}`: every
project, subproject, task, category, work and publish, oldest first (by id). Records the
principal may not read are left out. Without `include_deleted`, a deleted node and
everything under it are left out. With it, deleted nodes come back with
`deleted: true` and their children with their own flag; a client showing deleted
items dims a node when it or any node above it is deleted. A node whose parent is
missing (not readable) should be dropped by the client together with its subtree.

```ts
TreeNode = {
  id: Id, kind: "project" | "subproject" | "task" | "category" | "work" | "publish",
  parent_id: Id | null,  // where it sits: a moved subproject or task's new parent (TM5-171)
  created_under?: Id     // on a moved subproject or task: the parent it was created under,
                         // whose folder still holds its files
  order?: number         // on a category: its place in the task's category_order
  name: string,          // body.name
  label: string,         // current label (annotation or name)
  type: string,          // current subproject_type (annotation, else body) for a subproject,
                         // dcc for a work or publish, else ""
  status: string | null, deleted: boolean,
  conflicts: string[],   // fields edited concurrently (see conflicts.list), e.g. ["label"]
  trackers: TreeTrackerLink[]  // production tracker links (see trackers below); [] for works and publishes
  deleted_info: {by: string, at: string, reason: string, purged?: {by, at}} | null
                         // when this record itself is deleted (TM5-148)
  omitted: {by: string, at: string, reason: string} | null
                         // on a task, work or publish that is omitted (records.omit)
  locked_by: string      // the tracker label that owns this record's structure ("Kitsu"),
                         // or "" (TM5-145); on the project node, see its trackers'
                         // drives_structure for adding subprojects and tasks
  created_by: string     // the principal that created the record (a work's creator)
  // On a task (TM5-157):
  task_kind?: "asset" | "shot" | "global"   // TM4's task type: the nearest `mode` metadata
                         // or asset/shot-typed subproject up the tree, else "global"
  assignees?: {id: string, name: string, initials: string}[]
                         // live assignment records, oldest first (decision 0007, TM5-176)
  task_status?: "not_started" | "in_progress" | "review" | "retake" | "done"  // tasks.set_status
  // On a work (TM5-157), from the index, no file calls:
  version_count?: number, latest_number?: number  // live work versions; 0 when none
  version_authors?: string[]  // principals who saved its live versions, sorted ("Mine")
}

TreeTrackerLink = {
  tracker: string,       // "kitsu"
  label: string,         // "Kitsu", for a badge
  entity: string,        // "project" | "root" | "asset_type" | "asset" | "episode" | "sequence"
                         // | "shot" | "task"
  id: string,            // the tracker's id
  name: string,          // the tracker's name when last synced (may differ from label)
  drives_structure?: boolean  // on the project node: the tracker owns the structure
}
```

A publish's id is derived from its work's id, so it sorts within the
millisecond its work was created, not after it.

#### `work_versions.details`
`{handle, work_id, include_deleted?: boolean = false, check_files?: boolean = true}` →
`{work_versions: WorkVersionDetail[]}` ordered by `body.number` (the claimed number,
never a timestamp).

With `check_files: false` the call makes no file system calls, so it stays fast for
hundreds of versions on a network share: `scene_exists` is null and `thumbnail_path` is
set whenever a thumbnail was recorded, whether or not the file is there. Ask
`files.exist` for the few paths that matter (the selected version).

```ts
WorkVersionDetail = {
  record: Record,                 // the work_version record
  abs_path: string | null,        // absolute scene path
  scene_exists: boolean | null,   // null with check_files: false
  thumbnail_path: string | null,  // absolute path, only when the image file exists
                                  // (with check_files: false, whenever one was recorded)
  status: string | null, deleted: boolean,
  published: boolean,             // a publish version was made from it
  inputs: Input[],                // what it stands for now (TM5-175): {id, number,
                                  // publish_id, publish_label, sources, in_scene}; see
                                  // publish_versions.tracked_inputs
  out_of_date: integer,           // how many inputs are behind (publish_versions.out_of_date)
  notes: string,                  // current notes: the last edit (notes.add), else body.notes
  notes_edited: boolean,          // notes.add was used on it
  conflicts: string[],            // fields edited concurrently (see conflicts.list)
  checks: {                       // validate while you work (TM5-108): what the fast
    scene_sha256: string | null,  // validators found after the last save, or null when
    results: Check[],             // none ran; Check as dcc.validate gives them
    issues: number,               // failed and warning results
    stale: boolean                // the scene was saved again since they ran
  } | null,
  review: ReviewSummary | null    // how its review stands; null: never sent (see reviews)
}
```

Errors: `WrongKind` if `work_id` is not a work.

#### `publish_versions.details`
`{handle, work_id, include_deleted?: boolean = false, check_files?: boolean = true}` →
`{publish_id: Id | null, live_id: Id | null, promoted_id: Id | null,
stable: {[branch]: {publish_version_id, number, path}},
publish_versions: PublishVersionDetail[]}` ordered by number: the publish
versions of the work's publish. `stable` names the LIVE and PROMOTED folders on disk
(setting `publish.stable_paths`) and the publish version each holds, read from their
`stable.json`; with `check_files: false` it says what the setting and the pointers ask
for, with no file system call. Before the first publish every field is null
and the list is empty. `check_files: false` works as in `work_versions.details`:
element `exists` is null. Errors: `WrongKind` if `work_id` is not a work.

```ts
PublishVersionDetail = {
  record: Record, is_live: boolean, is_promoted: boolean, deleted: boolean,
  elements: {role, path, abs_path: string | null, exists: boolean | null,
             size: number | null, sha256: string | null, entry: boolean,
             bundled: boolean,      // a folder (a bundle), hashed as a whole
             pieces: {[name]: {path, ...}}  // its pieces, path relative to the folder
                                            // (a sequential piece has its `sequence`;
                                            // each has extension, files, size, sha256)
             sequence: Sequence | null,     // the folder is one frame sequence
             sequences: Sequence[],         // the folder's sequences otherwise
             colorspace: string,            // as the extractor recorded it, or ""
             // What it is (TM5-167); empty, false or null before it was recorded:
             extension: string, extractor: string, preview: boolean,
             files: number | null,          // a folder's file count
             pieces_from: string            // "engine" when the engine made the pieces
            }[],
  inputs: {id: Id, number: number | null, publish_id: Id | null,
           publish_label: string | null,        // null fields: input record unknown here
           sources: string[], in_scene: null}[],  // as in WorkVersionDetail
  out_of_date: integer,                  // inputs that are behind, as in WorkVersionDetail
  thumbnail_path: string | null,         // the thumbnail kept in the package (TM5-167)
  notes: string, notes_edited: boolean,  // as in WorkVersionDetail
  conflicts: string[],                   // as in WorkVersionDetail
  review: ReviewSummary | null           // as in WorkVersionDetail
}

// Recorded when the folder was published (TM5-166); paths relative to the folder.
Sequence = {pattern: string, first_file: string, first: number, last: number,
            padding: number, count: number, missing: [number, number][],
            missing_count: number, colorspace?: string}
```

#### `files.exist`
`{handle, paths: string[]}` → `{exists: {[path: string]: boolean}}`: whether each
absolute path is a file or folder on disk now. A path outside the project root is
false without a look. Pairs with `check_files: false` above.

#### `presence.who_has_open`
| param | type | |
|---|---|---|
| `handle` | string | |
| `work_ids` | Id[] | at most 5000 |
| `include_self?` | boolean = true | include this sidecar's own actor. The artist's own DCC on this machine writes as the same `<user>@<host>` actor, so the hub keeps it on |
| `include_stale?` | boolean = false | |

→ `{works: {[work_id]: OpenBy[]}}`, each list ordered by the writer's `since`, then actor.

```ts
OpenBy = {
  actor: string, user: string, name: string, host: string, pid: number,
  since: string, heartbeat_at: string,   // writer's clock: display only
  beat: number,
  state: "live" | "assumed" | "stale",
  work_version_id: Id | null,          // the work version the writer has open, when it said
  work_version_number: number | null,  // its number, when this sidecar knows it
  dcc: string | null
}
```

Liveness follows `docs/source/developers_guide/schema.md` (Presence): the sidecar's tracker watches each
note's `beat` change on its own monotonic clock. Every call is one observation,
so the hub polls this at least once per liveness window (180 s; the hub polls
every 30 s). A note first seen is `assumed` until it is seen to change.

#### `search.works`
`{handle, query: string, limit?: integer = 100}` → `{hits: WorkHit[], truncated: boolean}`.
Works whose label, category label, task label or any subproject label above
them contains `query` (case-insensitive; blank is refused with `-32602`). The
work is tried first, then up the tree. Works under a deleted record are left
out.

```ts
WorkHit = {
  work: Record, label: string, category_id: Id, task_id: Id,
  path: {id, kind, label}[],            // project down to the category
  matched: "work" | "category" | "task" | "subproject" | "project",
  latest: Record | null                 // highest-numbered live work version
}
```

#### `pick.candidates`
`{handle, work_id: Id, extensions?: string[] = [], published_only?: boolean = false,
roles?: string[] = []}` → `{candidates: PickCandidate[]}`.
What a version picker offers for one work (TM5-168): the publish's LIVE and PROMOTED
pointers (the version each resolves to now), each publish version's elements, then each
work version (none with `published_only`), newest first, whose file has one of
`extensions` (any, when empty). A bundle element (a folder) whose pieces are single files
offers each fitting piece by name (a rig's Rig Extras offers each mesh's Shape Joints);
any other bundle offers the first fitting file inside it. `roles` keeps the elements of
those roles only, and then no work version. Deleted and
omitted versions are left out. Nothing is loaded. The hub's picker
(`tik-hub --pick KIND [--extensions .tr,.trg] [PROJECT]`) shows these and prints the
chosen one as a JSON line on its standard output; `tik_bridge.picker.pick` runs it for a
DCC or a tool.

```ts
PickCandidate = {
  id: Id,                               // the work or publish version
  kind: "work_version" | "publish_version" | "publish", number: integer,
  via?: "live" | "promoted",            // kind "publish": the pointer followed
  role: string,                         // the element's role; "" for a work version
  piece: string,                        // the bundle's piece offered; "" for none
  label: string, path: string,          // absolute, "/" separated
  work_id: Id, publish_id: Id | null    // what a reference that follows it names
}
```

#### `work_versions.context_for_path`
`{handle, path: string}` → `WorkVersionLocation | null`: the work version whose
scene file is `path` (absolute). Null when the file is outside the project,
unknown or its work version is deleted.

### dry runs and live checks (TM5-158)

What the hub's dialogs check while the artist types. None of them writes anything or
claims a number; the number shown is the one a save or publish would get now.

#### `naming.check`
`{name: string, what?: "subproject name" | "task name" | "category name" | "work name" |
"name" = "name"}` → `{ok: boolean, problem: string}`: whether a typed name can become a
folder (the engine's `check_name`), and the sentence saying why not ("Task name 'a:b'
cannot contain :."). Needs no project.

#### `work_versions.plan_new`
`{handle, category_id, name, dcc, file_format?: string | null}` → `Plan & {work_name,
existing_work_id: Id | null}`: Save New Work's dry run. The work's full name
(`<task>_<category>_<name>`), and the folder, file name and number its version would get:
the next version of a live work of that name and DCC (`existing_work_id`), else v001. A
null `file_format` is a folder work version (no extension).

#### `work_versions.plan_next`
`{handle, work_id, file_format?: string | null}` → `Plan & {work_name}`: the next work
version of a work (New Version, Ingest Version).

#### `publish_versions.plan`
`{handle, work_version_id}` → `Plan & {work_name}`: the publish version folder and number
a publish of this work version would get now (`file_name` is "").

```ts
Plan = {
  ok: boolean, problem: string,   // problem: why it cannot happen, a sentence; "" when ok
  folder: string, file_name: string, path: string,  // relative to the project root (POSIX)
  abs_folder: string, abs_path: string,             // on this machine
  number: number                                    // 0 when not ok
}
```

#### `notes.rule`
`{handle, what: "publish" | "work_version"}` → `{min_length: number}`: the shortest note
the project requires (settings `publish.notes_required`: `off`, `publish` or `always`, and
`publish.notes_min_length`); 0 when notes are optional. The engine refuses a publish or
save with shorter notes (`NotesRequired`, code -32007) whatever the client checked.

### where records are (TM5-159)

#### `paths.of`
`{handle, record_id}` → `{id, kind, label, link, folder, abs_folder, file: string | null,
abs_file: string | null, metadata_root: string | null, local: string | null}`: where a
project, subproject, task, category, work, work version, publish or publish version is on
disk, for Open folder and the Copy menu. Built from the names records were created with
(`Engine.folder_of`), so a renamed record still gives its real folder. `folder` and `file`
are relative to the project root (POSIX; "" is the root); `file` is a work version's scene
file (null for a folder work version and every other kind); a publish version's folder is
its package. `link` is `tik://<project id>/<record id>`, which survives renames and moves.
`local` is the local copy's folder once local work exists; null now. `tik path` prints the
same from the command line.

### the Info view and continuing a version (TM5-160)

#### `records.info`
`{handle, record_id}` → `RecordInfo`: everything about one record, for the hub's Info view
and its Copy as JSON.

```ts
RecordInfo = {
  envelope: {kind, id, parent_id, schema_version, created_by, created_at, host, revision},
  label: string,
  written: Written,          // who wrote the record
  body: object, meta: object,// as written (meta.tm4 for an imported TM4 record)
  current: {[field]: any},   // each annotated field's current value (not notes)
  history: (Written & {id, field, value, current: boolean, conflicted: boolean})[],
  references: {role: "under" | "continued from" | "worked from publish version" |
               "published from" | "input", id, kind: string | null, label}[],
  where: PathsOf | null      // paths.of
}
Written = {actor: string, seq: number | null, by: string, host: string, clock: string}
```

`clock` is the writer's clock (`created_at` as the machine that wrote it read it), labelled
so in the hub. `actor` and `seq` are the writer's own event count, which orders one
writer's records; `seq` is null for a record no event names (found by a scan). `history`
is every annotation on the record (notes, labels, deletes, live, promote, metadata),
sorted by field, then actor, then seq: never across machines by clock.

#### `work_versions.continue_from`
`{handle, work_version_id, notes?: string = ""}` → `Record`: TM4's "save as new version"
from an old one. The old work version's file or folder is copied, verified by sha256, as
the next work version of its work, `derived_from` the old one. The project's notes rule
applies (`NotesRequired`); a missing file is `SourceFileError`.

### moving, duplicating and ordering structure (TM5-171)

TM4 cannot move a subproject or task, duplicate a branch, or order a task's categories.
None of these moves or copies a file: paths always come from the names and parents
records were created with (`paths.of`), so new versions of a moved task keep writing to
its original folder.

#### `structure.move`
`{handle, record_id, parent_id, override_lock?}` → `Record` (the `parent` annotation): put
a subproject or task under another project or subproject of the same project. The tree
(`project.tree`'s `parent_id`, with `created_under` naming the original parent), metadata
inheritance, deletes and permissions follow the new parent. Latest change wins and
concurrent moves show as a conflict, like any annotation. Concurrent moves of two
records that loop leave each where it was created, and each shows as a conflicted
`parent` (`looped: true`, see `conflicts.list`) until one of them is kept or moved again.
Refused: into itself or below
itself, outside its project, under a deleted record (`ParentDeleted`), beside a live
sibling with the same label (`NameCollision`), or onto a category. Moving it back where it
was created writes null.

#### `structure.duplicate`
`{handle, record_id, parent_id, name}` → `{record: Record, written: number}`: copy a
subproject or task and the live structure under it (subprojects, tasks, categories in
their order, the metadata set on each) under `parent_id` as `name`. Works, versions,
publishes and files are never copied. A name that is taken refuses before anything is
written.

#### `structure.order_categories`
`{handle, task_id, category_ids: Id[], override_lock?}` → `Record` (the `category_order`
annotation): the task's categories in this order everywhere (`records.children`,
`project.tree`'s `order`); categories it leaves out follow in creation order. Each id once,
and only the task's own.

### support: diagnostics, logs and the opt-in update check (TM5-162)

Every process (the hub, the standalone sidecar, each DCC's sidecar) writes its own rotating
JSON-lines log, `<kind>.jsonl` (2 MB, five old files kept), in the user's Tik folder beside
the local cache (`%LOCALAPPDATA%\Tik\logs`, `~/Library/Caches/Tik/logs`,
`~/.cache/tik/logs`; `TIK_LOG_DIR` overrides it), at the `general.log_level` setting. Only
Tik's own loggers write there, never a DCC's. Each line holds `time` (this machine's
clock, for reading only), `level`, `logger`, `message`, `process`, `session` (new every
run), `pid`, and `context` or `exception` when there is one. An uncaught exception is
written there before Python reports it.

#### `support.diagnostics`
`{handle?}` → `Diagnostics`: `engine_version`, `python_version`, `os`, `platform`,
`machine`, `pid`, `host`, `principal`, `studio_folder`, `project` (`{id, label, root}`
with a handle), `log_file`, `log_folder`, `log_level`, `log_session` and `log_tail` (this
process's last 40 log lines). The hub adds its own version, PySide6 and Qt, the DCC and
its version, the access mode and its own log file (Help > Copy Diagnostics).

#### `support.bundle`
`{handle?, path, extra?, verify?: true}` → `{path, files}`: a zip at `path` with
`diagnostics.json` and `.txt` (support.diagnostics plus `extra`), `settings.json` (every
setting resolved, any field named like a token, password, secret or API key replaced by
`<redacted>`), `verify.txt` (`tik verify` on the open project) and `logs/` (the end of
every `*.jsonl*` file in the logs folder). Nothing is sent anywhere.

#### `support.check_updates`
`{handle?}` → `{status, current, message, release, approved, channel}`. **Makes no
network call unless `updates.check` is on**; off, `status` is `off`. `updates.feed` is
empty (Tik Manager's public GitHub releases), an `https://` URL of the studio's own feed,
or a feed file (read with no network). A studio feed is `{approved?, releases: [{version,
channel, url, installer, sha256, notes}]}`. `approved` or `updates.pinned` is the version
the studio rolls out: it is the only one offered (`approved: true`, "your studio approved
5.1.2"). Otherwise the newest release of `updates.channel` (`stable` skips pre-releases).
`status` is `off`, `offline` (no DNS, proxy, timeout: never an error), `error` (the feed
is not valid JSON), `current` or `newer`.

#### `support.download_update`
`{handle?, release, folder?}` → `{path, sha256}`: fetch `release.installer` (into the
temp folder's `tik-updates` by default) and keep it only when its SHA-256 matches the
feed's `sha256` or its `sha256_url` (the `.sha256` file the packaging publishes). Refused
(`InvalidParams`) when the check is off, with no installer or hash, or on a mismatch.

### settings (user, project and studio settings)

What Tik Manager 4's Settings dialog holds, at three scopes, nearest first: **user** (this
person on this machine, a JSON file), **project** (`setting.<section>.<key>` annotations on
the project record) and **studio** (the same annotations on the studio record in the studio
folder's own store, `<studio folder>/.tik-studio`), then the built-in default (decision 0011,
docs/source/developers_guide/schema.md, Settings). Every method works with no project open: `handle` is optional and
nullable, and without it the project scope is left out.

#### `settings.get`
`{handle?}` → `ResolvedSettings`.

```ts
ResolvedSettings = {
  where: {user: string,                                  // the user settings file
          project: {id: Id, name: string} | null,
          studio: StudioStatus | null},                 // see studio.show
  sections: {name: string, label: string, help: string,
             scopes: ("user" | "project" | "studio")[],   // where its settings are set
             definitions: boolean,                        // keys are names a studio adds (categories, metadata)
             keys: ({key, type, default, label, help, choices?, dccs?} & FormRules)[]}[],   // fixed keys (definitions: [])
  items: SettingItem[]
}
// TM5-165: the one form schema (tik_manager5.core.forms) every declared form shares:
// settings keys, plugin settings (CatalogPlugin.settings) and metadata definitions.
FormRules = {
  min?: number, max?: number,          // each number of a vector too
  decimals?: number,                   // a float field's decimals
  placeholder?: string,                // what an empty text field means
  required?: boolean,                  // may not be left empty
  visible_if?: {key: string, equals: any}[]   // shown while every named key of the same
}                                             // form holds that value (a list: any of them)
SettingItem = {
  section: string, key: string, value: any,
  source: "user" | "project" | "studio" | "default",       // the nearest scope that sets it
  scopes: {user?: any, project?: any, studio?: any},       // what each scope sets
  default: any, type: string, text?: string,               // text: fixed keys, as parse_text reads it
  conflicted: ("project" | "studio")[]                     // concurrent edits at that scope
}
```

Sections: `general` (user: `studio_folder`, `user_templates`, `log_level`: `debug`, `info`,
`warning` or `error`, how much each process writes to its log file), `updates` (user or
studio: `check`, off by default, `automatic`, `channel`, `feed`, `pinned`; see support),
`help` (user or studio: `docs_url`, `issues_url`, `support_link`), `viewers` (user or studio,
TM5-172: the programs that open Alembic, USD, FBX, image, sequence and video files),
`projects` (user or studio, TM5-172: `root_windows`, `root_linux`, `root_darwin`, the folder
Set Project lists, and `bookmarks`, each a folder path or `{path, project_id}`; the hub
keeps the user's own in `hub.json` on top of these), `preview` (project or
studio: TM4's preview settings, `thumbnail_resolution` included), `categories` (project or
studio definitions: `{name: {type: "" | "asset" | "shot", archived: boolean}}`, TM4's order
first) and `metadata` (project or studio definitions: `{key: {type, default, enum?}}`, typing
`metadata.set`).

#### `settings.set`
`{handle?, scope, section, key, value}` → `ResolvedSettings`. A null `value` unsets the key at
that scope, so it inherits again. A project or studio value is one annotation (needs
`configure`); a user value rewrites the user's file. `InvalidSetting` (-32007) for an unknown
section or key, a scope the section is not set at, or a wrong value; `InvalidParams` for the
project scope with no `handle`, or the studio scope with no studio folder.

#### `settings.apply`
`{handle?, changes: {scope, section, key, value}[]}` → `ResolvedSettings`. The changes in order,
as the Settings window's Apply sends them. A failing change stops the rest; the earlier ones
stay.

#### `settings.localize_path`
`{handle?, path}` → `{path, exists, local_root}`. `path` written under any mount of the
projects root that the `paths` settings list (user and studio, plus the open project's with a
`handle`), rewritten under this machine's root (`local_root`: the first alias of this OS that
exists). Unchanged when no alias matches. The hub uses it to reopen a recent project saved
from another OS or an old mount.

### studio (the studio's identity)

A studio is made only on purpose and has a permanent random uid (decision 0013,
docs/source/developers_guide/schema.md, People, access and studios). Writing a studio setting to a folder with no
studio fails with `StudioNotFound` (-32022) and creates nothing; reading a studio never
writes.

```ts
StudioStatus = {folder: string, uid: Id | null, short_uid: string,   // short_uid: last 6 hex digits
                name: string, exists: boolean,     // a studio record lives there
                reachable: boolean,                // the folder can be read now
                writable: boolean,                 // this person can write its store
                damaged: boolean}                  // a studio store without its record
```

#### `studio.show`
`{folder?, handle?}` → `StudioStatus | null`. The given folder, else the open project's
studio, else the user's studio folder; null when there is none. With a `handle` (and no
`folder`) it also says which studio the project uses and why:

```ts
StudioStatus & {choice: {
  why: "explicit" | "accepted" | "bound" | "override" | "default" | "none",
  binding: {uid, name, roots} | null,    // the project's own studio annotation
  accepted: boolean,                     // the studio accepted the project (the studio lock)
  locked: string,                        // "" or why the project is read-only here
  refused: string,                       // "" or why TIK_STUDIO was not used
  text: string}}                         // one sentence, as `tik studio show --project` prints
```

A project bound to a studio this machine does not know answers `exists: false` with the
binding's `uid` and `name`, and `choice.locked` set. Every change to it then fails with
`ReadOnlyProject` (-32001) until `studio.locate`.

#### `studio.locate`
`{handle, folder}` → as `studio.show`. Locate the studio of a project bound to an unknown
studio: `folder` must hold a studio with the binding's uid (`WrongKind`, -32007, otherwise).
It joins the known studios and the project can be changed again at once.

#### `studio.known`
`{}` → `{studios: {uid, name, folders, last_seen, folder, default}[]}`. The studios this machine
has opened, most recent first (`folder`: this OS's; `default`: it is the studio folder in use).

#### `studio.forget`
`{uid}` → as `studio.known`. Take a studio off this machine's list and nothing else: its folder
is not touched, and opening one of its projects lists it again. `WrongKind` (-32007) for the
studio folder in use, `StudioNotFound` (-32022) for a studio not on the list.

#### `studio.projects`
`{folder?, handle?}` → `{projects: StudioProject[], released: StudioProject[], can_release:
boolean, reason: string}`. The projects the studio accepted, and those it released, by name;
`reason` says why this person may not release one or take it back. Only the studio folder is read.

```ts
StudioProject = {id: Id, name: string,     // the name when the studio accepted it
                 roots: {windows?, linux?, darwin?},
                 folder: string,           // this OS's root, "" when it has none
                 accepted_at: string}
```

#### `studio.release`
`{folder?, handle?, project_id}` → as `studio.projects`. A `released` annotation on the studio's
`studio_project` record (needs `manage_access`): see schema.md, The studio lock, for what stops
applying. Always as the login. `InvalidParams` for a project the studio does not have.

#### `studio.take_back`
`{folder?, handle?, project_id}` → as `studio.projects`. Undoes `studio.release` (needs
`manage_access`): the studio's roles, grants and access mode apply again. The project is not
written. `InvalidParams` for a project it has not released, `WrongKind` (-32007) when another
studio this machine knows accepted it since.

#### `studio.init`
`{folder, name, use_as_default?}` → `StudioStatus`. Make `folder` (which must exist) a
studio named `name`, with a new uid; on a studio from before uids, only its uid is added.
`use_as_default` (default true) makes it the user's studio folder when they have none.

#### `studio.rename`
`{folder?, handle?, name}` → `StudioStatus`. A `label` annotation; the uid never changes.

### access and principals (who acts, and the studio's people)

Who acts is decided by the sidecar, not the caller (decision 0013, docs/source/developers_guide/schema.md, People,
access and studios). The OS login comes from the process token (never `USERNAME`, `USER` or
`LOGNAME`); a login bound to a studio person acts as that person on every machine, an
unknown login in a studio is a newcomer `login:<login>`, and a personal project (no studio)
acts as the login itself. A requested principal (`TIK_USER`, `--user`) is honoured only in
access mode `open` or when a service (`tik-sidecar --service`) acts for someone; otherwise
`project.open` fails with `PermissionDenied` (-32001) naming the login. The same login gives
the same principal id and the same record actor in the hub, the CLI and every DCC.

```ts
Identity = {principal: {id, name, type}, login: string, host: string,
            source: "person" | "newcomer" | "login" | "requested" | "explicit",
            assured: boolean,          // false when the login is not the evidence
            acting_for: string,        // the service acting for principal, or ""
            studio_uid: string}
Person = {id: Id, name: string, type: "user" | "service" | "external", email: string,
          initials: string, logins: string[], aliases: string[], restricted: boolean,
          active: boolean, display_name: string}   // "Name (inactive)" once deactivated
Seen = {id: string, login: string, name: string, hosts: string[], requested: boolean,
        message: string, records: number}
```

People live in the studio store: changing them needs write access to the studio folder
(`PermissionDenied` otherwise), so a studio folder only admins can write really protects
them. Names and logins are unique (`NameCollision`, -32004).

#### `access.whoami`
`{handle?}` → `{principal, identity: Identity | null, studio: StudioStatus | null, mode,
mode_label, role, chip, names}`. `role` is the label of the person's highest role here ("Artist");
`chip` reads "Adam Young · Artist · Studio X · 3f9a1c · Guardrails". Who acts in the open project (else in the user's studio), how they were
found, the access mode (`open`, `guardrails`, `enforced`) with its fixed label, and the chip
text every client shows. `identity` is null for a sidecar given an explicit principal.
`names` (for an open project, else `{}`): `{author: display name}` for every person id,
login and alias of the studio, and "unknown (TM4: Generic)" for a TM4 user an import brought
in that no person claims (TM5-126). Clients show `created_by` through it.

#### `access.request`
`{handle, message?}` → `{requested: true}`. A newcomer's Request access: an advisory note
in the project that the People page lists through `principals.seen`.

#### `principals.seen`
`{handle}` → `{seen: Seen[]}`. Who works in the open project but is not a person of its
studio: access requests first, then the logins records were written by. Each can be added
as a person or bound to an existing one.

#### `principals.list`
`{handle?, folder?}` → `{people: Person[]}`. The studio's people by name, inactive last.

#### `principals.create`
`{handle?, folder?, name, logins?, email?, initials?, principal_type?}` → `Person`. A
principal record with a new id in the studio.

#### `principals.update`
`{handle?, folder?, id, name?, email?, initials?, restricted?}` → `Person`. Only what is
given changes; a rename is a `label` annotation, the id never changes.

#### `principals.bind_login`
`{handle?, folder?, id, login, unbind?}` → `Person`. Bind an OS login to a person (Bind to
existing person), or with `unbind` take it away. Records written earlier as that login
stay theirs (the login becomes an alias).

#### `principals.deactivate`
`{handle?, folder?, id, reactivate?}` → `Person`. A person who left: their records stay
theirs and read "Name (inactive)", and their login acts as a newcomer again. `reactivate`
brings them back.


#### Roles, grants and the access mode

Who may change what is decided by the project's access mode (`open`, `guardrails`,
`enforced`; the studio's is a floor a project can raise, never lower), never by the caller.
In `guardrails` every local engine checks roles, grants and TM4's owner rules on every
call; a refusal is `PermissionDenied` (-32001) whose message names what is needed, the role
that allows it and who can grant it, for example "Adam: Create, rename or restore structure
on SQ010 needs Lead. Leads: John. Ask John. (Guardrails: prevents mistakes, not a lock.)".
Reads are never refused. docs/source/developers_guide/schema.md lists the capabilities and role presets.

```ts
Role = {name: string, label: string, capabilities: string[], description: string,
        preset: boolean, tm4: string}            // tm4: "2 Experienced" for lead
Grant = {id: Id, principal_id: Id, name: string, role: string | null, role_label: string,
         capabilities: string[], scope_id: Id, project_id: Id | null,
         where: string,                           // "Studio", or the scope's label
         recovery: {os_login, host, reason} | null, created_by: Id}
```

#### `access.can`
`{handle, checks: {action, target_id}[]}` → `{results: {action, target_id, capability,
allowed, reason, role, granters}[]}`. Whether the acting person may do each action, so the
hub greys out what they may not before anyone clicks. `action` is an engine action
(`publish`, `create_task`, `promote_publish_version`, `annotate.status`, ...) or one of
`delete`, `restore`, `rename`, `note`, which follow TM4's owner rules for that record (your
own unpublished work needs only `write_work_versions`). A read-only project answers its
reason.

#### `grants.list`
`{handle?, folder?}` → `{grants: Grant[], owners: Id[], recoveries: Grant[], roles: Role[],
mode}`. The grants that apply (the studio's; with a handle, studio-wide ones and the open
project's), live owners, owner recoveries no other owner acknowledged yet (show a red
banner), every role. A personal project answers its own project-store grants.

#### `grants.set_role`
`{handle?, folder?, principal_id, role, scope_id?}` → `grants.list & {grant: Grant | null}`.
Give a person a role at a scope in one call: the open project (default with a handle),
the studio (default without), or a subproject, task or category of the open project ("Lead
on Shots/SQ010"; the studio's own record id is the studio scope). The old grant at
that scope is revoked; a null `role` only revokes. Refused (`PermissionDenied`) for your
own grants, for more than you hold there, for `owner` or `manage_access` unless you are an
owner, and when it would leave the studio without an owner.

#### `grants.revoke`
`{handle?, folder?, id}` → `grants.list`. The same rules.

#### `grants.acknowledge`
`{handle?, folder?, id}` → `grants.list`. Another owner acknowledges an owner recovery
(`tik studio recover-owner`); its banner goes.

#### `access.preview`
`{handle?, folder?, mode?, role?, capabilities?}` → `{losses: {id, name, lost: string[]}[]}`.
Who would lose what when the mode changes, or when `role` is given `capabilities`. Nothing
is written.

`settings.get` also answers `can_write: {user, project, studio}` and `managed_by: {project:
string[], studio: string[]}`: show pages the person may not change read-only, "Managed by
John".

#### `studio.plugins`
`{handle?, folder?}` → `{required: boolean, files: {scope, file, path, sha256, approved,
changed}[], approved: {sha256, file, scope}[]}`. Every studio plugin file (and the open
project's `.tik/plugins`) with its hash. `required`: the studio is outside access mode open,
so only approved files are imported. `changed`: an earlier version of the file was approved.

#### `studio.approve_plugins`
`{handle?, folder?, files?: {sha256, file, scope}[], revoke?: sha256[]}` → `studio.plugins`.
Approve files (as `studio.plugins` lists them) or take approvals back: `plugin_approval`
studio settings. Needs `manage_integrations` (Admin).

#### `studio.import_tm4`
`{commons, into?, name?, dry_run?, logins?: {[tm4_name]: login}}` → `CommonsPlan` (dry run)
or `CommonsImport`. Turn a TM4 commons into a studio, as `tik studio import-tm4` (TM5-126):
`into` defaults to the commons folder itself; a studio already there is updated. Passwords
are never read. A login is bound only when `logins` gives it (the hub pre-fills the proposed
ones for the admin to check); TM4's four seeded accounts arrive deactivated with none.
Re-running is safe: person ids derive from the commons id and the TM4 name.

```ts
CommonsPlan = {folder, commons_id: string | null, name,
               settings: {section, key, value}[],   // only what differs from the defaults
               templates: string[],                 // structures beyond TM4's five
               people: {tm4_name, name, initials, email, level, role, login, seeded}[],
               plugins: string[],                   // to approve (studio.approve_plugins)
               notes: string[]}                     // what TM5 cannot hold, never guessed
CommonsImport = {studio: StudioStatus, made: boolean, settings: number, templates: string[],
                 people: {...person, id, bound_login, state}[], plugins: string[],
                 notes: string[]}
```

#### `records.history`
`{handle, record_id}` → `{history: HistoryEntry[]}`. The record's creation, then every change
to it, oldest first in causal order: one machine's changes in their own order, a change after
the ones it superseded, never by wall clock across machines.

```ts
HistoryEntry = {id: Id, change: "created" | "changed" | "note", field: string, value: any,
                by: Id, by_name: string, host: string,
                at: string,          // the writer's own clock: shown, never used to order
                actor: string, identity: {login, host, source, acting_for?} | null,
                current: boolean,    // the value in force (notes: always)
                concurrent: boolean} // the same field changed elsewhere at the same time
```

### plugins (publish plugins)

A publish loads its validators, extractors and ingestors from installed packages' entry
points, then from the plugin folders in this order: studio (`<studio folder>/plugins`, TM4's
commons layout `<dcc>/validation|extract|ingest` included), project (`.tik/plugins`), user
(`plugins` next to the user's settings file), then `TIK_PLUGIN_PATH`. A later folder replaces
an earlier one's plugin of the same kind, DCC and name (`tik_manager5.plugins.folders`).

#### `plugins.list`
`{handle?, dcc, entry_points?}` → `{folders: {scope, path, exists, needs_approval}[],
plugins: PluginInfo[], errors: {origin, source, message, traceback}[], blocked: {source,
scope, sha256, reason}[]}`. Loads the plugins as a publish in `dcc` would, in the sidecar's
Python: a plugin that imports the DCC's own module is listed under `errors` here. A studio or
project plugin the studio has not approved (outside access mode open) is never imported: it
is in `blocked`, and in `errors` with origin `approval` and the reason.

#### `plugins.catalog`
`{handle?, dccs?: string[] | null, entry_points?, actions? = false}` → `{dccs,
plugins: CatalogPlugin[], errors}`. What a category's `validations` and `extracts` can name,
for the category editor: Tik Manager's own plugins (`tik_bridge/plugins`, scope `builtin`) and the studio,
project and user folders', loaded for each DCC (default maya, 3dsmax, houdini, blender,
nuke). With `actions: true` the hook plugins a workflow can run as `action` steps follow the
validators and extractors, sorted by label (TM5-199).

```ts
CatalogPlugin = {
  kind: "validator" | "extractor" | "action",      // "action": a hook, with actions only
  name: string, label: string, description: string,
  scope: string, ignorable: boolean, optional: boolean, extensions: string[],
  dccs: string[],                                  // the DCCs that have it
  dcc_extensions: {[dcc: string]: string[]},       // what it writes in each of them
  target: "scene" | "package" | "",                // what a validator checks, "" for others
  enabled_by_default: boolean,                     // true when the plugin does not say
  requires: string[],                              // element roles it needs from earlier steps
  produces: string[],                              // element roles it writes
  stage?: "before_extract" | "after_extract",      // actions: where an automatic one goes
  automatic?: boolean,                             // actions: every publish runs it, listed or not
  settings: {[key: string]: ({default, type, label, choices: any[], help,
                              from_metadata?: string}   // the metadata key that feeds it
                             & FormRules)               // min, max, visible_if... (TM5-165)
                           | {group: {...}}}
}
```

#### `plugins.overview`
`{handle?, dccs?: string[] | null, entry_points?}` → `{dccs, folders: PluginFolder[],
plugins: OverviewPlugin[], errors: OverviewError[]}`. The hub's Plugins view and `tik
plugins list` (TM5-110): every validator, extractor, ingestor and hook once per scope,
loaded as a publish in each DCC loads them (default maya, houdini, nuke, blender, 3dsmax,
standalone), including the ones a later scope replaces.

```ts
OverviewPlugin = {
  kind: "validator" | "extractor" | "ingestor" | "hook", name: string, label: string,
  description: string, scope: "builtin" | "package" | "studio" | "project" | "user",
  version: string, api_version: number, dcc: string,   // "*": any DCC
  dccs: string[], source: string, origin: string, sha256: string | null,
  replaced_by: string,           // the scope of the plugin that wins over this one, or ""
  fast?: boolean, target?: "scene" | "package", ignorable?: boolean,   // validators
  role?: string, optional?: boolean,                                    // extractors
  roles?: string[],                                                     // ingestors
  records?: string[], stage?: string,                                   // hooks
}
OverviewError = {
  source: string, origin: string, scope: string, message: string, traceback: string,
  dcc_only: string,              // the DCC module it needs ("maya"): loads only in the DCC
  dccs: string[],
}
```

#### `plugins.new`
`{handle?, kind, name, dcc? = "*", scope? = "user", label?}` → `{path, name, kind,
scope}`. Writes a commented template that works as it is (`tik plugins new`) into the
user's, the open project's (`.tik/plugins`) or the studio's plugin folder, under `<dcc>/`
when `dcc` is not `*`. A bad name, no studio folder or an existing file is `-32602`.

### relay

A project may claim its version numbers through a relay (`docs/decisions/0004-relay.md`):
a `relay` annotation on the project record names it, and each machine keeps the project's
secret in its own settings file (`tik relay use`). The sidecar never returns the secret.

#### `relay.status`
`{handle}` → `RelayStatus`. Asks the relay with a signed `status` call (2 s timeout, no
retry), outside the project's lock, so a slow relay never stalls other calls. The hub calls
it when a project opens and every 30 s with presence.

```ts
RelayStatus = {
  configured: boolean,     // the project names a relay
  url: string | null,      // its address
  state: "off"             // no relay: numbers come from claim files alone
       | "connected"       // the relay answers and accepts this machine's secret
       | "unreachable"     // nothing answers there: saving a new version fails
       | "rejected"        // it answers but refuses the secret
       | "no_secret"       // this machine has no secret for the project
       | "offline",        // offline mode is on here: claims skip the relay
  message: string          // a sentence for a tooltip, "" when off
}
```

### trackers (production tracker sync)

Link a project to a production tracker (`tracker`: `"kitsu"`, `"ftrack"` or `"flow"` for
Flow Production Tracking; SyncSketch will use the same methods), pull its assets, sequences,
shots and tasks into subprojects, tasks and categories, and post publish versions back to
the tracker's tasks. The design is `docs/decisions/0005-production-trackers.md` and
`docs/decisions/0008-ftrack-and-flow.md`; the records are in `docs/source/developers_guide/schema.md` (Production
trackers).

Every link is a `tracker.<name>` annotation (latest change wins): on the project it holds
the server and tracker project, on a subproject, task or category the tracker entity it
mirrors. **Logins never enter the project.** They come from the environment
(`TIK_KITSU_TOKEN`, or `TIK_KITSU_LOGIN` and `TIK_KITSU_PASSWORD`; ftrack:
`TIK_FTRACK_API_USER` and `TIK_FTRACK_API_KEY`; Flow: `TIK_FLOW_SCRIPT_NAME` and
`TIK_FLOW_SCRIPT_KEY`, or `TIK_FLOW_LOGIN` and `TIK_FLOW_PASSWORD`) or the user's own
`trackers.json` (`TIK_TRACKERS_CONFIG`, else `%APPDATA%\Tik\trackers.json` on Windows,
`~/Library/Application Support/Tik/trackers.json` on macOS, `$XDG_CONFIG_HOME/tik/trackers.json`
elsewhere), written readable by the user only. No method returns a password or token.

**A sign-in keeps the session, never the password (TM5-146).** `tracker.login` (and a
browser sign-in) keeps what the tracker gave back: Kitsu's access and refresh tokens, Flow's
refresh token, or the API key a person typed for ftrack or a Flow script. The secret goes
to the operating system's store: Windows DPAPI, the macOS login Keychain (`security`), or a
Linux desktop's Secret Service (`secret-tool`, GNOME Keyring, KWallet), and `trackers.json`
keeps only who it is and where the secret is (`{"kind": "session" | "key", "login",
"secret": {"store", "key"}}`). With no OS store (a headless box, a container), the session
token stays in `trackers.json`, readable by the user only, and `secret_store` says so.
`TIK_SECRET_STORE` (`dpapi`, `keychain`, `secret-service`, `file`) picks one. A renewed
session is kept again as it changes; a `password` left in `trackers.json` by an older
version still signs in once, and the session it opens replaces it. The sidecar keeps one
signed-in adapter per server and login for 15 minutes (`tracker.projects`,
`tracker.statuses`), so it does not sign in on every call; a refusal drops it.

`tracker` params default to `"kitsu"`. Calls that reach the tracker can fail with
-32015, -32016 or -32017 (see Errors).

```ts
TrackerInfo = { name: string, label: string }         // {"name": "kitsu", "label": "Kitsu"}, ftrack/ftrack, flow/Flow
TrackerCredentials = {
  found: boolean, login: string,                       // "" for a Kitsu token; ftrack's API user, Flow's script name
  kind: "session" | "token" | "password" | "",        // "password": the environment's, or one left from before TM5-146
  source: string,                                      // "environment (TIK_KITSU_TOKEN)", "a session kept in the macOS Keychain (<path>)"...
  store?: "dpapi" | "keychain" | "secret-service" | "file",   // where a kept session or key is
  config_path: string,                                 // where tracker.login saves (tracker.credentials, tracker.login, tracker.logout)
  secret_store: string                                 // where a sign-in on this computer is kept, for people; says so when it is the file
}
TrackerUser = { id: string, name: string, login: string }
TrackerProject = { id: string, name: string, status: string }   // status: "Open", "Closed"...
ProjectLink = {
  tracker: string, url: string, project_id: string, project_name: string,
  push_on_publish: boolean,  // post each publish version to its category's tracker task
  publish_status: string     // status that post sets ("" leaves the task's status)
}
TrackerStatus = {
  trackers: TrackerInfo[],
  links: (ProjectLink & {
    label: string,
    credentials: TrackerCredentials,          // without config_path
    linked: { subproject: number, task: number, category: number },   // live, not counting Assets/Shots
    pending_pushes: number                    // publish versions whose post failed and waits
  })[]
}
SyncChange = {
  op: "create" | "link" | "update",   // create a record, link an existing one found by name, or
                                      // update a linked one (label or metadata changed on the tracker)
  kind: "subproject" | "task" | "category",
  entity: string, tracker_id: string, name: string,
  path: string,                       // "Assets/Character/Hero/Modeling", the record's place in the tree
  detail: string,                     // a sentence for people
  record_id: Id | null,               // null for a create
  metadata: object                    // metadata the change sets, e.g. {"start_frame": 1001}
}
SyncFinding = {
  code: "missing" | "canceled" | "deleted_here" | "moved" | "taken" | "linked_elsewhere"
      | "duplicate" | "failed",
  path: string, message: string, tracker_id: string, record_id: Id | null
}
SyncResult = {
  tracker: string, label: string, link: ProjectLink,
  changes: SyncChange[],              // in tree order, parents first
  findings: SyncFinding[],            // noticed and left alone; nothing is ever deleted
  counts: { create: number, link: number, update: number },
  pulled: { [entity: string]: number },   // how many of each the tracker sent
  dry_run: boolean,
  applied: number,                    // 0 on a dry run
  failed: SyncFinding[],              // changes that failed while applying (code "failed")
  people?: number                     // the project's people newly matched to a tracker
                                      // person by email (TM5-145), when applying
}
PushOutcome = {
  publish_version_id: Id, tracker: string,
  state: "posted" | "pending" | "would_post" | "skipped",
  message: string, task_id: string, comment_id: string
}
```

#### `tracker.status`
`{handle}` → `TrackerStatus`. Reads the project and this machine's login; does not
contact the tracker.

#### `tracker.credentials`
`{tracker?, url}` → `TrackerCredentials`: whether this machine has a login for that
server and where it comes from. Does not contact the tracker.

#### `tracker.login`
| param | type | |
|---|---|---|
| `tracker?` | string = `"kitsu"` | |
| `url` | string | the server, e.g. `https://kitsu.example.com` (a trailing `/api` is accepted), `https://studio.ftrackapp.com`, `https://studio.shotgrid.autodesk.com` |
| `login?` | string = `""` | email or login; ftrack: the API user; Flow: a login, or the script name with `token` |
| `password?` | string = `""` | Kitsu, or a Flow person's password |
| `token?` | string = `""` | an API token or key: a Kitsu bot's token (alone), ftrack's API key or a Flow script's key (with `login`) |
| `remember?` | boolean = true | keep the session it opens (or the key) in the OS secret store; never the password |
| `handle?` | string | an open project: remember the tracker person on the logged-in principal's record (`tracker.<name>` `{user_id, login, verified: true}`) |

→ `{user: TrackerUser, credentials: TrackerCredentials}`. Logs in first and saves only
when the tracker accepted it. -32602 when neither a login with a password nor a token is
given; -32016 when refused.

#### `tracker.logout`
`{tracker?, url}` → `{forgotten: boolean, credentials: TrackerCredentials}`: signs out on
this computer, forgetting the kept session or key (from the OS secret store too).
`forgotten` is false when there was none. An environment login is not touched (it still
shows in `credentials`).

#### `tracker.web_login`
`{tracker?, url}` → `{url, request_id, browser_url}`: starts a browser sign-in, for Flow
sites behind SSO or Autodesk Identity (the approval flow Flow's own desktop apps use; no
embedded browser). Open `browser_url` in the person's browser, where they approve "Tik
Manager", then poll `tracker.web_login_poll`. Only Flow has one (-32015 for others);
-32015 when the site does not offer it, -32017 when it cannot be reached.

#### `tracker.web_login_poll`
`{tracker?, url, request_id, remember? = true}` → `{state: "pending"}` until the person
answers; then `{state: "signed_in", user: TrackerUser, credentials: TrackerCredentials}`,
with the session kept as `tracker.login` keeps it. -32016 when it was refused or has
expired. Poll every two seconds or so.

#### `tracker.entity_url`
`{handle, record_id}` → `{urls: {tracker, label, url}[]}`: where the project, a
subproject, task or category, or a publish version lives on each linked tracker, for
"Open in Kitsu / Flow / ftrack". Built from the links alone: no sign-in, no call to the
tracker. A publish version opens the Flow Version or ftrack AssetVersion its publish
posted, else its category's task; a record with no link opens its nearest linked parent.
Empty when the project is not linked.

#### `tracker.projects`
`{tracker?, url}` → `{user: TrackerUser, projects: TrackerProject[]}`: the projects the
saved login sees, to pick one to link. A `TrackerProject` is `{id, name, status, start, end,
thumbnail, closed, metadata}`: ISO dates or empty, `thumbnail` whether it has a picture,
`closed` for statuses such as Closed, Archived or Hidden (the hub's browser hides those
first), and `metadata` the settings a project made from it starts with (Kitsu: `fps`,
`resolution`).

#### `tracker.thumbnail`
`{tracker?, url, project_id}` → `{data: string | null}`: the project's picture as base64,
fetched with the login from the projects `tracker.projects` listed last. Null when it has
none or it cannot be fetched; a missing picture is never an error.

#### `tracker.link`
| param | type | |
|---|---|---|
| `handle` | string | |
| `tracker?` | string = `"kitsu"` | |
| `url` | string | |
| `project_id` | string | the tracker project's id (from `tracker.projects`) |
| `push_on_publish?` | boolean = true | |
| `publish_status?` | string = `""` | a status name or short name an artist may set (`"wfa"` → `"Waiting For Approval"`); `""` leaves the status |
| `drives_structure?` | boolean = false | the tracker owns the structure: see "A tracker-driven structure" |

→ `{link: ProjectLink, record: Record}` (the annotation). Needs `configure`. The tracker
project and status are checked first, so a wrong id fails with -32015 and nothing is
written. Linking again replaces the settings.

#### `tracker.unlink`
`{handle, tracker?}` → the annotation `Record` (value null). Needs `configure`. Linked
subprojects, tasks and categories keep their own links, so linking the same tracker
project again finds them.

#### `tracker.statuses`
`{handle, tracker?}` → `{statuses: string[]}`: the task statuses an artist may set on
the linked tracker, for the publish status picker. When the tracker cannot be reached the
statuses the last automatic sync saw are returned with `offline: true` (an error only when
there were none).

#### `tracker.auto_sync`
`{handle, tracker?, force?: boolean = false}` → `AutoSyncStatus`
`{state, tracker, label, message, counts, findings: Finding[], failed: Finding[], statuses,
offline_since, last: {number, user, host, at, cursor} | null}`. The hub calls it on opening
a project and every few minutes. It asks the tracker for its change cursor (Kitsu: the
newest project event; Flow: the newest EventLogEntry id; ftrack: none, so it always pulls)
and pulls only when the cursor moved since the last sync, or with `force`. Each sync claims
the next number of the `tracker-sync.<tracker>` claim stream, so one machine syncs at a
time; the claim keeps the cursor and the statuses, and the highest recorded claim is the
last good sync. `state` is one of `not_linked`, `login`, `offline` (with `offline_since`,
when this sidecar first failed to reach it, and the last sync's statuses), `busy` (another
machine holds the claim; one older than 30 minutes is passed over), `up_to_date`, `synced`
(something was written) or `failed` (the claim is abandoned). Never fails for the
tracker's sake. Each finding carries an `action`: `hide`, `restore` or empty.

#### `tracker.resolve_finding`
`{handle, tracker?, record_id, action: "hide" | "restore", reason?: "canceled" | "missing"
= "missing"}` → `{done}`. `hide` deletes the record (reversibly) and stamps its tracker
link with `hidden: {by_sync: true, reason}`, so later syncs stay quiet about it until the
tracker brings it back (then a `back` finding offers `restore`). `restore` removes the
stamp and restores the record.

#### `tracker.sync`
`{handle, tracker?, dry_run?: boolean = true}` → `SyncResult`. Pulls the linked tracker
project and lays it out the way TM4's Kitsu sync does:

```
Assets (subproject, type asset)            Shots (subproject, type shot)
  <asset type> (subproject)                  <episode> (subproject, when there are episodes)
    <asset> (task)                             <sequence> (subproject)
      <task type> (category)                     <sequence> (task, for sequence-level tasks)
                                                 <shot> (task; start_frame, end_frame, fps metadata)
                                                   <task type> (category)
```

With `dry_run` (the default) nothing is written: show `changes` and `findings` and ask
before calling again with `dry_run: false`. A record is found by its link, then by an
unlinked live sibling with the same label (linked, not duplicated); only then is one
created through the normal create calls. Running it twice changes nothing the second
time. A rename on the tracker changes the label only (folders keep their names). A
label or metadata value changed in TM5 is kept unless the tracker's own value changed
since the last sync. Needs `configure` (the creates and annotations each check their
own capability).

#### `tracker.push`
`{handle, tracker?, publish_version_id?: Id | null = null, dry_run?: boolean = false}` →
`{outcomes: PushOutcome[]}`. Posts a comment (and the link's `publish_status`) on the
tracker task linked to the publish version's category. Null posts every pending one.
Already-posted publish versions are `skipped`; a tracker failure is a `pending` outcome,
not an error. Publishing already posts on its own when `push_on_publish` is set; this
is the retry.

### workflows (publish workflows)

Which validators and extractors a publish runs, in what order, is a publish workflow: one
JSON file per workflow in `<metadata root>/workflows/` (`docs/decisions/0006-publish-workflows.md`,
format in `docs/source/developers_guide/schema.md`, Publish workflows). These methods read, check, preview,
save, delete and select them for the hub; they never run a workflow (that needs the DCC's scene and happens in
the DCC). TDs write workflows with `tik workflow`, by hand or in an editor. `workflows.save` and
`workflows.delete` need `manage_settings` on the project (-32001 `PermissionDenied`), as a
project-scope `settings.set` does; it is checked before anything else. `workflows.select` needs
the right `metadata.set` needs.

```ts
WorkflowProblem = {
  code: string,        // "duplicate_step", "unknown_step", "cycle", "invalid_condition",
                       // "missing_input", "duplicate_role", "unknown_plugin",
                       // "ambiguous_plugin", "wrong_dcc", "no_extractor", "invalid_json",
                       // "name_mismatch", "not_canonical", "unknown_key", ...
  message: string,     // a sentence for a TD
  step: string,        // the step id, "" for the whole workflow
  severity: "error" | "warning"   // errors stop it from running
}
WorkflowSummary = {
  name: string, label: string, version: number | null, dcc: string,   // dcc "*": any
  steps: number, hash: string | null,   // "sha256:<hex>"; null when it has errors
  errors: number, warnings: number, path: string
}
WorkflowList = { directory: string, workflows: WorkflowSummary[], default_builtin: boolean }
WorkflowDocument = {
  name: string, builtin: boolean,        // builtin: the engine's default, made from plugins
  path: string | null,
  workflow: object | null,               // the file's JSON (defaults left out); null if unreadable
  hash: string | null, layout: object | null,   // <name>.layout.json, free-form
  problems: WorkflowProblem[]
}
WorkflowCheck = { ok: boolean, hash: string | null, problems: WorkflowProblem[] }
WorkflowSaved = WorkflowDocument & {     // the file as it is after the call
  saved: boolean,                        // false: the workflow was already so, not written
  version: number                        // the file's version
}
WorkflowDeleted = {
  deleted: true, moved_to: string,       // the workflow's path in _deleted
  users: (WorkflowUser | HiddenUser)[]   // the places that still select it
}
WorkflowUser = {                         // a place whose own publish_workflow names a workflow
  record_id: Id, kind: "project" | "subproject" | "task",
  label: string, path: string,           // path: "Assets/Hero", "" for the project
  category: string, name: string         // category "*": every (other) category
}
HiddenUser = {                           // one the caller may not read: not which place it is
  hidden: true, kind: "project" | "subproject" | "task", category: string, name: string
}
WorkflowPreview = {
  dcc: string,
  unavailable: string[],                 // ids of steps whose plugin this DCC does not have
  skipped: string[],                     // ids of steps skipped because of those
  fallback: string,                      // the scene extractor published instead, or ""
  added: {plugin, label, stage}[],       // the hooks a publish adds
  notes: string[]                        // what is said about the fallback
}
WorkflowPreviews = {
  dccs: string[],
  previews: {[dcc: string]: WorkflowPreview | {error: string}},
  problems: (WorkflowProblem & {dccs?: string[]})[],   // dccs: where a wiring problem is
  unknown: string[]                      // ids of steps no DCC has
}
WorkflowSelection = {
  name: string, reason: string,          // "publish_workflow names it for Model"
  builtin: boolean, category_id: Id, category: string
}
```

#### `workflows.list`
`{handle}` → `WorkflowList`. Sorted by name. `default_builtin` is true when the project has
no `default.json`, so unselected categories publish with the built-in default (every scene
validator, then every extractor, then every package validator).

#### `workflows.get`
`{handle, name: string}` → `WorkflowDocument`. `"default"` without a file returns
`builtin: true` and `workflow: null`: the built-in default is made from the DCC's installed
plugins, which the sidecar does not load. A name that is not a valid workflow name is
-32602.

#### `workflows.check`
`{handle, name?: string | null, workflow?: object | null, dcc?: string | null}` →
`WorkflowCheck`. Give exactly one of `name` (a saved workflow) or `workflow` (an unsaved
document from an editor). Without `dcc` only the file is checked: graph, conditions, and
roles required but produced by no earlier step. With `dcc` the steps' plugins are also
looked up among the plugins installed in the sidecar's Python for that DCC, which is usually
none: use it only where the DCC's plugins are installed as packages.

#### `workflows.preview`
`{handle, workflow?: object | null, name?: string | null, dccs?: string[] | null}` →
`WorkflowPreviews`: what the workflow would do in each DCC, without running it. Give exactly one
of `name` and `workflow`, as for `workflows.check`. The plugins are loaded per DCC as
`plugins.catalog` loads them, for `dccs` or, when null, for every DCC the catalog lists.
Conditions are not evaluated: a step with a `when` counts as running.

A DCC the workflow cannot run in has `{error}` in place of its preview, for example every other
DCC when the file's own `dcc` is `maya`; the call itself does not fail. A
workflow with errors in the file (a cycle, a missing file) has them in `problems` and an `error`
for every DCC; its plugins are not looked up then.

`problems` holds each problem once:

- The file's own problems, and those of finding its plugins, have no `dccs`. `unknown_plugin`
  (and `unknown`) names only the steps none of `dccs` has a plugin for; a step only some of them
  lack is in their `unavailable`. `ambiguous_plugin` means one DCC has the name as both a
  validator and an extractor.
- Everything else (`duplicate_role`, `missing_input`, `no_extractor`) is checked in each DCC with
  that DCC's own plugins, and `dccs` lists the DCCs it was found in. Two extractors of different
  DCCs may write the same role: they never run together. A DCC the file is not for, or
  where a plugin is ambiguous, is not checked. `no_extractor` is left out for a DCC
  that publishes the scene file instead (`fallback`).

#### `workflows.from_category`
`{handle, category: string, definition?: object | null}` →
`{name: string, workflow: object, existing: string | null}`. The workflow that publishes what the
category's lists publish now, for every DCC at once: where the graph editor starts. Nothing is
written and no right is needed. `definition` is the category's lists as an editor has them, in
the shape of the `categories` settings (-32007 when it is not); null reads the stored ones, from
the project, the studio or the defaults. A category nobody defined becomes every plugin on by
default, as it publishes.

`name` is made from the category's (`Look Dev` → `look_dev`), with `_2`, `_3` when that file
exists; it is never `default`. `existing` is the workflow file this project already uses for the
category, by the project's own metadata or its `default.json`, null when there is none.

#### `workflows.selected`
`{handle, record_id: Id}` → `WorkflowSelection` for a category, or a work, work version,
publish or publish version under one (-32007 `WrongKind` for anything else). Reads the
`publish_workflow` metadata key as the category's task sees it. A selected workflow whose
file is missing is -32018 `WorkflowError`, which is what a publish there would say.

#### `workflows.select`
`{handle, record_id: Id, name: string | null, categories?: string[] | null}` →
`{value: string | object | null, users: WorkflowUser[]}`. Writes the `publish_workflow` metadata
of a project, subproject or task (-32007 `WrongKind` for anything else), as `tik workflow select`
does. Without `categories` the workflow is for every category. With them the record's value, or
else the one it inherits, is kept for the other categories; an empty list is -32602.

`name: null` removes the record's own choice, for `categories` or altogether; a record without one
is left as it is. Once nothing is left the record inherits again; while it still names other
categories, its value hides the inherited one and the removed category publishes with the default.
A plain name (every category) has no entry for one
category to remove: select `default` for that category instead.

`value` is what the record itself holds afterwards, `users` what `workflows.users` answers. A
name that is not a valid workflow name is -32602; one with no file, other than `default`, is
-32018.

#### `workflows.users`
`{handle, name?: string | null}` → `{users: WorkflowUser[], hidden: number}`. Every project,
subproject and task that sets `publish_workflow` itself, one entry for each category it names,
sorted by path then category; with `name`, only those naming that workflow. Deleted places are
left out. So are places the caller may not read; `hidden` counts their entries, which stop
`workflows.delete` too.

#### `workflows.save`
`{handle, workflow: object, layout?: object | null, expected_hash?: string | null,
overwrite?: boolean}` → `WorkflowSaved`. Writes `<name>.json`, where the name is the one in
`workflow`. A name that is not a valid workflow name is -32602; a document with errors is
-32018 with `data.problems`, and nothing is written.

`expected_hash` is the `hash` `workflows.get` gave when the workflow was opened, null for a new
one. When the file is not the one the caller opened, nothing is written and `data.reason` says
which case it is:

| file on disk | `expected_hash` | answer |
|---|---|---|
| none | null | written with the document's `version` (1 when missing) |
| none | a hash | -32018 `WorkflowError`, `reason: "deleted"`: it was deleted, also with `overwrite` |
| exists | null | -32018 `WorkflowError`, `reason: "exists"`: it already exists |
| exists | its hash | saved |
| exists | another hash | -32018 `WorkflowConflict`, `reason: "conflict"`: `data.conflict` is true and `data.hash` is the file's hash now, null when the file has errors |

`overwrite: true` saves over an existing file whatever `expected_hash` says. It is the only way
to replace a file with errors, which has no hash. When the file replaced is not the one
`expected_hash` is of, a copy of it and its layout goes to `_deleted/` first, named as
`workflows.delete` names them.

A workflow that differs from the file in anything but `version` is written with the file's
`version` plus one; the version in the document is not used. One that does not differ is not
written (`saved: false`), so a hand-formatted file stays as it is. `layout` is written when it
is given and differs from the stored one, and never changes `version`.

#### `workflows.delete`
`{handle, name: string, force?: boolean}` → `WorkflowDeleted`. Moves the workflow and its layout
to `<metadata root>/workflows/_deleted/` as `<name>-<first 8 of its hash>.json`
(`<name>-broken.json` when the file has errors) and `.layout.json`. To bring one back, move it to
`workflows/` under its old name. An older copy there under the same name makes room as `-2`,
`-3`, and so on, unless it is the same. Refused with -32018 `WorkflowError` naming the places
while publishes still select the workflow, unless `force` is true: `data.reason` is `"in_use"`
and `data.users` lists them, as `users` in the result does. Places the caller may not read count
too, as `HiddenUser`s at the end. Deleting `default` brings the built-in default back, so it is
not refused for places that select `default`. A missing file is -32018, a name that is not a
valid workflow name is -32602.

### inbox (external seats' submissions)

External seats (freelancers working through the studio's gateway, `docs/decisions/0007-gateway-and-external-seats.md`)
never publish: their publish arrives as a **submission**, held quarantined in the project's
inbox (`<metadata root>/inbox/`) until a studio machine validates and accepts it. These
methods are the hub's inbox view. Validating, accepting and rejecting need `publish` on the
submission; they act as the sidecar's principal, and accepting goes through the normal publish
path (publish hooks and production trackers included).

```ts
IngestState = "submitted" | "quarantined" | "validated" | "live" | "rejected"
InboxItem = {
  id: Id, state: IngestState, reason: string,      // reason: why rejected, or the first
                                                   // validation problem while quarantined
  submitted_by: Id, submitted_by_name: string,     // the external principal
  work_id: Id | null, work_name: string,
  work_version_id: Id, work_version_number: number | null,
  entry: string, roles: string[], notes: string,
  created_at: string,                              // the gateway's clock, display only
  validated: boolean,                              // the last validation passed
  publish_version_id: Id | null                    // once live
}
InboxSubmission = InboxItem & {
  record: Record,                                  // the submission record
  by: string,                                      // who wrote the current state
  validation: ValidationReport | null,
  annotation_id: Id | null
}
ValidationReport = {
  ok: boolean, problems: string[], warnings: string[],
  steps: {step, plugin, kind, target, state, message, cached, ignored, elements, items?}[],
  workflow: object | null,                         // the provenance a publish version records
  selection: {name, reason, builtin} | null,       // which workflow, and why
  files: {<role>: sha256}                          // what was checked; accept refuses others
}
```

#### `inbox.list`
`{handle, states?: IngestState[] | null}` → `{submissions: InboxItem[]}`, oldest first.

#### `inbox.get`
`{handle, submission_id: Id}` → `InboxSubmission`.

#### `inbox.validate`
`{handle, submission_id: Id, plugin_dirs?: string[] | null}` → `{submission: InboxSubmission,
report: ValidationReport}`. Checks the held files against their hashes, the entry role, the
work version (still the submitter's, not deleted) and the inputs (publish versions the
submitter could see), then runs the category's publish workflow (decision 0006) with the
plugins installed in the sidecar's Python and those in `plugin_dirs`. Validators run;
extractor steps are answered by the submitted element of each role they produce. The
submission becomes `validated`, or stays `quarantined` with the report. A `live` or
`rejected` submission is -32019 `SubmissionError`.

#### `inbox.accept`
`{handle, submission_id: Id, notes?: string | null}` → `{submission: InboxSubmission,
publish_version: Record, messages: string[]}`. Only a `validated` submission whose files still
match the report; anything else is -32019. The publish version records
`body.submission = {id, submitted_by, submitted_by_name, accepted_by, validated_by}`, its
`author` is the seat and it becomes live. `messages` are the publish hooks' lines.

#### `inbox.reject`
`{handle, submission_id: Id, reason: string}` → `InboxSubmission`. The reason (required) is
what the seat sees. Final.

### assignments (who works on a task)

An **assignment** (docs/source/developers_guide/schema.md) puts a principal, usually an external seat, on a task and
derives its grant there. The hub shows them on a task; inviting and revoking seats is the
gateway's (`run_gateway.py invite` / `revoke`).

#### `assignments.list`
`{handle, task_id?: Id | null, include_ended?: boolean = false}` → `{assignments: Assignment[]}`,
oldest first (by id). `task_id` that is not a task is -32602. Ended assignments (a `deleted`
annotation, which revoking a seat writes) only with `include_ended`.

```ts
Assignment = {
  id: Id, task_id: Id, task_path: string,        // "Shots/SH010/anim"
  principal_id: Id, principal_name: string,
  principal_type: string,                        // "external", "user", "service"
  email: string,
  capabilities: string[], inputs: Id[],          // what the assignment grants; extra inputs
  created_by: string, created_at: string,        // who assigned; the writer's clock, display only
  ended: boolean
}
```

### tasks (assigning people, a task's status, TM5-176)

A lead puts people on tasks and sets how far along each is; the people assigned move it
along short of done. Both show on `project.tree` (`assignees`, `task_status`). On a task a
production tracker owns, assigning and setting status are refused (-32001, `data.type`
`StructureLocked`): the sync writes them there.

#### `tasks.people`
`{handle}` → `{people: {id, name, initials, type, active, me}[]}`: who can be assigned. The
studio's people (inactive last), the project's own principals and, in a project with no
studio, the logins its records were written by plus the person acting. `me` marks the
person acting; they come first.

#### `tasks.assign`
`{handle, task_ids: Id[], principal_ids: string[]}` → `{written: number}`. One assignment
per person and task; someone already on a task is left alone. Needs `assign`.

#### `tasks.unassign`
`{handle, task_ids: Id[], principal_ids: string[]}` → `{written: number}`. Ends those
people's assignments (a `deleted` annotation each). Needs `assign`.

#### `tasks.set_status`
`{handle, task_ids: Id[], status: "not_started" | "in_progress" | "review" | "retake" | "done" | null}`
→ `{written: number}`. A `task_status` annotation per task not already there. Needs
`assign`, except that a person assigned to the task may move it between not started, in
progress, review and retake (`task_status_own`); marking it done or reopening a done task is the
lead's.

### reviews (artist review, TM5-200)

An artist sends a work version or publish version for review; a reviewer finds it in the
queue, writes notes on its frames and approves it or asks for a retake. What is recorded and
who may do what: Reviews in [the schema](schema.md). A refusal is `PermissionDenied`
(-32001), a wrong record `WrongKind` (-32007), a wrong value -32602; `message` is a sentence
to show, such as "Say what to change.".

```ts
ReviewSummary = {state: ReviewState, review_id: Id, open_notes: number, notes: number}
                                          // notes of all its reviews, without the replies
ReviewState = "in_review" | "approved" | "retake" | "withdrawn"

Review = {
  id: Id, version_id: Id, by: string, by_name: string, at: string, note: string,
  media_from: "preview" | "publish" | "work_version" | "thumbnail",
  media: {path, role, sha256, size, first_frame, last_frame,
          frames: number | null, fps: number | null,   // null: a still (or not known)
          abs_path: string, exists: boolean}[],
  reviewers: string[],                    // principal ids; none: everyone who may review
  state: ReviewState | null,              // this review's own
  decision: {state, by, by_name, at, note} | null,
  notes: ReviewNote[]                     // by media entry and frame, then by author
}

ReviewNote = {
  id: Id, review_id: Id, version_id: Id, by: string, by_name: string, at: string,
  text: string, media: number | null,     // the entry of the review's media, from 0
  media_frame: number | null, media_frame_to: number | null,  // inside that entry, from 0
  frame: number | null,                   // the scene frame of media_frame
  strokes: object[] | null, image: string | null,  // absolute path of its picture
  reply_to: Id | null, resolved: boolean, resolved_by: Id | null,
  replies: ReviewNote[],
  version_number?: number, version_kind?: string   // in lists of open notes
}

ReviewQueueRow = {
  version_id: Id, review_id: Id, kind: "work_version" | "publish_version",
  at: string,                             // when it was sent, in UTC
  path: string, work: string, number: number,  // path: down to the category
  sender: string, sender_id: string, note: string, thumbnail: string | null,
  for_me: boolean, mine: boolean          // it names this person; it is their own
}
```

#### `reviews.send`
`{handle, version_id: Id, note?: string, preview?: Id | null, reviewers?: string[],
answered?: Id[]}` → `{review: Review}`. `preview` is one of `reviews.send_options`
(default: the newest), `answered` the open notes this version answers, which are ticked. The
task moves to `review` where the sender may move it. A version already in review is not sent
twice: its open review comes back.

#### `reviews.withdraw`
`{handle, version_id: Id}` → `{state: "withdrawn"}`.

#### `reviews.queue`
`{handle}` → `{rows: ReviewQueueRow[], count: number, may_review: boolean}`: what waits for this person, the
newest day first, inside it the ones that name them and then by the tree. The days it is
ordered by are UTC's. `at` is the time itself: a client shows the day it was on its own
machine. `thumbnail` may name a file that is not on this machine yet. `may_review` is true
where this person may review something in the project, even when nothing waits.

#### `reviews.get`
`{handle, version_id: Id}` → `{reviews: Review[], open_notes: ReviewNote[], may_review:
boolean, may_decide: boolean, may_mark_done: boolean, author_is_me: boolean}`: its reviews,
newest first, and the open notes of its work. `may_decide` is false on one's own version
unless the setting `review.self_approve` is on. `may_mark_done` says whether this person may
mark the version's task done: false on a task a production tracker owns.

#### `reviews.open_notes`
`{handle, work_id: Id}` → `{notes: ReviewNote[]}`: the notes nobody answered yet on the
work's versions and the publish versions made from it, by version number.

#### `reviews.note`
`{handle, review_id: Id, text?: string, media?: number | null, media_frame?: number | null,
media_frame_to?: number | null, strokes?: object[] | null, image_path?: string | null,
reply_to?: Id | null}` → `{note: ReviewNote}`. It needs text or strokes. `image_path` is a
PNG on this machine of the frame with the drawing on it; it is copied. A reply to a deleted
note is refused.

#### `reviews.resolve`
`{handle, note_ids: Id[], by?: Id | null, reopen?: boolean = false}` → `{written: number}`.
Ticks notes as answered by the version `by` (null: by hand) or reopens them: all of them or,
when one is refused, none. A deleted note is skipped.

#### `reviews.delete_note`
`{handle, note_id: Id}` → `{}`. Your own, or anyone's with `create_structure`.

#### `reviews.decide`
`{handle, version_id: Id, state: "approved" | "retake", note?: string, task_done?: boolean =
false}` → `{state, promoted: boolean, promotion: "promoted" | "already" | "not_promoted" |
null}`. A retake says what to change, in `note` or in a note
on the review. Deciding again changes the decision. `promotion` says what an approval of a
publish version did with the setting `review.approve_promotes` on: `promoted`, `already` (it
was the promoted one before) or `not_promoted` (this person may not promote it, or it is not
at the studio yet; say so). It is null for a retake, a work version, or with the setting off.
`promoted` is true only for `promoted`.

#### `reviews.send_options`
`{handle, version_id: Id}` → `{previews: {id, label, movies: number}[], people: {id, name,
initials, type, active, me}[], open_notes: ReviewNote[], unsaved: null, state: ReviewState |
null}`: what the Send to Review dialog offers. `previews` are the version's own, newest
first; a publish version without one sends what it was published with. `people` is
`tasks.people`'s list. `unsaved` is null outside a DCC.

### seat (this machine as an external seat)

For a freelancer's hub: the seats this user joined with `tik seat join`, kept in the user's
`seats.json` (`tik_manager5.seats.local`; never the refresh token in an answer).

#### `seat.status`
`{seat?: string | null, check?: boolean}` → `{seats: SeatStatus[]}`. Needs no open project.
With `check` (the default) each gateway is asked (5 s timeout).

```ts
SeatStatus = {
  alias: string, url: string, project_id: Id, project_name: string,
  seat_id: Id, seat_name: string, sandbox: string, cafile: string,
  default: boolean,                      // the seat commands use without --seat
  state: "connected" | "unreachable" | "revoked" | "unauthorized" | "forbidden"
       | "error" | "unchecked",
  message: string,
  assignments?: {id, task_id, path, capabilities, inputs}[],   // when connected
  submissions?: {id, work_version_id, entry, roles, notes, created_at, state, reason,
                 publish_version_id}[]
}
```

### dcc (a sidecar running inside a DCC)

The DCC's Tik Manager button starts the sidecar inside the DCC
(`tik_bridge.dcc_host.DccHost`) and opens the hub with `--runtime-dir` pointing at
its discovery folder, so the hub attaches to it. `engine.hello` then carries `dcc`
and these methods are served. Scene actions run on the DCC's main thread, under the
project lock.

**A DCC the hub launched** (TM5-174) attaches the other way round: the hub makes a new
folder, `<runtime dir>/launch/<dcc>-<id>`, and starts the DCC with it in
`TIK_HUB_RUNTIME_DIR` (with `TIK_PROJECT_ROOT`, `TIK_TASK_ID` and `TIK_LAUNCH_PROFILE`).
The bridge's start-up script serves the sidecar from that folder at once
(`HubAttach.attach_on_start`, and takes the variable out of its environment so nothing the
DCC starts answers too); the hub, watching the folder, reads the discovery file when it
appears and works through that sidecar from then on. When the DCC exits the hub goes back
to its own engine. A hub already attached to a DCC launches others without the variable.

Each action returns
`DccResult = {action, ok, message, details: string[], work_version_id?, work_id?,
publish_version_id?, checks: Check[]}`; a refused action is `ok: false`, not an RPC error.

```ts
Check = {                               // one validator's result (dcc.validate, fix, select)
  step: string,                         // its step in the selected workflow file, else the plugin
  plugin: string, label: string, version: string,
  state: "ok" | "warning" | "failed" | "unavailable"
         | "skipped",                   // the step's condition does not hold: it did not run
  message: string, items: string[],     // what it found (node names, say)
  ignorable: boolean, fixable: boolean, selectable: boolean
}
```

#### `dcc.state`
`{handle?: string | null}` → `{dcc, scene: string | null, modified: boolean, context, seq,
updates: integer, read_only}`. `read_only` is `{publish_version_id, number, role,
work_id, label, path}` while a publish element opened with `dcc.open_read_only` is the
open scene (`label` reads "read-only <work> publish v003"), else null. `context` is null when the open scene is not a work version; otherwise
`{work_version_id, work_id, category_id, task_id, number, author, mine, frozen, path,
category, work_name, scene_path, file_format, label, latest_number, latest_id,
latest_author, is_latest, latest_text}`: the last five say whether someone saved a newer
version of the open work (`latest_text` reads "latest is v005 by adam", "" when the open
version is the newest; TM5-155). `updates` counts the scene's inputs
that are not their publish's live publish version (the DCC bar's "2 updates"), leaving
out tracked inputs whose stamp is gone (`in_scene: false`), as `dcc.inventory` does.

#### `dcc.wait`
`{since?: integer = 0, timeout_ms?: integer = 25000}` (at most 60000) → `{seq, raise}`.
Returns when the scene changes (`seq` > `since`), when the DCC asks the hub to come
to the front (`raise: true`), or on timeout.

#### `dcc.raise_hub`
`{}` → `{ok: true}`. Asks the hub already following this DCC (`hub_attached`) to come to
the front, as the Tik Manager button does. A second hub started for the same DCC calls
this and closes, so each DCC has one hub (TM5-155).

#### `dcc.save_new_work`
`{handle, category_id, name, notes?, file_format?}` → `DccResult`. TM4's Save New
Work: the open scene becomes v001 of a new work.

#### `dcc.capture_thumbnail`
`{handle, record_id}` → `DccResult`. TM4's Replace Thumbnail from the viewport (TM5-151):
the DCC's current view, at the project's thumbnail resolution, becomes the thumbnail of
the work or publish version `record_id`, as `records.replace_thumbnail` with
`source: "viewport"`.

#### `dcc.preview_options`, `dcc.create_preview`
`dcc.preview_options` `{handle}` → `{ok, message, work_version_id, label, cameras,
selected, start_frame, end_frame, resolution, modified}`: what Create Preview offers for
the open scene (TM5-152). `cameras` are every camera the DCC's `preview` extractor sees,
`selected` the ones it would use; the frame range and resolution come from the task's
metadata, then the category's extractor settings, then the timeline and the project's
preview size. `ok` is false, with a message, outside a work version or when no `preview`
extractor runs in this DCC. `dcc.create_preview` `{handle, cameras?, start_frame?,
end_frame?, resolution?, label?}` → `DccResult & {version_id?, preview_id?}`: runs that extractor, the one a publish
runs, on the open scene into a new folder of its work version and records it (see
`records.previews`); the values given win over the category's, the studio's and the
extractor's own. `version_id` is the work version the preview was recorded on and
`preview_id` the preview's annotation, what `reviews.send` takes as `version_id` and
`preview`. A failed run records nothing and returns neither.

#### `dcc.check`, `dcc.apply_project_settings`
`dcc.check` `{handle, action?, record_id?}` → `{findings: [{key, message, scene, expected,
fixable, blocking}]}`: the pre-flight before `action` (`save`, the default, `increment`,
`ingest`, `new_work`, `open`, `publish`; TM5-153). `record_id` is the record whose
metadata applies: the open work by default, the category for `new_work`, the target work
for `ingest`. `key` is `fps`, `frame_range` (`scene` and `expected` are the four values:
animation start, playback start, playback end, animation end), `dcc_version` (the
project's pin) or `work_dcc_version` (the work was last saved in a newer major version).
`blocking` is true when the project's `checks` setting for it is `block`; the DCC then
refuses the action itself (`ok: false`, each finding in `details`) before any version
number is claimed. A check that cannot run finds nothing. `dcc.apply_project_settings`
`{handle, record_id?, keys?}` → `DccResult`: sets the open scene's fps, frame range and
resolution, or only `keys` (`fps`, `frame_range`, `resolution`), from that metadata: a
finding's Fix.

#### `dcc.save_selection_as_work`
`{handle, category_id, name, notes?, file_format?}` → `DccResult`. TM4's Export Selection
as Work (TM5-150): what is selected in the open scene is saved as the next version (v001
for a new one) of work `name` in the category. The open scene keeps its own name and its
unsaved changes. The work version says `scope: "selection"` and derives from the open
work version. Offered only where `dcc.can_save_selection` is true; refused when nothing is
selected.

#### `dcc.increment_version`
`{handle, notes?, file_format?}` → `DccResult`. Needs the open scene to be a work
version.

#### `dcc.publish`
`{handle, notes?, ignore?: {[step_or_validator: string]: string} | null, skip?: string[] |
null, settings?: {[step_or_plugin: string]: object} | null, tracker?: {[tracker: string]: string} |
null}` → `DccResult`. `tracker` is the status each linked production tracker's task moves
to with this publish (`""` leaves it; left out, the link's `publish_status`); a status the
studio keeps for supervisors (`publish.tracker_statuses`) is dropped and `details` says so.
The post carries the publish version's thumbnail and its preview movie. `skip` names optional
extracts the artist switched off (a required one runs anyway, and says so); `settings` are
the artist's values per extract for this publish, on top of the category's. `ignore`, `skip`
and `settings` name a step by its id (`step` in the plan), or every step of a plugin by the
plugin's name; a name that is a step's id means that step only. Validates,
extracts and publishes the open work version. The publish comes only from a sealed work
version (TM5-106): unsaved changes, a scene file saved over outside Tik Manager, or a
scene check's fix are first saved over the open work version, which the engine re-records
(decision 0017), and `details` says so. Only when that work version may not change
(its publish holds no copy of it, someone else's, on another machine; decision 0018) are they saved as a new work version with
the publish's notes; the publish version then points at that one. `ignore` names the failed checks the
artist chose to ignore, each with the reason; an ignore without a reason refuses the
publish. Every check's result, ignored ones with their reason, is recorded on the
publish version (`validations`, decision 0012); the engine refuses the commit when a
check failed and was not ignored, or a required validator did not run: one the category
lists, or one the selected publish workflow file lists as a validator step (decision 0019).

#### `dcc.publish_plan`
`{handle}` → `PublishPlan`. What the publish window shows before anything runs:

```ts
PublishPlan = {
  ok: boolean, message: string,          // ok false: the scene is not a work version
  work_name, category, label, work_version: integer,
  expected_number: integer,              // about which publish version (never reserved)
  modified: boolean, scene_hash: string | null,
  validations: Check[],                  // state "idle" (or "unavailable", or "skipped" when
                                         // the step's condition does not hold)
  extracts: {step, plugin, label, state: "idle" | "skipped", message: string,
             optional, description, outputs: string[],
             settings: CatalogPlugin["settings"], values: object,
             sources: {[dotted_key: string]: {source: "studio" | "project" | "workflow"
                       | "category" | "metadata" | "artist", key?: string, from?: string}}}[],
                                         // skipped: the step's condition does not hold, with
                                         // the reason in message; sources: where each value
                                         // came from (TM5-169)
  trackers: {tracker, label, task_id, task, status, statuses: string[], default}[],
                                         // the tracker task the publish posts to, its
                                         // status at the last sync, what the artist may
                                         // pick (from the last sync) and the default
  details: string[]                      // plugins that did not load, extracts not here
}
```

#### `dcc.publish_start`
`{handle, notes?, ignore?, skip?, settings?, tracker?}` → `{started: boolean, job: integer}`. The
same publish as `dcc.publish`, started on its own thread so the request answers at once (a
publish can run for minutes); `started` is false when one is already running. Read its
steps and its `DccResult` with `dcc.publish_progress`.

#### `dcc.publish_progress`
`{handle, since?: integer = 0}` → `{events, count, running, job, result: DccResult |
null}`. The running (or last) publish's
step events after the first `since`: `{step, plugin, kind, state: "running"}` before a
step and its result (`state`, `message`, `detail`, `items`, `elements`) after it. It is
answered while the publish holds the DCC's main thread, so a window can poll it.

#### `dcc.validate`
`{handle, plugin?: string | null}` → `DccResult` with `checks` and `scene_hash` (results
are stale once the saved scene's hash changes). Runs the scene
validators a publish would (the category's `validations` when it lists them, else
every validator enabled by default here), or just `plugin`, without publishing. When a
workflow file is selected these are its steps, each with its own settings, and `plugin` may
be a step's id. A step whose condition does not hold is not run: its check is `skipped`, with
the reason as its message, and does not make `ok` false.
`ok` is false when a check failed. A validator the category lists that is not
loaded in this DCC is `unavailable`.

#### `dcc.fix`, `dcc.select`
`{handle, plugin}` → `DccResult`, `plugin` as in `dcc.validate`. Runs the validator's Fix on what it last found
(`checks` holds the new result) or selects those items in the scene. A validator
without a Fix or Select says so with `ok: false`.

#### `dcc.ingest_version`
`{handle, work_id, notes?, file_format?}` → `DccResult`. The open scene becomes the
next version of `work_id`.

#### `dcc.load`
`{handle, work_version_id, force?: boolean = false}` → `DccResult`. Opens the work
version in the DCC. Without `force`, unsaved changes refuse it.

#### `dcc.work_from_publish`
`{handle, publish_version_id, work_id?, category_id?, name?, notes?: string = "",
force?: boolean = false}` → `DccResult`. TM4's Load on a publish (TM5-115): opens the
publish version's source scene (its `source` element, else the entry or any element in
one of the DCC's scene formats) and saves it at once as the next work version of
`work_id`, else of work `name` in `category_id` (made when missing), else of the
publishing work. The work version records `from_publish_version`, lists the publish
version first among its `inputs` (source `ingest`), then the publish version's own inputs
(`carried`), and derives from the work version it was published from.
Opening and saving are one call on the DCC's main thread; when the save fails the scene
that was open before is opened again. Without `force`, unsaved changes refuse it.

#### `dcc.import`, `dcc.reference`
`{handle, path?, publish_version_id?, element?, ingestor?, namespace?: string = "",
piece?: string | null, follow?: "live" | "promoted" | null}` →
`DccResult`. With `publish_version_id`, one of its elements comes in through an
ingestor plugin: `element` is the element's role or project-relative path (default:
the entry element) and `ingestor` the plugin's name (default: the best match, by role,
then extension, then one that takes anything). The ingestor gets the publishing work's
category as `category`, the receiving task's metadata as `metadata` and the publishing
work's as `source_metadata`, and must stamp what it brought in. The engine records the
ingest on the open work version (`work_versions.record_ingest`; held for the work version
an unsaved scene becomes), so the next work version lists the publish version among its
inputs even where the stamp is later lost (TM5-175). `ingested` says
`{ingestor, role, path, piece}`. `piece` names one piece of a bundle element (its
`pieces`): only that piece comes in, its ingestor matched by the piece's extension and
the request's `sequential` set from it; without it a bundle comes in as its folder. `follow` brings the element in from the
publish's LIVE or PROMOTED folder (`publish.stable_paths`), so the scene's path stays
the same while the branch moves; it fails when that folder does not exist. With
no ingestor plugins loaded, the DCC handler brings the
element in. Without `publish_version_id`, `path` is imported or referenced as a plain
file; when that file is a publish version's element the ingest is recorded too.

#### `dcc.inventory`
`{handle}` → `{inputs: Input[], updates: integer}`: what the open scene uses, read from
its input stamps, one `Input` per publish version: `{publish_version_id, number, nodes,
mode, role, ingestor, follows, known, out_of_date, live_id, live_number, latest_number,
versions: [{id, number}], work_name, category, label}`. `mode`, `role` and `ingestor`
say how it came in (empty for stamps written before TM5 noted them); `follows` is
`"live"` or `"promoted"` for an input brought in with `follow`, else `"pinned"`; `known` is false for a publish version
this project does not have. `kind` is `"work_version"` with `unsafe: true` for a work
version brought in with `dcc.ingest_work_version` (its `live_*`, `latest_number` and
`versions` are its work's work versions), else `"publish_version"`. Inputs Tik Manager
tracks for the scene but finds no stamp of are listed too, with no `nodes` and
`in_scene: false` (null when the DCC cannot stamp); `in_scene` is true for stamped ones and
`tracked` says the engine records it (TM5-175). `updates` counts only inputs in the scene.

#### `dcc.open_read_only`
`{handle, publish_version_id, element?: string | null, force?: boolean = false}` →
`DccResult`. TM4's Load on a non-source element (TM5-166): opens a copy of the element
(default: the one the DCC opens as a scene) from a temporary folder, read-only on disk,
without making a work version. While it is open `dcc.state.read_only` names it, Save and
New Version are refused, and Save New Work or Ingest Version from it record the
publish version as `from_publish_version`. A bundle folder cannot be opened.

#### `dcc.ingest_work_version`
`{handle, work_version_id, mode?: "import" | "reference" = "reference", namespace?:
string = "", ingestor?: string | null, accept_unsafe?: boolean = false}` → `DccResult`.
TM4's Import and Reference of a work version. A work version is not protected (it can be
saved over or deleted), so it is refused unless `accept_unsafe` says the artist was
warned, and always when the project's `publish.work_version_ingest` is `forbid`. It goes
through an ingestor that takes `source` for its file, else the DCC handler, and is
stamped with the work version id: the next work version lists it among its `inputs`,
`publish_versions.out_of_date` and the dependency tree show it (`unsafe`), behind when its
work has a newer work version, and `dcc.update_input` moves it to the newest.

#### `dcc.update_input`
`{handle, publish_version_id, to?: Id | null}` → `DccResult`. Moves what
`publish_version_id` brought in to `to` (default: its publish's live publish version). A
reference or a cache that reads a file is repathed in place, so edits on it stay, and
restamped (an input that follows LIVE or PROMOTED keeps its branch path when `to` is
what the branch folder holds); anything else is removed and brought in again with the same element role,
mode and ingestor.

#### `dcc.select_input`, `dcc.remove_input`
`{handle, publish_version_id}` → `DccResult`. Select, or take out of the scene, what
`publish_version_id` brought in. Remove records the removal (`work_versions.record_removal`),
so the next work version no longer carries it; on an input that is tracked but not found
in the scene it only drops it from the record. `dcc.update_input` records the old version
removed and the new one ingested.

#### `dcc.reload_input`
`{handle, publish_version_id}` → `DccResult`. Reads what `publish_version_id` brought in
again from disk (a reference reloads, a cache refreshes), where the DCC declares the
`reload` capability (`engine.hello`'s `dcc.capabilities`): the inventory's Reload (TM5-154).

#### `dcc.extensions`
`{handle, refresh?: bool}` → `{extensions: Extension[], skipped: [{source, message}],
errors: [{source, message}]}`. The hub's Tools menu for this DCC (TM5-154): Tik Manager's
own tools for every DCC (Apply Project Settings, Set FPS, Set Frame Range, Update All
Inputs to Live, Reload All Inputs), its per-DCC ones (`tik_bridge/plugins/<dcc>/extension`:
Maya's Reload All References), then `extension` plugins from the studio's, the project's and
the person's plugin folders (`<folder>/<dcc>/extension` or any plugin file). A tool needing
a capability the DCC lacks is not listed. `Extension` is `{name, label, menu, order,
description, scope, enabled, reason, confirm, previews}`: `menu` is a `/` path of submenus,
`reason` says why a disabled one is off, `previews` that `dcc.run_extension` with `dry_run`
says what it would change. The list is loaded once per project; `refresh` loads it again.
`skipped` lists TM4 extensions (Qt inside the DCC) left out, to be ported.

#### `dcc.run_extension`
`{handle, name, dry_run?: bool}` → `DccResult`. Runs one tool in the DCC; `message` is
its sentence for the artist, a failure is `ok: false` (a crash's traceback in `details`).
With `dry_run` nothing changes: `details` lists what it would change (empty: nothing to
do), and the hub asks before running it.

#### `dcc.ingestors`
`{handle}` → `{ingestors: [{name, label, roles, extensions, modes, description}]}`: the
ingestors loaded for this DCC in the project, in load order. The hub ranks them per
element with `tik_manager5.plugins.rank_ingestors` for "Ingest with".

### local (local work, decision 0014)

Artists may work in a Local Cache Folder on their own machine and send only what is
needed to the studio. Every version stays a central record; only its file may live on one
machine. A `Location` is `{record_id, role, where, path, rel_path, origin_path,
local_path, host, owner, at_origin, local_copy, dirty, storage, state, reachable, reason,
badge}`: `where` is `origin`, `local`, `elsewhere`, `not_here_yet`, `lost` or `missing`;
`path` is what this machine reads (its local copy when it holds one), null when it cannot
reach the file, and `reason` says so in a sentence. A `StorageState` is `{storage, state,
where, host, owner, unsent, requests, badge, tooltip, hub_open}`, from records alone
(`hub_open`: the owner's hub has the project open on that machine now, from presence).
`work_versions.details` and `publish_versions.details` carry one as `storage`.

#### `local.status`
`{handle?: string | null}` → `{effective, policy_cache_publishes, default_folder, folder,
problems, free_bytes, area: {root, exists} | null, unsent_here}`. `effective` is the
localization in effect (`{policy, enabled, locked, cache_works, cache_publishes,
publish_staging, send_source_on_publish, auto_send_latest, max_unsent_days,
pull_on_open, cache_limit_gb, cache_folder, source, reason}`): the
artist's `local_cache` choice clamped by the project's or studio's `localization` policy.
`source` says where the choice comes from (`policy`, `project`, `switch`, `default`).

#### `local.check_folder`
`{handle?, folder: string}` → `{folder, problems: string[], free_bytes}`. Checks a folder as
the Local Cache Folder (created when missing): writable, free space, not inside an open
project, the studio folder or a sync tool's folder. `settings.set`/`settings.apply` run the
same check when `local_cache.cache_folder` is set and refuse it with the sentences.

#### `local.locate`
`{handle, record_id: Id, role?: string | null}` → `Location`. A publish version's element by
`role`, else its entry.

#### `local.storage_state`
`{handle, record_ids: Id[]}` → `{states: {[id]: StorageState}}`. No file system calls.

#### `local.request_send`
`{handle, record_id: Id, note?: string}` → `{annotation: Record}`. Ask to Send: a
`sync_request` annotation on a version saved on another machine and not sent. Refused
(`InvalidParams`) when the version needs no send.

#### `local.requests`
`{handle, mine?: boolean = true}` → `{requests: SyncRequest[]}`: pending Ask to Send
requests on unsent versions (`{record_id, kind, number, work_id, host, owner, by, at, note,
request_id}`), this person's own or everyone's.

#### `local.mark_lost`
`{handle, record_id: Id, reason?: string}` → `{annotation: Record}`. Its owner, or
`configure`. Refused while the file is at the studio or on this machine.

#### `local.mark_host_lost`
`{handle, host: string, reason?: string}` → `{annotations: Record[]}`: every unsent version
saved on `host`.

#### `local.send`
`{handle, record_ids?: Id[], all?: boolean = false}` → `{results: SendResult[]}`. Send to
Studio. A cached publish version sends its whole package and then moves `live` forward and
runs the publish hooks that waited. Each work version's file is copied from this machine to a hidden temp beside its place
at the studio (`.<name>.<token>.tiksend`), fsynced, checked by size and sha256, and put in
place without ever overwriting (a hard link, else a lock and a rename); only then is a
`storage` annotation `{state: origin, sha256, size, machine}` written. Safe to repeat: when
the studio already has the same sha256 only the annotation is written. A version saved again
after its send replaces the studio's copy only while that copy is still exactly what this
machine sent and the version is not published. `all`: every version this person saved on
this machine and never sent (Send All). A `SendResult` is `{record_id, ok, message,
outcome, size, sha256, annotation_id}`; `outcome` is `sent`, `already`, `replaced` or
`refused`. One refusal never stops the others. With neither `record_ids` nor `all`:
`InvalidParams`.

#### `local.overview`
`{handle}` → `{counts: {[id]: integer}, mine_here: Id[], summary: UnsentSummary, jobs:
JobsSummary, requests: SyncRequest[], hubs: {[host]: string[]}, effective}`. For the hub: unsent versions counted on every subproject,
task, category, work and publish above them (the tree's and work rows' "N not sent"), this
person's unsent versions on this machine (Send All), the Ask to Send requests waiting for
them ("Bob asked for v009 [Send]"), whose hub is open on which machine, and the
localization in effect. Records and presence notes only, plus this machine's local files
DB for `summary` and `jobs`. An `UnsentSummary` is the status bar's `{count, size,
oldest_days, max_unsent_days, level}` for this person's versions only on this machine;
`level` is `none`, `ok`, `approaching` (a day before `max_unsent_days`) or `over`. The age
compares a record this machine wrote with this machine's clock. A `JobsSummary` is
`{pending, running: Job[], failed}`.

#### `local.hub_heartbeat`
`{handle, open?: boolean = true}` → `{}`. A presence note on the project record saying this
person's hub has it open (the hub sends one a minute); `open: false` clears it. Liveness is
judged from heartbeats seen to change, never from clocks.

#### `local.latest_reachable`
`{handle, work_id: Id}` → `{record: Record | null, newer: Location[]}`: the newest work
version this machine can open, and the newer ones it cannot (each `Location` with its
`number`). Open and Increment start from it; the hub selects it and names the newer ones.

#### `local.pull`
`{handle, record_ids: Id[], with_dependencies?: boolean = false}` → `{results: PullResult[]}`.
Make Available Locally (TM5-136); `with_dependencies` also brings every version the named
work versions and publish versions depend on (their `publish_versions.closure`, deleted
and purged ones left out):
copy versions from the studio into this machine's Local Cache Folder. A work version or
publish version brings its own files; a work its newest work version and its live publish
version; a category, task, subproject or the project every work below it. Each copy goes
through a hidden temp, is checked by size and sha256 against its record (a studio file that
does not match is refused, never copied), and is remembered with the studio file's size and
mtime: the local copy is read only while the studio's file is still that one. Never over a
copy that is the only one or was saved again since its send. A `PullResult` is `{record_id,
role, ok, outcome, message, size}`; `outcome` is `pulled`, `already`, `skipped` or `refused`.
With localization on and `pull_on_open`, `works.open_version` pulls the same way first.

#### `local.files`
`{handle}` → `{files: LocalFile[], folder: string, area: string | null}`: this project's
copies on this machine. A `LocalFile` is the local files DB row (`record_id`, `role`,
`rel_path`, `size`, `sha256`, `state`: `local`, `sent` or `pulled`, `last_used`) with
`path`, `exists`, `number`, `kind`, `work_id`, `where`, `badge` and `unsent`.

#### `local.clean`
`{handle, dry_run?: boolean = true, paths?: string[] | null, limit_gb?: number | null,
include_deleted_unsent?: boolean = false}` → `{items: CleanItem[]}`. Free Local Space.
`dry_run` (the default) only lists: every local copy with what would happen and why.
Otherwise the planned copies (only `paths` when given) are checked again and removed. A
copy goes only when the studio holds the same file (both hashed), it was not saved again
since its send and it is not open in an application on this machine. `limit_gb` keeps the
most recently used copies up to that size. `include_deleted_unsent` also removes deleted
versions that were never sent, writing a `storage` `{state: lost}` annotation for each. A
`CleanItem` is `{record_id, role, rel_path, path, size, action, reason, number, kind,
last_used}`; `action` is `remove`, `remove_lost` or `keep`.

#### `local.verify`
`{handle}` → `{problems: {record_id, role, path, problem}[]}`: re-hash every local copy
against its sha256; empty when all are intact. A never-sent copy that is gone is a problem.

#### `local.relink`
`{handle}` → `{found: integer}`: after the Local Cache Folder moved (Settings >
Localization), find this project's area in the new folder and remember its copies again.

#### `local.report`
`{handle}` → `{groups: {owner, host, oldest, versions: {record_id, kind, number, work_id,
requests}[]}[]}`: the Unsent Work report for leads, per artist and machine. `oldest` is the
writer's own time, for display only.

#### `local.queue`
`{handle, record_ids: Id[], kind?: "send" | "pull" = "send"}` → `{jobs: Job[]}`. The
per-machine transfer queue (TM5-137), in the `jobs` table of the Local Cache Folder's
`local.sqlite`: any process here (this sidecar, a DCC bridge, `tik local run`) works it. A
version already queued or running is not queued twice. Each id is checked now (a send
needs the version's owner). Starts this sidecar's worker: a thread with its own engine, so
a long copy never holds the project. A `Job` is `{id, project_id, project_root, kind,
record_id, state, attempts, next_try, lease_until, bytes_done, bytes_total, error,
created}`; `state` is `queued`, `running`, `done`, `failed` or `cancelled`.

A worker **leases** a job in one `BEGIN IMMEDIATE` transaction (a queued job that is due,
or a running one whose 60 s lease ran out because its worker died); progress renews the
lease. Before running a job it removes the hidden temps a dead worker left for it (each
temp a copy starts is remembered on the job). A problem that may pass (the share
dropped) is retried after 5 s doubling to 10 min, with jitter, up to 6 attempts; a
refusal fails at once with its sentence. Leases and backoff use this machine's clock
only.

#### `local.run_queue`
`{handle, idle?: boolean = false, wait?: boolean = false}` → `{queued: integer, started:
boolean, running: boolean, results: {job, ok, state, message}[]}`. Work the queue in the
background; poll `local.jobs`. First queues what the policies ask: with `idle` (the hub
has been idle `send_when_idle_minutes`) every unsent version of this person's on this
machine, else with `auto_send_latest` the newest unsent work version of each work. `wait`
returns only once the worker is done (tools, tests). The hub calls it every 30 s.

#### `local.jobs`
`{handle}` → `{jobs: Job[], summary: UnsentSummary, running: boolean, progress: {job,
record_id, done, total}, results: object[]}`: this project's jobs on this machine, the
status bar's summary and the running worker's progress (bytes of the current file).

#### `local.retry_jobs`
`{handle, job_ids: integer[]}` → `{retried: integer}`: failed or cancelled jobs queued
again now, attempts reset; starts the worker.

#### `local.cancel_jobs`
`{handle, job_ids: integer[]}` → `{cancelled: integer}`: queued or running jobs cancelled;
a running copy stops at its next step and its temp at the studio is removed.

### events (live refresh)

Every record written by anyone produces a `record.created` event in its writer's
log. There is no global order: events are ordered per actor by `seq`, and the
cursor is a per-actor map.

#### `events.cursor`
`{handle}` → `{cursor: Cursor}`: the current end of every log. Start polling from
here to skip history.

#### `events.poll`
| param | type | |
|---|---|---|
| `handle` | string | |
| `after?` | Cursor \| null = null | last seen seq per actor; null or `{}` means from the start |
| `limit?` | integer = 1000 | 1..10000 |
| `wait_ms?` | integer = 0 | 0..30000: wait up to this long for the first event (long poll) |

→ `{events: Event[], cursor: Cursor, more: boolean}`. Events are sorted by actor
then seq. Store the returned `cursor` and pass it next time. `more: true` means
the limit cut the page: poll again at once. The index is refreshed before
returning, so `records.get`/`records.children` see the new records.

Hub loop:

```
cursor = events.cursor(handle).cursor
loop:
  r = events.poll(handle, after=cursor, wait_ms=25000)   # HTTP timeout > 30 s
  for e in r.events: if e.type == "record.created": refresh tree node e.payload.parent_id
  cursor = r.cursor
```

The long poll also keeps the idle timer from firing.

## 6. Security model

- Bound to `127.0.0.1` only; peers that are not loopback are refused.
- A new 256-bit token (`secrets.token_urlsafe(32)`) per launch, stored only in the
  owner-only discovery file, compared in constant time.
- `Host` must be `127.0.0.1:<port>` or `localhost:<port>`: a DNS-rebinding page
  cannot reach the port under its own host name.
- `Origin` / `Sec-Fetch-*` present → refused: browsers always add them, the hub
  never does, so no web page can drive the sidecar even with the token.
- JSON-only `Content-Type`, bounded bodies, no chunked encoding.
- Errors never carry tracebacks; internal errors carry an incident id for the log.
- MCP clients never use this port (they use stdio).

## 7. Example session (curl)

```sh
INFO=~/.tik/run/sidecar.json
PORT=$(python -c "import json;print(json.load(open('$INFO'))['port'])")
TOKEN=$(python -c "import json;print(json.load(open('$INFO'))['token'])")
curl -s --noproxy '*' http://127.0.0.1:$PORT/rpc \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"project.open","params":{"project_root":"/jobs/demo"}}'
```
