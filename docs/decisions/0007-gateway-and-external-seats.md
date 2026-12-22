# 0007: The gateway, external seats and the studio's inbox

Status: accepted as defaults on 2026-10-10, open to change by Arda. Amended by 0013:
external people become studio principals and the gateway serves a whole studio.

## Context

Sections 7.1 to 7.4 of the product document:

- On a plain file share nothing is enforced. Enforcement comes from a **gateway**: the same
  engine with the policy layer on. Everything that must be controlled passes through it.
- Principals are users, service accounts and external seats. Roles at project scope are
  owner, admin, lead, artist and external. Grants attach a principal to a subtree or a task
  list with capabilities. External is default deny; an **assignment** derives its grant
  automatically. `authorize(principal, request)` runs on every API request before any store
  call.
- A freelancer never mounts the share or gets a VPN. They get an invitation, sign in, and
  see only their assigned tasks, the inputs those tasks depend on (from publish manifests'
  inputs), their own work versions and their reviewers' notes. Inputs arrive in a local
  sandbox. **Publish becomes submit**: the work goes to the studio's inbox, is validated
  studio-side and only then becomes live. Ingest states: submitted, quarantined, validated,
  live, rejected. When the job ends the token is revoked.
- Tokens are short-lived and bound to grants; a self-hosted gateway verifies them locally.
- Every gateway request is audit-logged, append-only, reads of files included.

The engine already had `principal` and `grant` records, the capabilities `read_meta`,
`read_files`, `write_work_versions`, `publish`, `review` and `configure`, and `authorize()`
before every engine operation (`AllowAllPolicy` on a plain share, `GrantPolicy` for a
server). Phase 2 needed the rest. SSO (SAML, OIDC) is not in scope: the studio issues its own
tokens.

## Decision

### Where it lives

Decision 0001 put the hosted gateway outside the LGPL distribution. The service is the
top-level `gateway/` folder (package `tik_gateway`; LGPL-3.0-or-later since decision 0016), laid out
like `relay/` and run with `python gateway/run_gateway.py`. It is not in the installers.

What every machine needs stays in the LGPL engine:

| module | what |
|---|---|
| `tik_manager5.engine.seats` | the seat view and `SeatPolicy` |
| `tik_manager5.engine.auth` | `submit`, assignments' derived grants, `live_assignments` |
| `tik_manager5.inbox` | submissions, their states, validation with the 0006 workflow, accept, reject |
| `tik_manager5.seats` | the wire format, the client, this machine's seats, the sandbox |
| `tik seat`, `tik inbox` | the commands |
| `inbox.*`, `seat.status` | the sidecar methods for the hub |

### Records

Two new kinds, both write-once, changed only through annotations (docs/source/developers_guide/schema.md, External
seats and the inbox):

- **`assignment`** under a task: `principal_id`, `capabilities`, `inputs`. It derives a grant
  on the task. Default capabilities: `read_meta`, `read_files`, `write_work_versions`,
  `submit`. A `deleted` annotation ends it; another task is another assignment.
  `GrantPolicy` honours assignments for every principal type, so a server can use them for
  studio artists too.
- **`submission`** under the seat's work version: what was submitted, with each file's role,
  name, SHA-256 and size. Its state is an `ingest` annotation; only `tik_manager5.inbox` writes that
  field (`annotate` refuses it otherwise), so a generic annotation can never make a submission
  live.

One new capability, **`submit`**. A seat never holds `publish`: with it, it could publish
straight into the live project. The roles of 7.2 (owner, admin, lead, artist, external) are
not records yet; they are presets of capabilities for a later admin screen.

### What a seat sees

`seat_view(index, principal)` computes it; `SeatPolicy` (a `GrantPolicy`) answers
`authorize()` with it for external principals:

- the assigned tasks, with their categories, works, publishes and publish versions;
- of the work versions and submissions there, **only the seat's own**: the studio's work
  in progress on the same task stays hidden;
- the **names** of the records above each task (project, subprojects), so paths resolve,
  and nothing else of them;
- the **inputs**: every publish version in the `inputs` of a work version or publish version
  under the task (the publish manifests), the studio's hidden work versions included (what
  the task used is what it depends on, without showing the work), those the assignment names,
  and the newest and the live publish version of each of their publishes so a seat can update;
- the annotations of all of these (labels, statuses, metadata, the reviewers' notes, the
  submissions' states), except production tracker links and the relay address.

A record outside the view answers **403 whether or not it exists**, so ids cannot be probed.
Views are cached per principal until the project gains a record (records only ever get added,
so the count is a correct generation).

### The gateway

Standard library only: `http.server` (threaded) and `sqlite3`, like the relay.

- **Projects.** `add-project` records the folder, a token key and the address seats use. The
  gateway reads and writes the project folder like any studio machine. One index per project,
  shared by all seats and kept current from the event logs. Seats write through their own
  engines as `<seat id>@gateway-<host>`, so every record says who made it.
- **Every request** authenticates (except `health`, `join`, `token`), then calls
  `authorize(principal, action, target, SeatPolicy)` before any store call, and is
  audit-logged before its answer leaves.
- **Calls** (`tik_manager5.seats.protocol`): `GET /v1/seat`, `/v1/view`, `/v1/records/<id>`,
  `/v1/files/<id>?role=`, `/v1/submissions`; `POST /v1/uploads`, `/v1/works`,
  `/v1/work_versions`, `/v1/submissions`; `POST /v1/join`, `/v1/token`; `GET /v1/health`.
- **Uploads** are authorized for their target (the work, or the work version) before a byte
  is stored, checked against the client's SHA-256, capped (4 GiB by default), staged outside
  the project, used once by the seat that sent them, and swept after a day.
- **Saving** a work version runs the engine's normal save with a scene handler that copies
  the upload: claims, numbering (relay included), records and pointers are unchanged. A seat
  only ever creates new work versions; overwriting one is refused.
- **Inputs** a seat names on a work version or submission must be in its view (403 otherwise).
- **HTTPS**: `--tls-cert`/`--tls-key` (the standard library's `ssl`, TLS 1.2+), or a reverse
  proxy. It binds `127.0.0.1` unless told otherwise and warns when it listens beyond that
  without TLS.

### Tokens

Studio-issued, verified locally, no call to anything per request:

| token | form | lifetime (default) | kept by the gateway as |
|---|---|---|---|
| invitation | 256-bit random, sent as `tik-invite:<base64 {url, token}>` | 7 days, one use | SHA-256 |
| refresh | 256-bit random, from `join` | 30 days (the job) | SHA-256 |
| access | `tik1.<payload>.<HMAC-SHA256>` under the project's token key | 15 minutes | nothing (stateless) |

The access token names the seat, the project, the session and the assignments it was issued
for. Every request verifies its signature and expiry with the gateway's own clock (one
machine, so no cross-machine clock comparison), then checks that neither the seat nor the
session was revoked. What the seat may do is decided by the live records at that moment, so
an ended assignment takes effect at once, and a new token is refused when the seat has no
live assignment. `revoke` marks the seat revoked (every session and unused invitation dies
with it) and ends its assignments in the project. Rotating the project's token key
(`run_gateway.py rotate-key`, `GatewayDb.rotate_key`) kills every access token of the project. Secrets never go into
records, which are write-once and travel with the project folder (as for the relay, 0004).

The client keeps the refresh token in the user's `seats.json` (mode 0600; `%APPDATA%\Tik`,
`~/.config/tik`, or `TIK_SEATS_CONFIG`) and the access token in memory, refreshing it before
it runs out and once more when the gateway says `expired` or refuses the signature (after a
key rotation).

### Audit

One SQLite row per request, written before the answer is sent: when (the gateway's clock),
the seat and session (also for refusals whose token verified), the remote address, method,
path, the engine action and its target record, the status and the outcome. File reads are
rows like any other. Triggers refuse `UPDATE` and `DELETE` on the table, so the log is
append-only short of replacing the file. `run_gateway.py audit export` writes JSON lines
(`--project`, `--seat`, `--after <seq>`), ordered by sequence.

### The inbox

A submission arrives through the gateway like this:

1. The seat uploads each file, then names them with roles and an entry role.
2. The gateway (as the seat) writes the `submission` record. The files are moved into
   `<metadata root>/inbox/<id>/package/<role>/<name>`, outside the project tree, and their
   hashes are checked against the seat's.
3. The gateway (as its own service principal) writes `quarantined`. **Quarantine is the
   default and the only way in.**

On a studio machine (`tik inbox`, or the hub through `inbox.*`):

- **validate** checks the files against the recorded hashes, the entry role, that the work
  version is still the submitter's and live, and that every input is a publish version the
  submitter could see. Then it runs the category's publish workflow (decision 0006) with the
  plugins installed there:
  - validators run for real; scene validators get the submitted scene through
    `get_scene_file()` of a standalone handler;
  - extractors are not run again: each extractor step is answered by the submitted element
    of each role it produces, so a submission missing a role the workflow writes fails that
    step;
  - a role nobody produces is published as sent, with a warning.

  Passing makes it `validated`; failing leaves it `quarantined` with the report. The report
  pins the files' hashes.
- **accept** needs `validated` and files unchanged since. It publishes through
  `Engine.publish`, so claims, the relay, live pointers, manifests and publish hooks
  (production trackers) behave exactly as for a studio publish. The publish version's
  `author` is the seat, `created_by` the person who accepted, and `body.submission` records
  the submission, who submitted it, who validated and who accepted. A publish version naming
  the submission makes it `live`, even if writing the final `ingest` annotation failed.
- **reject** needs a reason, which the seat sees in `tik seat status`. `live` and `rejected`
  are final.

### The seat's machine

- `tik seat join <invitation> [--sandbox DIR]` trades the invitation for a session and saves
  the seat.
- `tik seat status` lists tasks, inputs and submissions with their states and reasons.
- `tik seat pull` fills the **sandbox**, a folder laid out like the project:
  - `.tik/` is a read-only mirror of the records the seat sees, so `Engine.open(sandbox)`
    browses it offline and paths resolve;
  - the inputs' elements, the task's newest publish versions and the seat's own latest work
    versions are downloaded at their project-relative paths, fetched again only when the
    SHA-256 differs.
- `tik seat save <category path> FILE --work NAME --dcc DCC` (or a work id) saves a work
  version; `tik seat submit <work version> --element ROLE=FILE ... --entry ROLE` submits.

## Choices made where the spec forks

- **Work versions are saved into the project; publishes are not.** A seat's work version
  (its own, visible to the studio) goes through the normal save path. Only publishing, which
  makes something live for others, is held in the inbox. The alternative, keeping work
  versions in the inbox too, would hide the seat's progress from leads.
- **Submissions are records, the inbox's files are under the metadata root.** The studio's
  inbox needs no gateway (it is the project folder), syncs with it, and the hub reads it
  through the sidecar like everything else.
- **`submitted` is short-lived.** It is the state between the record and the gateway's
  quarantine (a gateway that died in between leaves it there; validation treats it like
  quarantined).
- **Validation runs extractor steps from the submitted files** rather than re-extracting:
  the studio may not have the freelancer's DCC, and the scene was already saved as a work
  version the studio can open and re-publish itself if it distrusts the package.
- **Inputs include what the studio's hidden work versions used**, not only publish
  manifests: a shot whose animation was started in the studio depends on the rig the studio
  loaded, before anything was published.
- **Seat names come from the invitation**, not from the freelancer, and the principal id is
  the `principal` record's id, so the audit log, records and inbox agree.

## Limitations, for later

- The DCC panel does not save or submit through the gateway yet: a freelancer saves from the
  DCC into the sandbox and uses `tik seat save` and `tik seat submit`. The client API
  (`GatewayClient`) is what the panel will call.
- No SSO, no roles as records, no per-seat upload quota, no resumable uploads.
- The mirror keeps records the seat could once see after an assignment ends (it is their
  copy of what they were given). Files already pulled stay on their machine: revocation stops
  access, it cannot take back copies.
- One gateway process serves one project index with a lock per project; seats' requests on
  one project are serialized while they touch the engine (file streaming is not).
- A seat's work versions carry no thumbnail.

## Consequences

- The plain share is unchanged: `AllowAllPolicy` everywhere, no new store, and
  `tests/store_contract.py` is untouched (the sandbox mirror is a `FileStore`).
- `annotations.set` no longer lists `ingest`, and `GrantPolicy` now honours assignments.
- Tests: `tests/inbox` (view, policy, submissions, validation, CLI) and `tests/gateway`
  (tokens, database, HTTP, sidecar methods, and the end-to-end path from invitation to live
  publish to revoked).
