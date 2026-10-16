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

## Run the hub

Needs Python 3.11+ with PySide6 (`pip install -e ".[dev]" PySide6 pytest-qt`).

```
python hub/run_hub.py [PROJECT_ROOT] [--focus ID] [--runtime-dir DIR]
pytest -q hub/pytests
```

Without a project the hub reopens the last one, or shows its project picker. On its own it
runs the engine in its own process; started from a DCC, it attaches to that DCC's sidecar
(`--runtime-dir`, see `docs/sidecar-protocol.md`) and shows the DCC's Save, Increment and
Publish buttons. `--smoke PROJECT_ROOT` opens the project and builds the window off screen,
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

TM4 lives at https://github.com/masqu3rad3/tik_manager4 and keeps being maintained.
