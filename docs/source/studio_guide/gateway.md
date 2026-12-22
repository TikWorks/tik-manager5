# The gateway, for freelancers

**You need this only if** people outside the studio work on your project and you do not want to give them
your VPN or your files.

```{tik-diagram} gateway
```

The gateway runs on a studio computer that can reach the project folder. Every request from a freelancer is
signed in, checked against the tasks they were given, and written to a log. Their publishes wait in an inbox until
someone in the studio accepts them.

What a freelancer sees: their assigned tasks; only their own work versions and submissions
there (the studio's work in progress on the same task stays hidden); the names of the
subprojects above each task, so paths resolve; the publish versions those tasks use as
inputs; and the notes, statuses and metadata on all of these.

What a lead does with it from day to day is in [Freelancers](freelancers.md).

## Set it up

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
   bin\tik-gateway invite D:\Projects\MyShow --task Shots/SQ010/SH0010 --name "Jane Doe" --email jane@example.com --db D:\gateway\gateway.sqlite3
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

## What the freelancer does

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
   tik seat save Shots/SQ010/SH0010/Animation shot.ma --work main --dcc maya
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

## What is not there yet

- The hub has no inbox window. Use `tik inbox`.
- Freelancers save in their DCC and then use `tik seat save` and `tik seat submit`. The Tik Manager menu does
  not talk to the gateway.
- An invitation is for one project, not for the whole studio.

### People inside the studio

Not built yet. Today in-house artists do not use the gateway: they work on the share
directly, under the studio's access mode (`guardrails` by default), which prevents honest
mistakes, not malice.

The Phase 2 design ([G1](https://github.com/TikWorks/tik-manager5/blob/main/docs/design/people-access-studios.md#g1-studio-wide-gateway-sign-in-and-enforced-mode-phase-2))
makes one gateway serve the whole studio. Members sign in with an invitation or an email
link (passwords optional, and never on a share), the hub's person chip shows how long the
session has left, people work in local folders ([decision 0014](https://github.com/TikWorks/tik-manager5/blob/main/docs/decisions/0014-local-work.md)),
and saving and publishing go through the gateway while the share is read-only for artist
accounts. An admin resets someone with a new invitation that keeps the same person and
never shows the admin a password.

**Do not switch a studio to access mode `enforced` yet.** The engine already supports it:
it makes every local engine read-only and says changes go through the studio's gateway or
server. Today's gateway cannot take saves or publishes from studio members, so in-house
artists would have no way to save. `tik access preview --mode enforced` shows who would
lose what, without changing anything.
