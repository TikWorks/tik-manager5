# Migrating from Tik Manager 4

Tik Manager 5 keeps TM4's terms and folder layout: project, subproject, task, category,
work, work version, publish and publish version mean what they meant in TM4
([schema.md](../developers_guide/schema.md#terminology)). The import is one way and never moves or changes
TM4's files; it adds a `.tik` folder beside them. TM4 keeps working on the same project, and
importing again brings over only what is new.

## The order

1. Turn the TM4 commons into the studio.
2. Import each TM4 project.
3. Approve the studio's plugins.
4. Point every machine at the studio.

```
tik studio import-tm4 \\nas\tik_commons --dry-run
tik studio import-tm4 \\nas\tik_commons --name "Studio X" --login "John Smith=john" --login Adam=adam
tik import-tm4 \\nas\projects\Show --dry-run
tik import-tm4 \\nas\projects\Show
tik studio approve-plugins
tik defaults set --studio \\nas\tik_commons
```

```{image} /images/hub/import-tm4.webp
:alt: The Import TM4 Project window
:width: 480px
```

In the hub: **Settings > Studio > Import a TM4 commons...**, then **Project > Import TM4
Project...** (it previews before it writes). A dry run writes nothing and lists every
problem in plain words: "left out" problems are not imported, "warning" ones are imported
with a note. Try it on a copy first ([testing-on-windows.md](https://github.com/TikWorks/tik-manager5/blob/main/docs/maintaining/testing-on-windows.md#step-9-try-a-tik-manager-4-project-optional)).

## What becomes what

| TM4 | TM5 | How |
|---|---|---|
| Commons folder | Studio folder | `tik studio import-tm4`; the commons folder itself becomes the studio by default (`--into` picks another) |
| `category_definitions.json`, `metadata.json`, `preview_settings.json` | Studio settings `categories`, `metadata`, `preview` | Only values that differ from the defaults; what TM5 has no place for is listed, never guessed |
| Extra structures | Project templates | `templates/tm4_structures.json` in the studio |
| Users and their levels | People and roles | 0 Observer, 1 Artist, 2 Lead, 3 Admin. Passwords are never read |
| TM4's seeded Admin, Experienced, Generic, Observer accounts | Deactivated people | Their records stay theirs |
| Locked commons (`commons_id`) | A project bound to the studio | A locked project imports bound to the studio; an unrestricted one imports as personal |
| Management lock (tracker-driven structure) | Tracker structure lock | Link the tracker (`tik tracker`); the engine then refuses edits to structure the tracker owns unless given a reason |
| Localization | Local work | See below |
| Purgatory | Deleted items | See below |
| LIVE and PROMOTED folders | Live and promoted pointers | See below |
| Validators, extractors, ingestors in `<dcc>/validation`, `extract`, `ingest` | The same plugins, adapted | They load unchanged; see the [developer guide](../developers_guide/tm4_plugins.md) |
| Extensions (Qt menus inside the DCC) | `Extension` plugins in the hub's Tools menu | TM4 extensions are listed as skipped; port each one |
| Photoshop works | The same works | They keep their name and versions, and open as files in Photoshop. Tik Manager 5 has no Photoshop panel, so saving and publishing from inside Photoshop is gone |

## Users become people and roles

Each TM4 user becomes a studio person with a stable id. The dry run proposes a login for
each; confirm or correct it with `--login TM4NAME=LOGIN`, or take them all with
`--accept-proposed-logins`. A person without a login is bound later on
**Settings > Studio > People** (`tik people bind`). Old records written by a TM4 user name
show that person's name.

TM4 checked levels only in its own dialogs. TM5 checks roles in every entry point (hub, DCCs,
`tik`, headless publishes); see the [security model](security_model.md) for what
that guarantees on a plain share. TM5 adds a Supervisor role (a Lead who promotes and sets
live) and an Owner, and grants roles at the studio or at one place in a project
(`tik access grant`).

## Localization becomes local work

TM4's Localization becomes local work (decision 0014,
[design](https://github.com/TikWorks/tik-manager5/blob/main/docs/design/local-work.md)). The switch is still per person
(**Settings > User > Localization**), but the studio and project set a policy that limits it
(**Settings > Project > Localization Policy**).

What changes for artists:

- TM4's Sync moved a file and could leave half a copy. **Send to Studio** copies, checks
  size and SHA-256, and never overwrites a file this machine did not send.
- Teammates see a local version as "on Adam's machine (not sent)" instead of a red sync
  error, and can **Ask to Send**.
- Publishes are extracted locally and recorded only once the whole package reached the
  studio. TM4's Cache Publish Files is still there as an option.
- Purge Local Purgatory becomes **Free Local Space**, which lists everything first and by
  default removes only copies the studio holds.
- `tik local status|send|pull|clean|queue|run|jobs` does the same from the command line.

Import: a TM4 work version or publish version that was localized and never synced is
imported as only on its workstation (`storage: local`). The absolute local path is not
copied into shared records.

## Purgatory becomes deleted items

TM4 moved deleted files into `<project>/.purgatory`. TM5 never moves a file to delete it: a
delete is one `deleted` annotation, written with who, when and why. Nothing on disk
changes, so a delete is atomic and can be undone.

| TM4 | TM5 |
|---|---|
| Delete (moves files to `.purgatory`) | **Delete** (an annotation; files stay) |
| Resurrect | **Restore**; under a deleted parent the hub offers **Restore all** (`tik restore --with-parents`) |
| Purge Project Purgatory | **Project > Purge Deleted Files...** (`tik purge`): lists what is deleted with its files and sizes, then removes them and records what went |

Import: what TM4 deleted arrives deleted. Files TM4 had moved into `.purgatory` stay there;
their hashes are taken from there and the record keeps the purgatory path in `meta.tm4`.

## LIVE folders become pointers

TM4 copied the live publish version's files into a `LIVE` folder. TM5 keeps one immutable
`v<NNN>` package per publish version and a `live` pointer per publish that names one of them.
Set live moves the pointer, forward or back; every publish moves it forward. Promote moves a
second pointer, `promoted`. Both write who, from which machine and why first, and
`tik verify --repair-pointers` rebuilds a pointer from that.

Consumers (Import, Reference, the scene inventory's Update) resolve through the pointer, so
nothing is copied. Programs that only know file paths (a Maya reference, a farm job) still
get `LIVE` and `PROMOTED` folders: the project setting `publish.stable_paths` is
`live_promoted` by default, as TM4's "Active Branches" was (`live` or `none` turn them off).
TM5 rewrites the folder from the versioned package with hard
links (a USD stub for USD files), and copies only when the file system allows nothing else.

TM4 kept these folders for every publish, so an imported project is set to `live_promoted`
whatever the default. Its publishes keep TM4's file names in them
(`USD_<work>.usda`, `ALEMBIC_<work>.abc`: the element type in capitals, then the work name),
so a scene that references a TM4 `LIVE` or `PROMOTED` file keeps working after TM5 publishes
or promotes the next version. Works first published in TM5 use TM5's names (`hero.usd`).

To bring a publish in so it moves with the branch, select the version LIVE or PROMOTED holds
and pick **Follow LIVE** or **Follow PROMOTED** next to Reference / Import.

Import: TM4's live and promoted flags become the `live` and `promoted` pointers.

## Plugins

TM4 validators, extractors and ingestors in the commons (`<dcc>/validation`, `<dcc>/extract`,
`<dcc>/ingest`) load unchanged through the TM4 adapter. Outside access mode `open` they run
only once an admin approved them (`tik studio approve-plugins`). Plugins that import TM4's
`utils` for Maya, Houdini or Blender work too; one that needs another TM4 module says which
([the list](../developers_guide/tm4_plugins.md#tm4s-dcc-helpers)). New plugins are best
written against TM5's plugin API v1 ([developer guide](../developers_guide/plugins.md)).
