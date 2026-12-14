# Relay and gateway

Both are small, optional programs that a studio runs on one always-on machine.

- The **relay** hands out version numbers, so a team that shares a project through
  Dropbox, Google Drive, OneDrive or Syncthing never gets two `v006`. It never sees or
  stores your files.
- The **gateway** lets a freelancer work on the tasks they are assigned over HTTPS. They
  never mount your share or join a VPN, and what they publish waits in the studio's
  **inbox** until someone accepts it.

A studio on a real file server (SMB, NFS) with no freelancers needs neither.

This page walks through each one twice: what the studio (admin or IT) does, and what the
artist does. The reasoning is in decisions [0004](../decisions/0004-relay.md),
[0007](../decisions/0007-gateway-and-external-seats.md) and
[0013](../decisions/0013-people-access-studios.md), and what each setup protects is in the
[security model](security-model.md). The commands are the same as in
[installing.md](../installing.md#running-a-relay).

## How they work

### The relay: a number dispenser

On a file server, "create this claim file only if it does not exist yet" is atomic, so two
artists can never both claim `v006`. On a sync folder it is not: each machine creates the
file in its own copy, both succeed, and the sync tool later renames one to a "conflicted
copy". The relay is the one place numbers come from:

```
Artist A --- next number? --->  +-------+
         <--------- 6 --------  | Relay |   last number + 1, kept in one SQLite file
Artist B --- next number? --->  |       |
         <--------- 7 --------  +-------+

Files (claim files, scenes, publishes) still travel only through the sync folder.
```

Each save and publish asks the relay for its number, then writes the claim file and the
files into the project folder exactly as before. Requests are signed with a secret per
project. The relay keeps only project ids with their secret, the last number for each
version stack, and who holds each number: no files, names, paths, users, hosts or times.

### The gateway: a door with a guard

```
Freelancer's laptop  <-- HTTPS -->  Gateway (studio machine)  <-->  Project folder
  (sandbox folder)                  sign-in, 403, audit log              |
                                                                      submit
                                                                         v
                                    Studio lead  <-- validate ---  Inbox (quarantined)
                                        |
                                        +-- accept --> a normal live publish version
```

The gateway runs on a studio machine that can reach the project folder, and reads and
writes it like any studio machine. Every request from a freelancer is signed in, checked
against their assigned tasks before anything is read or written, and written to an
append-only audit log (file downloads included). Anything outside their tasks answers
"not allowed", whether or not it exists. Their work versions are saved into the project, so
leads see the progress; only publishing is held back in the inbox for a studio check.

What a freelancer sees: their assigned tasks; only their own work versions and submissions
there (the studio's work in progress on the same task stays hidden); the names of the
subprojects above each task, so paths resolve; the publish versions those tasks use as
inputs; and the notes, statuses and metadata on all of these.

## What is built and what is only designed

The relay is complete. The gateway works end to end for **freelancers on one project at a
time**, from the command line. Studio members signing in through a gateway is designed but
not built.

| Piece | State |
|---|---|
| Relay server and `tik relay use / status / offline / disable` | Built |
| Relay chip in the hub's status bar (connected, unreachable) | Built. Setting a relay up is command line only. |
| **Tik Manager 5 Server** package (its own Python, the engine, `bin/tik-relay`, `bin/tik-gateway`) | Built. A separate download from the artist installer. |
| Gateway for freelancers: invite, join, short-lived tokens, pull, save, submit, revoke, rotate key, audit export, HTTPS | Built |
| Inbox: `tik inbox list / validate / accept / reject` | Built. The hub has no Inbox screen yet (the sidecar's `inbox.*` methods exist). |
| A freelancer saving or submitting from the DCC menu or the hub | Not yet: they save in the DCC, then use `tik seat save` and `tik seat submit`. |
| Inviting from the hub's People page; one identity across a studio's projects | Designed (Phase 2, G2). Today invitations are per project. |
| Studio members signing in through the gateway (access mode `enforced`) | Designed (Phase 2, G1). |
| Folder seats: outsiders with no server, through a shared exchange folder | Designed (Phase 2, G3). |
| Server tier with SSO, which also holds against insiders | Designed (Phase 3, H1). |
| Starting either program at boot (Windows service, systemd), getting certificates | Not provided: the studio sets these up. |

## Relay: what the studio does

Only when the team shares a project through a sync folder. On a file server, skip it.

1. **Pick a machine that stays on** and that everyone can reach: a NAS, a cheap VPS, a
   small server or one always-on workstation. It needs very little: one SQLite file and
   tiny requests.
2. **Unpack the server package**, `tik-manager5-server-<version>-win-x64.zip` (or
   `-linux-x64.tar.gz`). It carries its own Python, so nothing else needs installing.
3. **Start it:**

   ```
   bin\tik-relay serve --db D:\relay\relay.sqlite3 --host 0.0.0.0 --port 8765
   ```

   Without `--host` it only answers on that machine, which is fine for a trial.
4. **Networking.** On a LAN or a VPN, allow port 8765 through the firewall. If artists
   reach it over the internet, put it behind HTTPS with any reverse proxy (Caddy, nginx,
   IIS) and a certificate for a name such as `relay.mystudio.com`. The relay has no HTTPS
   of its own: its signatures prove who asked, but they do not hide the traffic.
5. **Add the project:**

   ```
   bin\tik-relay add-project D:\Dropbox\MyShow --db D:\relay\relay.sqlite3
   ```

   It prints the project's **secret**, a long password.
6. **Point the project at the relay**, once, from your own machine:

   ```
   tik relay use D:\Dropbox\MyShow --url https://relay.mystudio.com --secret <the secret>
   ```

   The address is written into the project's records and reaches every machine when the
   folder syncs. The secret is not: it lives only in each person's own settings file.
7. **Send the secret privately** to each artist (a password manager or a direct message),
   never inside the project folder.
8. **Keep it running.** Start it at boot yourself (Task Scheduler or NSSM on Windows,
   systemd on Linux) and back up the `.sqlite3` file: it remembers the numbers. While the
   relay is down, nobody can save a new version of that project.
9. **Later changes.** If the secret leaks, run `add-project` again and everyone runs
   `tik relay use <folder> --secret <new secret>`. To stop using the relay for the whole
   team: `tik relay disable <folder>`. To take a project off the relay itself (its secret
   stops working): `bin\tik-relay remove-project <folder> --db ...`.

## Relay: what the artist does

1. **Let the project folder sync** to your machine.
2. **Save the secret once:**

   ```
   tik relay use D:\Dropbox\MyShow --secret <the secret>
   ```

   It goes into a file only your login can read (`%APPDATA%\Tik\relay.json`,
   `~/.config/tik/relay.json`). There is no hub field for it yet.
3. **Day to day, nothing changes.** Save, increment and publish as before, from the hub or
   the DCC menu. The hub's status bar shows **Relay connected**.
4. **If the relay is down**, the save stops before anything is written, with a message
   that the relay is unreachable, and the chip turns red. Wait for it to come back and save
   again. This is on purpose: quietly falling back is how duplicate `v006` files come back.
5. **If you must keep working without it**, turn on offline mode for your machine, and off
   again when the relay is back:

   ```
   tik relay offline D:\Dropbox\MyShow on
   tik relay offline D:\Dropbox\MyShow off
   ```

   While it is on, saves use claim files alone and are marked offline, so two people can
   get the same number again; `tik verify` lists any duplicate. Once it is off, the relay
   starts above every number your machine has seen.

## Gateway: what the studio does

Only when freelancers outside the studio work on a project.

1. **Pick a studio machine** that can reach the project folder (its account needs write
   access there) and that the internet can reach.
2. **Unpack the server package** (the same one as the relay) and use `bin\tik-gateway`.
   From the source code it is `python gateway\run_gateway.py` with the same arguments.
3. **Get a name and a certificate.** A DNS name such as `gateway.mystudio.com` pointing at
   your public address, the port forwarded on your router (8770 by default), and a
   certificate for that name as PEM files (Let's Encrypt or your own CA). Or put the gateway
   behind an HTTPS reverse proxy. Nothing in Tik Manager gets or renews certificates.
4. **Add the project:**

   ```
   bin\tik-gateway add-project D:\Projects\MyShow --url https://gateway.mystudio.com --db D:\gateway\gateway.sqlite3
   ```

5. **Start it:**

   ```
   bin\tik-gateway serve --db D:\gateway\gateway.sqlite3 --host 0.0.0.0 --port 8770 --tls-cert D:\gateway\cert.pem --tls-key D:\gateway\key.pem
   ```

   It warns when it listens beyond the machine without HTTPS.
6. **Invite a freelancer** to one or more tasks:

   ```
   bin\tik-gateway invite D:\Projects\MyShow --task Shots/SQ010/SH0010/anim --name "Jane Doe" --email jane@example.com --db D:\gateway\gateway.sqlite3
   ```

   It prints a `tik-invite:...` line that works once, for 7 days (`--days` changes that).
   Send it privately. The name comes from the studio, not from the freelancer. Inviting
   creates an **assignment** on each task, and the assignments decide what the freelancer
   can see.
7. **Check what arrives in the inbox:**

   ```
   tik inbox list D:\Projects\MyShow
   tik inbox validate D:\Projects\MyShow <submission>
   tik inbox accept D:\Projects\MyShow <submission>
   tik inbox reject D:\Projects\MyShow <submission> --reason "Wrong frame range"
   ```

   Validate checks the files' hashes and runs the category's validators on this machine
   (`--plugins <folder>` adds a folder of them). It does not run the extractors again,
   because the studio may not have the freelancer's DCC: each extractor step is answered by
   the submitted file for that role. Accept makes a normal live publish version that
   records who sent, validated and accepted it, and publish hooks (production trackers) run
   as for any publish. Reject needs a reason, which the freelancer sees.
8. **When the job ends, revoke the seat.** It stops working on the next request, and its
   assignments end:

   ```
   bin\tik-gateway list-seats --db D:\gateway\gateway.sqlite3
   bin\tik-gateway revoke <seat id> --reason "job done" --db D:\gateway\gateway.sqlite3
   ```

   Files the freelancer already downloaded stay on their machine: revoking stops access,
   it cannot take back copies.
9. **If a token may have leaked**, `bin\tik-gateway rotate-key D:\Projects\MyShow` refuses
   every access token of the project at once; seats that are not revoked get a new one
   automatically.
10. **Keep it running.** Start it at boot yourself and back up `gateway.sqlite3`: it holds
    the seats, their sessions and the audit log. `bin\tik-gateway audit export --out
    audit.jsonl` writes the log as JSON lines. Staged uploads are swept after a day.

## Gateway: what the freelancer does

1. **Install Tik Manager 5** with the normal artist installer. No VPN, no share to mount.
2. **Join with the invitation:**

   ```
   tik seat join tik-invite:... --sandbox D:\Work\MyShow
   ```

   This trades the one-use invitation for a sign-in that lasts 30 days, kept in a file only
   your login can read. The 15-minute access tokens behind it renew on their own.
3. **Pull what the task needs:**

   ```
   tik seat pull
   ```

   The sandbox folder is laid out like the project: a read-only copy of the records you may
   see, the published inputs your task uses (a rig, a layout), the task's newest publishes
   and your own latest work versions, all at the same project-relative paths. A file is
   downloaded again only when it changed.
4. **Work in your DCC** on the files in the sandbox and save with the DCC's own save. The
   Tik Manager menu and the hub do not talk to the gateway yet.
5. **Save a work version to the studio:**

   ```
   tik seat save Shots/SQ010/SH0010/anim/Animation shot.ma --work main --dcc maya
   ```

   It uploads and becomes a real work version in the project, so leads see your progress.
   It only ever adds a new version; it never overwrites one.
6. **Submit a publish:**

   ```
   tik seat submit <work version id> --element scene=shot_publish.ma --entry scene
   ```

   It goes to the studio's inbox, quarantined, and is not live until someone accepts it.
7. **Follow up** with `tik seat status`: your tasks, their inputs and each submission's
   state (quarantined, validated, live or rejected, with the reason).
8. **Offline.** Work on files you already pulled goes on. Pull, save and submit need the
   gateway, and nothing is queued to send later. When the 30-day sign-in runs out, or the
   studio revokes the seat, you need a new invitation.

## Studio members and the gateway

Not built yet. Today in-house artists do not use the gateway: they work on the share
directly, under the studio's access mode (`guardrails` by default), which prevents honest
mistakes, not malice.

The Phase 2 design ([G1](../design/people-access-studios.md#g1-studio-wide-gateway-sign-in-and-enforced-mode-phase-2))
makes one gateway serve the whole studio. Members sign in with an invitation or an email
link (passwords optional, and never on a share), the hub's person chip shows how long the
session has left, people work in local folders ([decision 0014](../decisions/0014-local-work.md)),
and saving and publishing go through the gateway while the share is read-only for artist
accounts. An admin resets someone with a new invitation that keeps the same person and
never shows the admin a password.

**Do not switch a studio to access mode `enforced` yet.** The engine already supports it:
it makes every local engine read-only and says changes go through the studio's gateway or
server. Today's gateway cannot take saves or publishes from studio members, so in-house
artists would have no way to save. `tik access preview --mode enforced` shows who would
lose what, without changing anything.

## Good to know

- **They work together.** The gateway saves through the engine's normal numbering, so on a
  sync-folder project that uses a relay, a freelancer's saves get their numbers from the
  relay too.
- **Secrets stay off the share.** Relay secrets and gateway tokens never go into project or
  studio records: records are write-once and travel with the folder, so a secret there
  could never be taken back.
- **Both listen only on their own machine** unless `--host` says otherwise, and both cap
  what they accept (the relay 16 KiB per request, the gateway 4 GiB per upload by default).
