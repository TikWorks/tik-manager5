# 0004: The relay hands out version numbers

Status: accepted on 2026-10-10, open to change by Arda.

## Context

Version numbers are claimed with an exclusive create of a claim file
(`claims/<stream>/v00006.claim`). On a real file share (SMB, NFS) that create is atomic
across machines. On a sync folder (Dropbox, Google Drive, OneDrive, Syncthing) it is not:
each machine creates the file in its own copy, both succeed, and the sync tool later keeps
one and renames the other to a "conflicted copy". The store already detects those copies
(`tik_manager5.store.fs.conflicts`), but by then two artists have both saved `v006`.

The roadmap's Phase 2 starts with "the relay: a tiny online service that hands out version
numbers from one place, so remote teams on Dropbox stop getting two v006 files. It never
stores your files."

## Decision

**What it is.** `python relay/run_relay.py serve` runs a small HTTP service (`tik_relay.server`, standard
library only: `http.server` and `sqlite3`). For each project and each stream (a work's work
versions, a publish's publish versions) it keeps the last number it handed out and gives the
next one to whoever asks first. Its state is one SQLite file; every change runs in
`BEGIN IMMEDIATE` with `synchronous=FULL`, so a number is on disk before its answer leaves and
two relay processes on one file still never hand out one number twice.

**Calls.** `POST /v1/claim {stream, owner_token, hint, request_id}` → `{number}`;
`POST /v1/abandon {stream, number, owner_token}`; `POST /v1/status {stream?}`; and an unsigned
`GET /v1/health`. `claim` returns `max(last, hint) + 1`. A retry with the same `request_id`
returns the same number and burns nothing; the client retries lost connections that way.

**How a project uses it.** A `relay` annotation on the project record names the relay's
address (`tik relay use ROOT --url ...`). It is a write-once record like every other change,
so the latest change wins (decision 0003) and every machine follows once the project folder
has synced. The engine (`tik_manager5.engine.numbering`) then gets each number from the relay and
still writes the claim file with that number, so the folder layout, the claim states and
every reader are unchanged. Projects without the annotation claim exactly as before.

**The store port is unchanged.** The relay is a numbering strategy in the engine, used by
`EngineContext.claim_next`, not a new store: `FileStore` and `MemoryStore` keep passing
`tests/store_contract.py` as they are, and no capability was added. `StorePort.claim` with
an explicit number stays the file-level primitive (the TM4 importer uses it); the engine's
next claim through the relay starts above whatever it wrote, through the hint.

## When the relay is down

Saving a new work version or publishing fails with `RelayUnreachable` and a sentence that
says so, before anything is written. The engine never falls back to claim files on its own:
that is exactly how duplicates come back, and nobody would notice until the sync tool made a
conflicted copy.

Work can go on deliberately with **offline mode**, per machine:
`tik relay offline ROOT on` (or `TIK_RELAY_OFFLINE=1`). Claims then use claim files alone and
carry `extra.relay = "offline"`. Duplicates are possible again while it is on, and the existing
conflict-copy detection reports them. When the relay is back and offline mode is off, the hint
makes the relay start above every offline claim this machine sees.

Abandoning a claim (a failed publish extraction) also tells the relay, as a courtesy for its
status counts; a relay that is down changes nothing there.

## Security model

- **Per-project shared secret.** `run_relay.py add-project` creates a 256-bit secret for a
  project on the relay. Every request carries `X-Tik-Project` and
  `X-Tik-Signature: sha256=<HMAC-SHA256(secret, body)>`; the relay compares in constant time
  (`hmac.compare_digest`). An unknown project and a bad signature get the same 401, so ids
  cannot be probed.
- **No cross-use of a signed body.** The body names its op and project, and both must match
  the path and the header. Replaying a whole request is harmless: `claim` is idempotent by
  `request_id`, `abandon` is idempotent, `status` reads.
- **The secret is never in a record.** Records are write-once and travel with the project
  folder; a secret there could never be rotated or taken back. Each machine keeps it in a
  file only its user can read (`%APPDATA%\Tik\relay.json`, `~/.config/tik/relay.json`;
  `TIK_RELAY_CONFIG` moves it, `TIK_RELAY_SECRET` supplies it on farms). Rotating is
  `run_relay.py add-project` again, then `tik relay use --secret` on each machine. Taking a
  project off the relay is `run_relay.py remove-project`; its numbers are kept.
- **Binding.** It listens on `127.0.0.1` unless `--host` says otherwise, and prints a warning
  when it does. HMAC proves who sent a request but does not hide it: across the internet,
  put HTTPS in front (any reverse proxy). Bodies are capped at 16 KiB.
- **Owner tokens** are random per claim; abandoning someone else's number is refused.

## What it never stores

No files, no record bodies, no names, paths, users, hosts or timestamps. Only: project ids
with their secret and an optional display name; per stream, the last number; per number
handed out, its owner token, its state (claimed or abandoned) and the request id that got
it. Stream and project ids are UUIDs that mean nothing without the project folder.

## Where it lives

Decision 0001 put "the hub, server, relay and hosted gateway" outside the LGPL distribution,
so the service is in the top-level `relay/` folder (package `tik_relay`; LGPL-3.0-or-later since
decision 0016), like `hub/`. It is run with `python relay/run_relay.py`. What every
project machine needs stays in the LGPL engine: the client (`tik_manager5.relay.client`), the wire
format (`tik_manager5.relay.protocol`), this machine's secrets (`tik_manager5.relay.local`), the numbering in
`tik_manager5.engine.numbering` and the `tik relay use|status|offline|disable` commands. The relay is
not in the installers; studios run it from the source folder for now.

## Consequences

- Sync-folder teams with a relay stop getting duplicate numbers (`tests/relay/
  test_sync_folder.py` shows both sides: two copies synced by the test produce two v001
  without a relay and never do through one).
- A save now needs the relay to answer, when a project names one. The hub's status bar shows
  whether it does (`relay.status`), so the failure is visible before someone saves.
- The relay is the first network service a project may depend on. It is small enough to run
  on a NAS, a cheap VPS or one artist's always-on machine.
