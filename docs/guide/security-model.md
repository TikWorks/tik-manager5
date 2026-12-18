# Security model

What each setup really protects, stated plainly. The records and the engine's checks are
the same in every setup; what changes is who can write the files. The full table is in
[installing.md](../installing.md#who-can-change-what-what-each-setup-guarantees) and the
reasoning in [decision 0013](../decisions/0013-people-access-studios.md) and
[its design](../design/people-access-studios.md#tiers-what-each-setup-really-guarantees).

## In one line per setup

| Setup | Checks are | Holds against |
|---|---|---|
| Personal project, access mode `open` | none: everything is allowed | nothing; records still say who wrote them and on which machine |
| Plain share, access mode `guardrails` | **advisory**: run by each Tik Manager program on the artist's own machine | honest mistakes, not malice |
| Plain share with a hardened studio folder | **enforced by the file server** for the studio folder only | anyone who cannot write the studio folder, for people, roles, grants, the access mode, studio settings, accepted projects and plugin approvals |
| Gateway (external seats today) | **enforced** on the gateway before every store call | anyone whose only way in is the gateway |
| Server (Phase 3, not built yet) | **enforced**: the server is the only writer | insiders too |

Folder seats (Phase 2) are not built yet.

## A plain share: advisory guardrails

In access mode `guardrails` (the default for a new studio), the hub, the DCC panels, `tik`,
headless publishes and the inbox all check roles, grants and the ownership rules before
they write. An observer cannot publish and an artist cannot delete a sequence, even from a
script that calls `tik`. A project whose studio this machine does not know opens
read-only.

This prevents mistakes, not malice:

- The person is the OS login, bound to a studio person (`tik people whoami`). A login is
  self-asserted; `TIK_USER` and `--user` count only in access mode `open`.
- Anyone who can write the project folder can write records by hand, and anyone who can
  read it can copy every file. Hiding parts of a project is a display filter.
- Records are write-once and every change is an annotation, so each record keeps its
  **History** (right-click > History...). It is an audit trail, not a tamper-proof one.

## Making the studio folder really protected

Only the file server can enforce anything on a share. Let only admins write the studio
folder:

1. `tik access acl-plan --admins GROUP --artists GROUP` prints the `icacls` or `chmod`
   commands for your studio folder. It changes nothing.
2. Run them on the file server.
3. Log in as an artist and run `tik studio check`. It tries to write a probe file in each
   part of the studio folder and says **Protected** only when every write is refused. Run
   as an admin it says "Not proven".

Then the studio's people, roles, grants, access mode, settings, accepted projects and
plugin approvals are protected. The project folders stay writable by artists, so works,
publishes and project records stay at guardrails level.

## What Tik Manager does on every setup

- **Plugin approval.** Outside access mode `open`, studio and project plugins load only
  when an admin approved their sha256 (`tik studio approve-plugins`, Settings > Studio >
  Plugin approval). A user's own plugin folders are theirs and load as they are.
- **Read-only publish files.** Published files are made read-only once hashed
  (`publish.write_protect`, on by default); `tik verify` reports any that became writable.
- **Attributed live and promoted.** Set live and Promote write who, from which machine and
  why before the pointer moves; `tik verify --repair-pointers` rebuilds a pointer from them.
- **No passwords on a share.** No setup keeps a password or a password hash in a project
  or studio folder.
- **The sidecar** answers only on `127.0.0.1`, with a new token per launch kept in an
  owner-only file, and refuses browser requests
  ([sidecar-protocol.md](../sidecar-protocol.md#6-security-model)).

## Gateway and server: enforced

The gateway (decision 0007) signs people in with one-use invitations and short-lived
tokens, authorizes every request on the server (anything outside a seat's tasks is a 403),
revokes at once and keeps an audit log of every request, file downloads included. That
holds for anyone whose only route is the gateway; staff who can still write the share are
at guardrails level until the share's permissions make the gateway the only writer.
Access mode `enforced` opens local engines read-only for that reason.

Setting up a relay or a gateway, step by step for the studio and the artist, is in
[Relay and gateway](relay-and-gateway.md).

The server tier (Phase 3) makes the server the only writer of project records and publish
folders. It is the only setup that also holds against insiders.
