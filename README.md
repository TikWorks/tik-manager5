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

Each package carries its own Python and .NET, makes no network calls and works offline. See
`docs/installing.md` (signing, silent installs, `tik dcc`, what goes where).

Teams sharing a project through Dropbox or another sync folder can run a small relay so two
machines never save the same version number (`docs/installing.md`, "Running a relay").
Studios working with freelancers can run a gateway: each freelancer sees only the tasks
assigned to them, and their publishes wait in the studio's inbox until accepted
(`docs/installing.md`, "Running a gateway").

## Layout

| Path | What it is | License |
|---|---|---|
| `src/tik_manager5/` | The engine: records, the file store, save and publish rules. Python 3.11+, no dependencies, never imports Qt. | LGPL-3.0-or-later |
| `bridge/tik_bridge/` | The small panel inside each DCC. Python 3.9 syntax. | LGPL-3.0-or-later |
| `hub/` | The desktop hub (C#, Avalonia): build and edit the structure (create, rename, delete and restore subprojects, tasks and categories), browse their works, work versions and publish versions, open them in the right DCC, see who has what open. Talks to the engine through the sidecar. | Proprietary, see `hub/LICENSE` |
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
Subproject, New Task, Edit and Delete; tick Show deleted to restore.

## Run the hub

Needs the .NET 10 SDK and a Python 3.11+ with the engine installed (`pip install -e .`).

```
dotnet run --project hub/src/Tik.Hub -- [PROJECT_ROOT] [--python PATH]
dotnet test hub/Tik.Hub.sln
```

The hub starts the sidecar (`python -m tik_manager5.sidecar`, see `docs/sidecar-protocol.md`) or
attaches to one that is already running. Python is taken from `--python`, then the hub
settings, then `TIK_PYTHON`, then the Python an installer put beside the hub, then
`python3` / `python`. `--smoke PROJECT_ROOT` opens the project through the sidecar without a
window and exits 0 when that worked; `--version` prints the version. Settings (Python, DCC executables,
recent projects) live in `hub.json`: `%APPDATA%\Tik` on Windows,
`~/Library/Application Support/Tik` on macOS, `~/.config/tik` elsewhere. DCCs not set there
are found through `TIK_MAYA_EXE` (and so on), the usual install folders, then `PATH`. A TM4
project opens once it has been imported with `tik import-tm4`. Set `TIK_HUB_COMMAND` to the
hub command so the DCC panel's "Open hub" starts it on the open work version.

TM4 lives at https://github.com/masqu3rad3/tik_manager4 and keeps being maintained.
