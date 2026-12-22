# Security model

What each setup really protects, stated plainly. The records and the engine's checks are
the same in every setup; what changes is who can write the files. The
[full table](#what-each-setup-guarantees) is below and the
reasoning in [decision 0013](https://github.com/TikWorks/tik-manager5/blob/main/docs/decisions/0013-people-access-studios.md) and
[its design](https://github.com/TikWorks/tik-manager5/blob/main/docs/design/people-access-studios.md#tiers-what-each-setup-really-guarantees).

## In one line per setup

| Setup | Checks are | Holds against |
|---|---|---|
| Personal project, access mode `open` | none: everything is allowed | nothing; records still say who wrote them and on which machine |
| Plain share, access mode `guardrails` | **advisory**: run by each Tik Manager program on the artist's own machine | honest mistakes, not malice |
| Plain share with a hardened studio folder | **enforced by the file server** for the studio folder only | anyone who cannot write the studio folder, for people, roles, grants, the access mode, studio settings, accepted projects and plugin approvals |
| Gateway (external seats today) | **enforced** on the gateway before every store call | anyone whose only way in is the gateway |
| Server (Phase 3, not built yet) | **enforced**: the server is the only writer | insiders too |

Folder seats (Phase 2) are not built yet.

## What each setup guarantees

| Setup | What it really guarantees | What it does not |
|---|---|---|
| **Open** (personal projects, solo work) | Every record says who wrote it and on which machine. | Nothing is refused: the file system is the only gate. |
| **Guardrails** (a plain share; the default for a new studio) | Every Tik Manager entry point (hub, DCCs, `tik`, farm, inbox) checks roles, grants and the ownership rules on the artist's machine, so an observer cannot publish and an artist cannot delete a sequence, even from a script that uses `tik`. A project whose studio this machine does not know opens read-only. | It prevents mistakes, not malice. The login is self-asserted, anyone who can write the project folder can hand-write records, and anyone who can read it can copy it. |
| **Hardened studio folder** (a plain share where only admins can write the studio folder) | The file server protects the studio's people, roles, grants, access mode, settings, accepted projects and plugin approvals. `tik studio check` says "protected" only when it proves that the person running it cannot write there. | The project folder stays writable by artists, so work, publishes and project records stay at guardrails level. |
| **Folder seat** (Phase 2, no server, for outsiders) | Only the outsider's part of a project is copied into a folder shared with them, and what they send back is checked before anyone accepts it. | Revoking cannot recall files already copied. |
| **Gateway** (external seats today; studio members in Phase 2) | Real sign-in, a 403 for everything outside the person's view, immediate revocation and an audit log of every request. | Staff who can still write the share directly are only under guardrails until the share's permissions make the gateway the only writer. |
| **Server** (Phase 3) | The server is the only writer of project records and publish folders; artists have read-only access to the share. The only setup that also holds against insiders. | |

## A plain share: advisory guardrails

In access mode `guardrails` (the default for a new studio), the hub, the DCCs, `tik`,
headless publishes and the inbox all check roles, grants and the ownership rules before
they write. An observer cannot publish and an artist cannot delete a sequence, even from a
script that calls `tik`. A project whose studio this machine does not know opens
read-only.

This prevents mistakes, not malice:

- The person is the OS login, bound to a studio person (`tik people whoami`). A login is
  self-asserted; `TIK_USER` and `--user` count only in access mode `open`, and
  never for a change to the studio itself (its people, roles and name).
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
  ([sidecar protocol](../developers_guide/sidecar_protocol.md#6-security-model)).

## Gateway and server: enforced

The gateway (decision 0007) signs people in with one-use invitations and short-lived
tokens, authorizes every request on the server (anything outside a seat's tasks is a 403),
revokes at once and keeps an audit log of every request, file downloads included. That
holds for anyone whose only route is the gateway; staff who can still write the share are
at guardrails level until the share's permissions make the gateway the only writer.
Access mode `enforced` opens local engines read-only for that reason.

Setting up a relay or a gateway, step by step for the studio and the artist, is in
[Relay](relay.md) and [Gateway](gateway.md).

The server tier (Phase 3) makes the server the only writer of project records and publish
folders. It is the only setup that also holds against insiders.
