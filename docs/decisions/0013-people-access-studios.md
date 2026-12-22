# 0013: People, access and studios

Status: accepted on 2026-10-14 as the working default. Point 3 amends decision 0011 and
point 11 amends decision 0007.

## Context

Arda's review on 2026-10-14: users and permissions were "the WEAKEST spot of TM4. It was
not secure, not robust". Users are one of the main reasons for the studio folder (TM4's
commons). TM5 must raise security and keep it simple, lock a project to its studio folder
to prevent honest mistakes, and later give external users only the parts of a project
they need. Nothing TM4 could do may be lost.

What TM4 got wrong, read from `objects/user.py`, `objects/guard.py`, `objects/commons.py`,
`defaults/users.json` and `ui/dialog/user_dialog.py`:

- Every commons is seeded with Admin, Experienced, Generic and Observer, all with the
  password `1234`, stored as unsalted SHA-1 in a `users.json` that every artist can read.
- Auto-login trusts `sha1(name + stored hash)`, so anyone who can read `users.json` can
  sign in as Admin.
- `Guard.set_user` and `set_permission_level` are public class methods on global state.
- Checks live in some object methods and in UI pre-checks; the publisher has none.
- Every artist must be able to write the commons, so any artist can make themselves Admin
  or plant a plugin.
- One global level (0 to 3) applies to every project and every part of it.
- Names are identities: a new "Bob" inherits the old Bob's works.
- The commons lock is a `uuid1` in an editable JSON, checked after the project opens; a
  machine has one commons and changing it needs a restart.

What TM5 has today: `principal` records only inside a project, identity read from
`getpass` in three different ways (sidecar, CLI, bridge), `AllowAllPolicy` hard-coded in
the bridge and the studio, and `Studio.set` creating a studio at any mistyped path.

## Decision

1. A studio is a record with a permanent random uid and a name. It is created only on
   purpose: `tik studio init --name`, the hub's Create studio here, or the TM4 commons
   import. Pointing at a folder never creates one. Nothing per user is written to the
   studio folder and reading it never writes, so an admin can make it writable only by
   admins with OS permissions.
2. A machine knows several studios. The engine picks the studio for each project, with no
   restart, so a freelancer's Studio X project uses Studio X's folder while their own
   projects use their own.
3. A project is bound to its studio from both sides: a `studio` annotation on the project
   and a `studio_project` acceptance record in the studio. The studio side is the
   authority. A project whose studio this machine does not know opens read-only with a
   Locate studio button that accepts only a folder with the matching uid. This amends
   0011, which promised that an unreachable studio never stops a save.
4. People are `principal` records in the studio store, with UUIDv7 ids that are never
   reused and a `login` annotation listing their OS logins. One engine resolver gives the
   hub, DCCs, CLI, farm and gateway the same person, reading the login from the process
   token rather than environment variables. A login the studio does not know is a named
   newcomer with the role the owner chose, and can ask for access.
5. TM4's levels become editable roles whose presets match TM4 exactly: observer (0),
   artist (1), lead (2), admin (3), plus owner, external and two service roles. The
   capabilities split into create_structure, delete, delete_nonempty, promote, assign,
   manage_settings, manage_access, manage_integrations, create_project and act_for;
   `configure` stays as an alias. Roles are granted at studio, project, subproject, task
   or category scope, and the grants of a bound project live in the studio store.
6. The studio sets the access mode: open, guardrails or enforced. A project may raise it
   but never lower it. `authorize()` runs before every engine operation on every path.
   Authors may clean up their own unpublished work in every mode. The engine keeps one
   live owner, refuses self-edits and escalation, and records `tik studio recover-owner`
   with a banner that stays until another owner acknowledges it.
7. Each setup claims only what it really does, and the hub names it. On a plain share,
   guardrails prevent mistakes, not malice. A studio folder that only admins can write
   really protects people, roles, grants, settings, accepted projects and plugin
   approvals; studio and project plugins load only when their sha256 is approved.
   Passwords and password hashes never go on a share. Optional passwords exist only in
   the gateway's 0600 database, as scrypt with a per-user salt.
8. Promote and Set Live write an attributed annotation before they move the pointer, and
   the pointer becomes a cache that `tik verify` can rebuild. Publish files are made
   read-only after hashing. Every change to people, grants, roles, bindings and settings
   is a write-once record with History, ordered by (actor, seq).
9. TM4's tracker-driven structure lock becomes an engine rule: only the tracker sync
   service may change a structure the tracker owns.
10. `tik studio import-tm4` brings a TM4 commons in: settings, templates, users with
    TM4-exact roles (the four seeded accounts deactivated, no password ever read), and the
    projects it locked, bound and accepted.
11. Phase 2: the gateway serves a whole studio, with sign-in for members and the enforced
    mode. External users get only parts of a project (their grants and assigned tasks,
    with those tasks' inputs) through the gateway or through folder seats that need no
    server. Event logs gain tamper evidence. The server tier with SSO (TM5-66) is the
    only setup that also holds against insiders. Seats stay as 0007 describes, keyed by
    studio uid instead of project.

Local work, TM4's localization, is decision 0014.

The full design is `docs/design/people-access-studios.md`. The roadmap (Draft 3) was
kept outside the repository.

## Consequences

- New records and fields: the studio uid, `studio_project`, studio-scope `principal` and
  `grant` records, and the annotation fields `login`, `email`, `initials`, `aliases`,
  `restricted`, `promoted`, `live_set` and `released`. Records stay write-once and the
  store port gains no update.
- New settings: `access` (mode, newcomer role, member role) and `roles`; the user's
  `general.studio_folder` becomes a list of known studios.
- The sidecar gains `access.whoami` and `access.can`; it refuses the `principal` and
  `policy` parameters of `project.open` outside service and test mode.
- The hub gains a person chip, a studio chip, a People page, an Access tab, actions greyed
  out with the reason and who can grant it, read-only settings for non-admins, and a
  History tab. The DCC panel shows the same chip from the same engine.
  *Amended on 2026-12-22 (TM5-187): there is no DCC panel; the hub attached to the DCC shows
  the chip.*
- Jira: epic TM5-116 (TM5-120 to TM5-126) in Phase 1; TM5-127 to TM5-130 in Phase 2.
  Studio identity and the lock (TM5-121, TM5-122) land before studio and project
  plugins load (TM5-101), because loading needs to know which studio applies.
