# 0014: Local work (TM4 localization)

Status: accepted on 2026-10-14 as the working default.

## Context

Arda's review on 2026-10-14: localization "is an important part of the remote workflow.
Artists can for example work on their local folders and only publish to the synced
folders. This will save space, time and bandwidth." TM5 had none of it.

What TM4 got wrong, read from `mixins/localize.py`, `objects/work.py`,
`objects/publisher.py`, `objects/purgatory.py` and `ui/mcv/version_mcv.py`:

- The local cache is keyed by the project folder's name, so two projects called "Show"
  share one cache and one purge.
- The artist's absolute local path goes into shared version data.
- Teammates check that path on their own disk, so every healthy local version shows them
  a red sync warning.
- Sync is an unverified move. A copy that drops halfway leaves a partial file at origin,
  every later sync refuses, and the artist's only safety copy is gone.
- Publishes sync one element at a time and can end up half there.
- Localization is a per-user switch with no studio control, so one artist's Cache Publish
  Files makes publishes unreachable for everyone.
- There is no batch, progress, retry, lost state, or way to ask the owner for a file.

## Decision

1. Every work version and publish version stays a central write-once record with a
   centrally claimed number. Only its file may live on one machine. The record body gains
   `storage` (`origin` or `local`); later changes go in a reserved `storage` annotation,
   and Ask to Send is a `sync_request` log annotation. Records never hold an absolute or
   local path.
2. One resolver, `Engine.locate()`, tells every reader where a file is: at the studio, on
   this machine, on another machine (with host and owner), not here yet, lost or missing,
   with a sentence instead of an exception. Lists answer from records alone.
3. Each machine has a Local Cache Folder. Each project's area in it is keyed by the
   project id, not its folder name, holds a `.tik-local.json` marker, and mirrors the
   project-relative paths of origin.
4. A `localization` settings section at studio and project scope sets the policy (off,
   optional, on by default, required) and what goes local (work files, publish files,
   publish staging, send source on publish, auto-send, warn after N days unsent). The
   artist's switch is chosen per project and clamped by the policy.
5. Send to Studio copies to a hidden temp file beside the target, verifies size and
   SHA-256, and links it into place with an exclusive create. It never moves, never
   overwrites a file this machine did not send, and is safe to repeat. Only then is the
   `storage` annotation written.
6. Publishes from local work are extracted into local staging and recorded only after the
   whole package is at the studio and verified, so nobody sees a half-copied publish.
   TM4's Cache Publish Files stays as an option: the record comes first, but Set Live,
   Promote, ingests on other machines and tracker posts wait for the package.
7. Teammates see where every version is, can Ask to Send, and see when the owner's hub is
   open. The owner or an admin can Mark as Lost, per version or per machine. Open and
   Increment default to the newest version this machine can reach, and warn about newer
   unsent ones.
8. A Local Files page offers Make Available Locally and Free Local Space, which lists
   everything first and by default removes only copies verified at the studio. Sends and
   pulls run from a resumable per-machine queue in SQLite.
9. Path roots per OS and a DCC project context (Maya workspace and dirmap, Houdini `$JOB`,
   a Nuke filename filter, a Blender load handler) let scenes open from any drive letter,
   mount or local area.
10. Phase 2: offline drafts that get their number on reconnect, sending through the
    gateway with no VPN, a local read cache of inputs, and previews that follow the
    policy.

This replaces the local-work section of the people design; 0013 covers people and
access only.

The full design is `docs/design/local-work.md`.

## Consequences

- `storage`, `sync_request` and the `localization` and `paths` settings sections join
  `docs/source/developers_guide/schema.md`. New actions: send_version, mark_lost, request_send, purge_files.
- Every reader (open, save, context_for_path, publish verify, the bridge, the sidecar,
  plugin transports) goes through `locate()`. Reading support ships to every machine
  before any machine writes local versions, so the project policy defaults to off.
- On a plain share the policy is honoured by every TM5 client but cannot be forced, and
  the hub says so. The gateway makes "at the studio" a server-checked fact.
- Jira: epic TM5-117 (TM5-131 to TM5-138) in Phase 1; TM5-139 to TM5-141 in Phase 2.
