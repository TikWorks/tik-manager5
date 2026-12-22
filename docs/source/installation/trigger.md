# Trigger

For riggers who use Trigger, the rigging tool that runs inside Maya.

## Installing and using it

Trigger (`tik.trigger`, the rigging tool, workflow v3) runs inside Maya, so there is no
Trigger to detect: install it by name with `tik dcc install trigger3` (from a checkout,
`make dcc-install trigger3` on Windows, `make dcc-install DCC=trigger3` elsewhere). It
writes the plugins and a `tik_trigger3.mod` into Maya's user modules folder that appends
their folder to `TRIGGER_PLUGIN_PATH`, so Trigger finds them in every Maya after a
restart, with no `Maya.env` edit. Trigger v1 is retired: works made for "trigger" open as
Trigger3 works.

- **Tik Manager** is Trigger's version control provider: Trigger's version control panel
  shows the work, the version and whether a newer one exists; **New Version** saves the
  next work version; **Open** shows the version picker (below).
- **Data streams.** A Trigger file field (weights, shapes, a look) can hold a Tik Manager
  reference instead of a path: **Pick from Tik Manager…** offers the publish's LIVE and
  PROMOTED and its publish versions (a field Capture writes also offers work versions),
  and the field then follows what it names (`tik:<publish_id>?role=weights&via=live`,
  `…&v=7`, or a work version, `tik:<work_id>?role=weights&wv=12`). Every capture
  action's row has **Save New Work…** (a stream: a work, DCC `trigger3`, wherever Tik
  Manager's Save New Work window says: Subproject, Task, Category, Name and Notes,
  starting at the Trigger session's own category, the rig's, with the action's name
  suggested; it never makes a category. The scene is captured into it, or the field's
  local file is brought in with the folder kept beside it), **New Version** (capture into
  the next work version) and **Publish…** (the field's work version). A build reads the file through Tik
  Manager, and fails, naming the field, where Tik Manager cannot find it.
- **Tik Publish**, in Trigger's Finish actions, publishes what Trigger built: the session
  (`source`, the `.tr` alone, the same file a work version is; nothing is copied unless
  the action's *Self-contained copy* is ticked, which keeps its files in `_store` beside
  it), the rig (`rig`, a Maya binary scene) and the **Rig Extras** (`rig_extras`, a
  bundle whose pieces are the guides `.trg`, one Shape Joints `.usda` for each mesh the
  rig declares, `shape_joints_<mesh>`, and the manifest of the files the session reads; add
  `rig_extras` to the Rig category's extracts to publish it). First it checks every
  reference, then publishes each data stream the
  session names as a work version (one element whose role is its kind; an unchanged one
  keeps its publish version), so the published session names publish versions only, each
  pinned (a LIVE or PROMOTED field names the version it resolves to at publish time), and
  every version it reads is an input of the rig's publish version. Nothing is built
  twice, and a failed rig publish leaves no rig publish behind (its data publishes stay:
  they are valid publishes).
- Ingest imports published guides into the session (a `guides` element, or the Rig Extras'
  `guides` piece; stamped, so the inventory lists them) or opens a published session;
  **Open as Built** opens it with every reference pinned to the version the publish read.
- Shape Author's **New from rig joints…** and **Take rig joints…** pick one mesh's Shape
  Joints piece in a rig's Rig Extras and run the **Take Rig Joints** ingestor on it; the
  working file keeps the reference (`piece=shape_joints_<mesh>`), following LIVE when LIVE
  is picked.

## The version picker

Any tool can ask for a version's path without opening it:

```
tik-hub --pick guides --extensions .trg,.tr /projects/demo
```

shows the project tree and the chosen work's LIVE and PROMOTED, publish versions and work
versions (newest first, only those with a file of those extensions; a bundle folder
offers the first fitting file inside; `--published` leaves the work versions out).
**Use** prints the choice as one JSON line (`id`, `kind`, `number`, `role`, `label`,
`path`, `work_id`, `publish_id`, and `via` for LIVE or PROMOTED) and exits 0; **Cancel**
prints nothing and exits 1. From Python, `tik_bridge.picker.pick(root, kind, extensions,
published_only=False)` runs it and returns the dictionary.

## Save New Work for a file the DCC writes

```
tik-hub --new-work trigger3 --category <category id> --name weights /projects/demo
```

shows only the hub's Save New Work window (Subproject, Task, Category, Name, Notes, and
where it would write), starting at that category. **Save** prints the choice as one JSON
line (`category_id`, `name`, `notes`) and exits 0; it writes nothing, and the caller
makes the work (`Engine.create_work_from_file`). **Cancel** prints nothing and exits 1.
It offers the project's own categories only. From Python,
`tik_bridge.picker.ask_new_work(root, dcc, category_id, name)` runs it.

## What the installer writes

Only when named (`tik dcc install trigger3`): the `tik_manager` provider and `tik_publish` action under `plugins` in `%LOCALAPPDATA%\Tik\trigger3` (macOS `~/Library/Application Support/Tik/trigger3`, Linux `~/.local/share/tik/trigger3`); and `tik_trigger3.mod` in Maya's user modules folder, which puts that `plugins` folder on `TRIGGER_PLUGIN_PATH` for every Maya.
