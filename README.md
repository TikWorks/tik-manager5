# Tik Manager 5

A pipeline and project manager for VFX, animation and game studios. It keeps
every save as its own work version, turns each publish version into a package
others can rely on, and never silently overwrites anyone's work. It needs no
server.

Tik Manager 5 is in alpha. It is free software under the GNU LGPL v3 or
later (`COPYING.LESSER`, with `COPYING`).

It uses Tik Manager 4's terms and folder layout: a project holds subprojects
and tasks, a task holds categories, a category holds works, a work has work
versions and one publish, and a publish has publish versions. See
`docs/source/developers_guide/schema.md`.

## Install

Download the installer for your computer from the
[releases page](https://github.com/TikWorks/tik-manager5/releases), then:

- **Windows:** run `TikManager5-<version>-win-x64-setup.exe`, click **Install**, then
  **Finish**. No admin rights; it also installs the Tik Manager menu into the Maya, Houdini,
  Nuke and Blender it finds and opens the hub.
- **macOS:** open the `.dmg`, drag TikManager to Applications, double-click
  **Install into DCCs.command**.
- **Linux:** install the `.deb` (Debian, Ubuntu and their relatives), or unpack the
  `.tar.gz` and run `install.sh` (any distribution, no root).

Each package carries its own Python with PySide6, makes no network calls and works offline. See
[Install](docs/source/installation.md), and [Installing for a whole studio](docs/source/studio_guide/deploy.md)
(silent installs, `tik dcc`, what goes where).

Teams sharing a project through Dropbox or another sync folder can run a small relay so two
machines never save the same version number ([The relay](docs/source/studio_guide/relay.md)).
A studio folder holds what every project shares, people included: each OS login is bound to
one person, so the hub, `tik` and every DCC write the same name, and TM4's roles (Observer,
Artist, Lead, Admin, Owner) can be given studio-wide or on one sequence (`tik access`;
[Setting up a studio](docs/source/studio_guide.md)). Studio plugins run only once an admin approved
them, published files are read-only, and every record keeps its History. A TM4 commons
becomes a studio with `tik studio import-tm4` (people, levels as roles, settings), and its
TM4 projects then import bound to it.
Studios working with freelancers can run a gateway: each freelancer sees only the tasks
assigned to them, and their publishes wait in the studio's inbox until accepted
([The gateway](docs/source/studio_guide/gateway.md)).

## Documentation

The documentation is at [tikmanager.readthedocs.io](https://tikmanager.readthedocs.io). It is the Sphinx
site in `docs/source/`: overview, installation, getting started, user
guide, studio guide, FAQ and developers guide, with the Python API written from the source on every
build. `make docs` builds it here, the same way as Read the Docs (`.readthedocs.yaml`)
([This documentation](docs/maintaining/documentation.md)).

![The Tik Manager hub](docs/source/images/hub/overview.webp)

## Layout

| Path | What it is | License |
|---|---|---|
| `src/tik_manager5/` | The engine: records, the file store, save and publish rules. Python 3.9+, no dependencies, never imports Qt. | LGPL-3.0-or-later |
| `bridge/tik_bridge/` | What runs inside each DCC: its menu, its scene handler and the sidecar the hub attaches to. Python 3.9 syntax. | LGPL-3.0-or-later |
| `hub/` | The desktop hub (PySide6, Python 3.11+): build and edit the structure (create, rename, delete and restore subprojects, tasks and categories), browse their works, work versions and publish versions, open them in the right DCC, see who has what open. Runs the engine in its own process, or drives a DCC through that DCC's sidecar. | LGPL-3.0-or-later |
| `relay/` | The relay: hands out version numbers from one place for sync-folder teams (decision 0004). | LGPL-3.0-or-later |
| `gateway/` | The gateway: serves a project to external seats (freelancers), every request authorized and audited, their publishes into the studio's inbox (decision 0007). | LGPL-3.0-or-later |
| `packaging/` | Builds the Windows installer, the macOS dmg and the Linux tarball (`.github/workflows/package.yml`), and smoke-tests an installed copy. | |
| `tests/` | Unit, contract and concurrency tests. | |
| `docs/decisions/` | Architecture decisions. | |

## Develop

```
make dev          # .venv with the engine, dev tools, PySide6 and pytest-qt, then the DCCs
make check        # ruff and every test
make tests --unit # or --integration, --hub (make tests-unit with GNU make)
make hub          # the hub from this checkout
make installer    # the installer for this computer, into build/installers
```

`make.bat` on Windows, `make` elsewhere; `make help` lists every job
(`docs/maintaining/packaging.md`). Beta testers start at `docs/source/getting_started.md`.

## Try it on Windows

Step-by-step guide from a clean machine: `docs/maintaining/testing-on-windows.md` (the installer first,
the source checkout second).

## Set up the DCCs

```
tik dcc list                  # Maya, Houdini, Nuke, Blender found; their Python; installed?
tik dcc install --pick        # choose which get the Tik Manager menu (--all for every one,
                              # --uninstall removes it)
```

## Set up a project

```
tik init C:\Projects\MyShow --name "My Show"
tik create subproject C:\Projects\MyShow Assets/Hero --type asset
tik create task C:\Projects\MyShow Assets/Hero/model --categories Model,Rig
tik create category C:\Projects\MyShow Assets/Hero/model LookDev
tik rename C:\Projects\MyShow Assets/Hero Heroine     # the label only; folders keep their names
tik delete C:\Projects\MyShow Assets/Heroine          # hides it; nothing on disk is deleted
tik restore C:\Projects\MyShow Assets/Heroine
```

Or do all of it in the hub: right-click the tree (or use the buttons above it) for New
Subproject, New Task, Edit and Delete; tick Show deleted to restore. Ctrl or Shift picks
several subprojects: their works are listed together, and + Task makes one task in each of
them (nothing is made when any of them refuses). With nothing picked, + Task makes a task
at the project's root. Tick Everything below to list the works of every task under a
subproject. Each pane has a filter, and the works have Mine, Assigned to me and This DCC
chips and a sort menu, remembered per project.

The dialogs check names as you type, Save New Work picks the subproject, task and category
and shows the folder and file it will write before anything is claimed, and the hub's
project picker can make an existing folder a project in place. `tik init` refuses a drive
root, your home folder or a folder inside another project unless you pass `--force`.
Setting `publish.notes_required` to `publish` or `always` makes notes compulsory.
Every tree node, work and version has Open folder and a Copy menu (folder, file, id,
`tik://` link); `tik path ROOT Assets/Hero/model` prints the same folder, and a renamed
record still gives its real one.
A version's **Info** shows every field of its record, its history and what it links to
(Copy as JSON for support), and **Continue from This Version** saves an old work version
as the next one.
Subprojects and tasks move (Move to..., or drag them; files stay where they are) and
duplicate (structure and metadata, no works), and a task's categories reorder by drag or
Move Up / Move Down (`tik move`, `tik duplicate`).
The hub remembers its window (fitted to the screens there are now), panes, View toggles
(header, DCC bar, compact) and, per project id, its expanded nodes and tree toggles. F1
lists the keyboard shortcuts and Ctrl+K every command. A first start shows a skippable
setup card for the projects folder, the studio folder and how people are known.

## Publish headless

`tik publish WORK_VERSION [--workflow NAME] [--notes TEXT] [--ignore PLUGIN=REASON]
[--skip EXTRACT] [--python PATH] [--dry-run] [--json]` publishes a work version without
opening its DCC: the scene opens in `mayapy`, `hython`, `Nuke -t` or `blender -b` and the
category's (or the named) workflow runs with the same validators, extracts, gates and save
and publish hooks as the Publish button. `WORK_VERSION` is a work version id, a work id
(its latest) or the scene file. The batch interpreter is `--python`, else
`TIK_MAYA_BATCH` (and so on), else the one beside the installed DCC. Exit code 0 means
published, 1 that a check, extract or hook stopped it, 2 that it could not start. The
same publish is `tik_manager5.headless.publish_headless(engine, work_version_id)` in
Python and `publish_versions.headless` on the sidecar; `tik_manager5.workflows.farm.
SubprocessHost` runs a workflow's package steps in another process (the farm seam).

## Write plugins

Validators, extractors, ingestors and save and publish hooks are Python files in the
studio's, the project's or your plugin folder. `tik plugins new validator --dcc maya`
writes a commented template, `tik plugins test NAME SCENE` runs one on a scene headless,
`tik plugins list` (and the hub's Projects > Plugins...) shows every plugin with its scope,
version, DCCs and load errors. See `docs/source/developers_guide/plugins.md`, with a worked example of each kind.

## Run the hub

Needs Python 3.11+ with PySide6 (`pip install -e ".[dev]" PySide6 pytest-qt`).

```
python hub/run_hub.py [PROJECT_ROOT] [--focus ID] [--runtime-dir DIR]
pytest -q hub/pytests
```

Without a project the hub reopens the last one, or shows its project picker. On its own it
runs the engine in its own process; started from a DCC, it attaches to that DCC's sidecar
(`--runtime-dir`, see `docs/source/developers_guide/sidecar_protocol.md`) and shows the DCC's Save, Increment and
Publish buttons, and a Tools menu of the DCC's extensions (Apply Project Settings, Set FPS,
Set Frame Range, Reload, and the studio's own `extension` plugins). Settings forms come
from one schema (`tik_manager5.core.forms`): ranges, decimals, placeholders, list and object
editors, and fields that only show when they apply; the mouse wheel never changes a field
you have not clicked. The studio gives everyone its projects root, bookmarked projects and
viewers (Settings > Studio > Projects and Viewers), read live under each person's own;
`tik defaults set --studio PATH` (the installers' `/STUDIO=` and `--studio`) gives a new
workstation its studio. Publish buttons. **Launch** starts a DCC for the selected task (the task's right-click
menu has it too) through the project's launch profiles (Settings > Launch Profiles, at
project or studio scope: the DCC, the version it must be, environment, extra paths and
arguments); the DCC attaches to the hub on its own, and Open uses the DCC's profile. The
profile's version is the one the scene checks compare against, unless the metadata pins
another (TM5-174). Under the search, one row of chips shows the project (its path to
copy), the studio, the tracker, the version-number relay and who you are, each in words
and opening what it describes; works say whether they were ever published, and versions
say "not latest" when someone has an older one open and "2 inputs behind" when their
inputs moved on. Each colour means one thing in every pane (Help > Colours and Badges;
TM5-173). `--smoke PROJECT_ROOT` opens the project and builds the window off screen,
then exits 0 when that worked; `--version` prints the version. Settings (DCC executables,
recent projects, projects root, bookmarks) live in `hub.json`: `%APPDATA%\Tik` on Windows,
`~/Library/Application Support/Tik` on macOS, `~/.config/tik` elsewhere. DCCs not set there
are found through `TIK_MAYA_EXE` (and so on), the usual install folders, then `PATH`. A TM4
project opens once it has been imported with `tik import-tm4`. A DCC's "Open hub" runs the
hub with `TIK_HUB_PYTHON`, else the Python an installer put beside it, else the DCC's own
Python when it has 3.11+ and PySide6; `TIK_HUB_COMMAND` replaces the whole command.

Help (TM5-162) has Documentation, Report a Problem (copies the diagnostics and opens a
prefilled issue, or the studio's own desk), Copy Diagnostics, Save Diagnostics (a zip with
the logs, settings with secrets redacted and a `tik verify` summary), Show Log Folder,
Check for Updates and About. Each process logs to its own rotating `<kind>.jsonl` beside
the local cache (`%LOCALAPPDATA%\Tik\logs` on Windows; `TIK_LOG_DIR` overrides it) at the
`general.log_level` setting. The update check is off by default and makes no network
call until it is turned on (Settings > Updates); a studio can name its own feed, a
channel and the one version it approves, and an installer is only offered when its
SHA-256 matches.

Local work (TM4's Localization, decision 0014): with the project's Localization Policy
allowing it, an artist turns on Settings > User > Localization and works in a Local Cache
Folder on their own disk; only what is needed is sent to the project folder.
`tik local status PROJECT_ROOT` shows what is in effect and where each value comes from;
`tik local send PROJECT_ROOT --all` sends every version saved on this machine, verified.
Publishes are extracted locally and recorded only once the whole package is at the studio.
`tik local pull PROJECT_ROOT ID...` makes versions available on this machine and
`tik local clean PROJECT_ROOT` lists what Free Local Space would remove (`--apply` removes it).
Sends and pulls can go through a per-machine transfer queue that survives closing the DCC:
`tik local queue PROJECT_ROOT --unsent`, `tik local run PROJECT_ROOT`, `tik local jobs PROJECT_ROOT`.

TM4 lives at https://github.com/masqu3rad3/tik_manager4 and keeps being maintained.

## License

Tik Manager 5 is free software: you can redistribute it and/or modify it under the terms
of the GNU Lesser General Public License, version 3 or later (`COPYING.LESSER`, `COPYING`).

## Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io), certificate by
[SignPath Foundation](https://signpath.org). It covers the Windows installer; releases so far
are not signed yet. Team, roles and what is signed:
[docs/code-signing-policy.md](docs/code-signing-policy.md).

## Privacy

Tik Manager 5 sends no telemetry and contacts only the servers you set up
([docs/privacy.md](docs/privacy.md)). Security reports: [SECURITY.md](SECURITY.md).
