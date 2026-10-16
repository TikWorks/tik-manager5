# Tik Manager 5

A pipeline and project manager for VFX, animation and game studios. It keeps
every save as its own work version, turns each publish version into a package
others can rely on, and never silently overwrites anyone's work. It needs no
server.

This repository is in early development (Phase 1, Foundation).

It uses Tik Manager 4's terms and folder layout: a project holds subprojects
and tasks, a task holds categories, a category holds works, a work has work
versions and one publish, and a publish has publish versions. See
`docs/schema.md`.

## Install

Download the installer for your computer from a release or from the latest run of the
**Package** workflow (Actions tab > Package > Artifacts), then:

- **Windows:** run `TikManager5-<version>-win-x64-setup.exe`, click **Install**, then
  **Finish**. No admin rights; it also installs the Tik Manager menu into the Maya, Houdini,
  Nuke and Blender it finds and opens the hub.
- **macOS:** open the `.dmg`, drag TikManager to Applications, double-click
  **Install into DCCs.command**.
- **Linux:** unpack the `.tar.gz` and run `install.sh`.

Each package carries its own Python with PySide6, makes no network calls and works offline. See
`docs/installing.md` (signing, silent installs, `tik dcc`, what goes where).

Teams sharing a project through Dropbox or another sync folder can run a small relay so two
machines never save the same version number (`docs/installing.md`, "Running a relay").
Studios working with freelancers can run a gateway: each freelancer sees only the tasks
assigned to them, and their publishes wait in the studio's inbox until accepted
(`docs/installing.md`, "Running a gateway").

## Layout

| Path | What it is | License |
|---|---|---|
| `src/tik_manager5/` | The engine: records, the file store, save and publish rules. Python 3.9+, no dependencies, never imports Qt. | LGPL-3.0-or-later |
| `bridge/tik_bridge/` | The small panel inside each DCC. Python 3.9 syntax. | LGPL-3.0-or-later |
| `hub/` | The desktop hub (PySide6, Python 3.11+): build and edit the structure (create, rename, delete and restore subprojects, tasks and categories), browse their works, work versions and publish versions, open them in the right DCC, see who has what open. Runs the engine in its own process, or drives a DCC through that DCC's sidecar. | Proprietary, see `hub/LICENSE` |
| `relay/` | The relay: hands out version numbers from one place for sync-folder teams (decision 0004). | Proprietary, see `relay/LICENSE` |
| `gateway/` | The gateway: serves a project to external seats (freelancers), every request authorized and audited, their publishes into the studio's inbox (decision 0007). | Proprietary, see `gateway/LICENSE` |
| `packaging/` | Builds the Windows installer, the macOS dmg and the Linux tarball (`.github/workflows/package.yml`), and smoke-tests an installed copy. | |
| `tests/` | Unit, contract and concurrency tests. | |
| `docs/decisions/` | Architecture decisions. | |

## Develop

```
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

## Try it on Windows

Step-by-step guide from a clean machine: `docs/testing-on-windows.md` (the installer first,
the source checkout second).

## Set up the DCCs

```
tik dcc list                  # Maya, Houdini, Nuke, Blender found; their Python; installed?
tik dcc install --all         # add the Tik Manager menu to each (--uninstall removes it)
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

## Run the hub

Needs Python 3.11+ with PySide6 (`pip install -e ".[dev]" PySide6 pytest-qt`).

```
python hub/run_hub.py [PROJECT_ROOT] [--focus ID] [--runtime-dir DIR]
pytest -q hub/pytests
```

Without a project the hub reopens the last one, or shows its project picker. On its own it
runs the engine in its own process; started from a DCC, it attaches to that DCC's sidecar
(`--runtime-dir`, see `docs/sidecar-protocol.md`) and shows the DCC's Save, Increment and
Publish buttons. **Launch** starts a DCC for the selected task (the task's right-click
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

TM4 lives at https://github.com/masqu3rad3/tik_manager4 and keeps being maintained.
