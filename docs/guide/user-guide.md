# User guide

What to do in Tik Manager 5, by role. Each task names the hub's menu and the `tik` command
that does the same; every command and its options are in the
[command reference](../reference/cli.md). Installing is in [installing.md](../installing.md);
a click-by-click walk-through on Windows is [testing-on-windows.md](../testing-on-windows.md).

Tik Manager 5 uses Tik Manager 4's terms: a **project** holds **subprojects** and **tasks**,
a task holds **categories**, a category holds **works**, a work has **work versions** and one
**publish**, and a publish has **publish versions** ([schema.md](../schema.md)).

The roles are TM4's levels (Observer, Artist, Lead, Admin) plus Supervisor (a Lead who
promotes) and Owner (an Admin who makes admins and owners). Whether a role is checked
depends on the access mode (see [Security model](security-model.md)). The hub greys out
what you may not do and says whose role it needs.

## Artist

### Find your work

- Start the hub. It reopens the last project, or shows its project picker
  (**Projects > Set Project...**).
- Pick a task in the tree; its works are listed by category. The works pane has the
  **Mine**, **Assigned to me** and **This DCC** chips, a filter and a sort menu.
- **Everything below** on a subproject lists the works of every task under it.
- **My tasks** above the tree lists the tasks you are assigned to, by status. A task row
  shows its people's initials and its status: a ring (not started), a dot (in progress), a
  diamond (review), a tick (done).
- On a task you are assigned to, move its status along from the bar above its works or
  the task's right-click **Status** menu. Only a Lead marks it done.
- F1 lists the keyboard shortcuts, Ctrl+K every command.

### Start a DCC

- Select a task and click **Launch** (or right-click the task). The DCC starts through the
  project's launch profile and attaches to the hub by itself.
- Or open the DCC yourself: the Tik Manager menu is there once `tik dcc install` ran
  (the Windows installer runs it for you).

### Save

In the DCC's Tik Manager panel:

- **Save New Work** starts a work in a category from the open scene.
- **Increment Version** saves the next work version. Every save is its own work version;
  nothing is overwritten.
- **Save** saves over the open work version when the engine allows it, and increments
  when it must.

In the hub, a work version's right-click menu has **Continue from This Version** (save an
old work version as the next one), **Info...** (every field, its history and links) and
**History...**.

### Publish

- In the DCC, click **Publish Scene**. The category's validators run first; a failure you
  may ignore needs a reason, which is recorded on the publish version.
- Without opening the DCC: `tik publish WORK_VERSION`. It runs the same validators,
  extractors and hooks in the DCC's batch interpreter (`mayapy`, `hython`, `Nuke -t`,
  `blender -b`). Exit code 0 means published.
- Published files are read-only. A publish version is never changed after it is written.

### Load what others published

- In the hub, right-click a publish version and choose **Import** or **Reference** to bring
  it into the attached DCC, or **Work from Publish...** to start a work from it.
- **Scene Inventory** (on the DCC bar) lists what the scene uses, with **Update** when a
  newer live publish version exists and **Update All**. The hub says "2 inputs behind" on a version whose inputs moved on.
- Tik Manager records everything you bring in through it, in any application or none:
  Import, Reference, Work from Publish, a work version brought in, a file copied in from a
  publish. The next work version and its publish list it even if the scene loses track
  of it (nodes merged, flattened or renamed). Such an input reads **not found in scene**
  in the details and the Scene Inventory; it is kept until you **Remove** it there.
- **Dependencies...** in the details shows what a version uses, who uses it and, under
  **All dependencies**, every version it reaches with their files; **Copy file list**
  copies every file path it needs. `tik deps closure PROJECT ID --files` prints the same.
  **Make Available Locally with Dependencies** copies a version and all it depends on.
- Files you bring into a scene outside Tik Manager (a texture dragged in, a reference
  made by hand to a file that is no publish) are yours to track.

### Work on your own disk (local work)

When the project's Localization Policy allows it (TM4's Localization):

- Turn on **Settings > User > Localization**. Saves go to your Local Cache Folder.
- **Send to Studio** in the panel, or `tik local send PROJECT --all`, copies them to the
  project folder, verified. `tik local status PROJECT` says what is in effect and why.
- **Make Available Locally** on a work copies it to your disk; **Free Local Space**
  lists what it would remove before it removes anything.

See [Migrating from TM4](migrating-from-tm4.md#localization-becomes-local-work) for what
changed from TM4.

### When something goes wrong

- **Help > Copy Diagnostics** or **Save Diagnostics...** for your TD.
- **Help > Report a Problem...** copies the diagnostics and opens the studio's desk.
- `tik verify PROJECT` checks every record, publish version, pointer and claim.

## Lead

### Build the structure

- Right-click the tree, or use the buttons above it: **New Subproject**, **New Task**,
  **Edit**, **Delete**. Ctrl or Shift picks several subprojects; **+ Task** makes one task
  in each.
- From the command line: `tik create subproject|task|category`, `tik rename`,
  `tik move`, `tik duplicate`.
- A rename changes the label only; folders keep their names.

### Assign people and track status

- Pick a task: the bar above its works has its status and a chip per person. **+** opens
  the people picker (tick to assign, untick to take off); **×** on a chip takes that person
  off.
- Right-click one or several tasks: **Assign to Me**, **Assign People...**, **Status**.
- The people are the studio's people; a project without a studio lists the logins that
  worked in it. A project a production tracker drives shows assignments and status read
  only ("Managed by Kitsu").

### Delete, restore, omit

- **Delete** hides a subproject, task, category, work or version. Nothing on disk moves.
  Tick **Show deleted** to see and restore it (`tik delete`, `tik restore`).
- **Omit** hides a task, a work or a work's publish from everyday lists without deleting
  it (TM4's soft hide); **Revive** brings it back (`tik omit`, `tik revive`).
- An artist may delete their own unpublished work, a Lead empty structure; anyone's work
  and published work need an Admin.

### Choose the live publish version

- **Set live** points the publish at any of its publish versions; consumers resolve
  through it. **Promote** marks TM4's promoted publish version. Both record who, from which
  machine and why, and need the Supervisor role or higher.
- Programs that need a fixed path get `LIVE` and `PROMOTED` folders next to the `v<NNN>`
  packages. That is the default (`publish.stable_paths` = `live_promoted`, as TM4's
  "Active Branches"); Settings > Project > Publish > Stable paths turns PROMOTED or both off. A USD file there is a small stub that
  sublayers the versioned file; other files are hard links.
- To have a scene pick up each new live or promoted version by itself, select the version
  LIVE or PROMOTED holds and choose **Follow LIVE** or **Follow PROMOTED** next to Reference
  / Import. The scene then reads the stable path. A plain Reference stays pinned to its
  version until you update it.

### Metadata, workflows and trackers

- **Projects > Project Metadata...** sets fps, resolution, frame range and the rest, per
  project, subproject or task (`tik metadata`).
- Pick which publish workflow a project, subproject, task or category uses:
  `tik workflow select PROJECT NAME --path Shots/SQ010`; `tik workflow which` says which
  one a category uses.
- **Projects > Production Tracker...** links Kitsu, ftrack or Flow
  (`tik tracker`; [installing.md](../installing.md#linking-a-production-tracker)).

### Freelancers

When the studio runs a gateway, invite a freelancer to their tasks, then check what they
send in the inbox: `tik inbox list|validate|accept|reject`
([installing.md](../installing.md#running-a-gateway); step by step for the studio and the
freelancer in [Relay and gateway](relay-and-gateway.md)).

## Admin

### Make the studio

- `tik studio init FOLDER --name "Studio X"`, or **Settings > Studio > Create studio here**.
  The studio folder is TM4's commons. Point each machine at it in
  **Settings > User > General > Studio folder** or with `tik defaults set --studio FOLDER`.
- New projects are bound to the studio. A machine that does not know the studio opens its
  projects read-only until someone clicks **Locate studio...** (`tik studio locate`).

### People and roles

- `tik people add NAME --login LOGIN`, `tik people bind`, `tik people deactivate`, or
  **Settings > Studio > People**. Each OS login is bound to one person.
- `tik access grant PERSON ROLE [--project ROOT --at PATH]` gives a role at the studio or
  at one place in a project. `tik access preview --mode enforced` says who would lose
  what before you change anything. `tik access can ACTION` explains a refusal.
- If every owner left: `tik studio recover-owner`, recorded with a banner.

### Protect the studio folder

- `tik access acl-plan` prints the file permissions that let only admins write the studio
  folder (it changes nothing).
- Then, logged in as an artist, `tik studio check` says **Protected** only when it proves
  that artist cannot write there.
- Approve plugin files after adding or changing one: `tik studio approve-plugins`, or
  **Settings > Studio > Plugin approval**. Unapproved studio and project plugins do not run.

### Settings, plugins and templates

- **Settings** has User, Project and Studio pages; a studio value is the default every
  project and person reads.
- **Projects > Plugins...** (or `tik plugins list`) shows every plugin, its scope and
  version, and what did not load and why.
- **Projects > Save as Template...** and `tik templates` keep project structures.

### Free disk space

**Projects > Purge Deleted Files...** (`tik purge PROJECT --dry-run`, then without
`--dry-run`) lists what is deleted with its files and sizes, then removes them. Purged
records cannot be restored. It needs the Admin role or higher.

**Delete Permanently...** in a work's or version's right-click menu (turn on Show deleted
for a deleted one), or `tik delete-permanently PROJECT <path, id or tik:// link>`, does the
same for one record at once. A work or folder deleted permanently leaves the tree, even
with Show deleted, and its name is free: a new work of the same name starts again at v001.

### Coming from Tik Manager 4

See [Migrating from TM4](migrating-from-tm4.md).
