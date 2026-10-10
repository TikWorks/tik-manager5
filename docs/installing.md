# Installing Tik Manager 5

Tik Manager 5 installs without admin rights and without a network connection, so it also
works in locked-down studios. Each package carries its own Python, the engine, the DCC
integration and the hub. You do not need to install Python or .NET first.

## Where to get it

- **A release:** open https://github.com/masqu3rad3/tik-manager5/releases and download the
  file for your computer (listed below). Each one comes with a `.sha256` file holding its
  checksum.
- **The latest build:** open the repository's **Actions** tab, choose the **Package**
  workflow, open the newest green run and download one of the files under **Artifacts**
  (GitHub asks you to sign in). The ZIP you get holds the installer.

| Computer | File |
|---|---|
| Windows 10 or 11, 64-bit | `TikManager5-<version>-win-x64-setup.exe` |
| Mac with Apple silicon (M1 or newer) | `TikManager5-<version>-osx-arm64.dmg` |
| Mac with an Intel processor | `TikManager5-<version>-osx-x64.dmg` |
| Linux, 64-bit (x86-64) | `tik-manager5-<version>-linux-x64.tar.gz` |

## Windows: two clicks

1. Double-click `TikManager5-<version>-win-x64-setup.exe` and click **Install**.
2. Click **Finish**. Two boxes are ticked on that page:
   - **Install Tik Manager into detected DCCs** adds the Tik Manager menu to every Maya,
     Houdini, Nuke and Blender on the computer;
   - **Open Tik Manager Hub** starts the hub.

Start Maya (or another DCC), choose **Tik Manager > Panel** and click **Save New Work**:
that is your first save. Start the hub later from the Start menu: **Tik Manager Hub**.

Good to know:

- It installs for you only, in `%LOCALAPPDATA%\Programs\TikManager5`. No admin password is
  asked. An administrator can install for everyone with `/ALLUSERS`.
- `tik` works in any **new** Command Prompt or PowerShell window (the installer adds it to
  your PATH).
- If the build is not signed, Windows SmartScreen says "Windows protected your PC". Click
  **More info**, then **Run anyway**. The workflow's summary page says whether a build is
  signed.
- Silent install for deployment tools:
  `TikManager5-<version>-win-x64-setup.exe /VERYSILENT /SUPPRESSMSGBOXES /CURRENTUSER`
  (add `/NODCC` to leave the DCCs alone, `/ALLUSERS` instead of `/CURRENTUSER` for every
  user).
- To remove it: **Settings > Apps > Installed apps > Tik Manager 5 > Uninstall**. That also
  takes the Tik Manager menu out of your DCCs.

## macOS

1. Double-click the `.dmg` and drag **TikManager** onto **Applications**.
2. In the same window, double-click **Install into DCCs.command**. It adds the Tik Manager
   menu to your DCCs and puts `tik` in `~/.local/bin`.

Start **TikManager** from Applications. If the build is not notarized, macOS refuses the
first start: right-click TikManager in Applications, choose **Open**, then **Open** again
(or allow it in **System Settings > Privacy & Security**). The same goes for
**Install into DCCs.command**.

## Linux

```
tar -xzf tik-manager5-<version>-linux-x64.tar.gz
tik-manager5-<version>-linux-x64/install.sh
```

It installs to `~/.local/share/tik-manager5`, adds `tik` and `tik-hub` to `~/.local/bin`, adds
**Tik Manager Hub** to your applications menu and installs into the DCCs it finds
(`--no-dcc` skips that). `install.sh --uninstall` removes all of it.

## The DCCs

`tik dcc list` shows what was found: each DCC's version, the Python it embeds and whether that
Python can run Tik Manager (3.11 or newer: Maya 2025+, Houdini 20.5+, Nuke 16+, Blender 4.1+),
and whether the integration is installed.

```
tik dcc list
tik dcc install --all          # every DCC found (the installers run this)
tik dcc install maya nuke      # only these
tik dcc install --all --uninstall
```

It looks in the usual install folders (`C:\Program Files\Autodesk\Maya2025`,
`/Applications/Houdini/...`, `/opt/hfs20.5...`, `/usr/autodesk/maya2025`, and so on), in the
Windows registry and on `PATH`. A DCC installed elsewhere is found through `TIK_MAYA_EXE`,
`TIK_HOUDINI_EXE`, `TIK_NUKE_EXE` or `TIK_BLENDER_EXE` (the hub reads the same variables).
What it writes, all in your own user folders:

| DCC | File |
|---|---|
| Maya | `tik_bridge.mod` in `Documents\maya\modules` (macOS `~/Library/Preferences/Autodesk/maya/modules`, Linux `~/maya/modules`) |
| Houdini | `packages/tik_bridge.json` in each version's user folder (`houdini20.5`) |
| Nuke | a marked block in `~/.nuke/init.py` and `menu.py`; the rest of those files is left alone |
| Blender | the `tik_manager5` add-on in each version's `scripts/addons`, plus `scripts/startup/tik_manager5_enable.py`, which enables it |

Restart the DCC afterwards.

## Running a relay

Only needed when your team shares a project through Dropbox, Google Drive, OneDrive or
another sync folder. On a sync folder, two people can save at the same moment and both get
`v006`; the relay stops that. It is a small program that hands out version numbers from one
place. It never sees or stores your files, only numbers.

**1. Start it** on a computer that stays on and that everyone can reach (a NAS, a small
server, or one always-on workstation). The relay is a separate program in the `relay`
folder of the Tik Manager 5 source code; it needs Tik Manager 5 installed on that computer
too. From the source folder:

```
python relay\run_relay.py serve --db D:\relay\relay.sqlite3 --host 0.0.0.0 --port 8765
```

Leave it running. Without `--host` it only answers on that computer itself, which is
handy for trying it out. Keep the `.sqlite3` file: it remembers the numbers. If the relay
is reachable over the internet, put it behind HTTPS (any reverse proxy can do that).

**2. Add your project** on the same computer. Give it the project folder (or its id from
`tik info`):

```
python relay\run_relay.py add-project D:\Dropbox\MyShow --db D:\relay\relay.sqlite3
```

It prints the project's **secret**, a long password. Send it to your team privately (not
inside the project folder).

**3. Point the project at the relay**, once, on your own machine:

```
tik relay use D:\Dropbox\MyShow --url http://relay-pc:8765 --secret <the secret>
```

**4. Each teammate** saves the secret on their machine once the project folder has synced:

```
tik relay use D:\Dropbox\MyShow --secret <the secret>
```

From then on every save and publish gets its number from the relay. The hub's status bar
shows **Relay connected** (green) or **Relay unreachable** (red). `tik relay status <folder>`
says the same in a terminal.

**If the relay is down**, saving a new version stops with a message saying so, rather than
risk two `v006` files. Start the relay again and save again. If it will stay down and work
must go on, turn on offline mode on your machine, and turn it off when the relay is back:

```
tik relay offline D:\Dropbox\MyShow on
tik relay offline D:\Dropbox\MyShow off
```

While offline mode is on, two people can get the same number again; `tik verify` lists any
duplicate. To stop using the relay for the whole team: `tik relay disable <folder>`.

## Linking a production tracker

Kitsu, ftrack and Flow Production Tracking (formerly ShotGrid) need nothing installed: Tik
Manager talks to them over the web. In the hub, open **Project Settings**, pick the tracker
under **PRODUCTION TRACKER**, and log in:

| tracker | address | login | secret |
|---|---|---|---|
| Kitsu | `https://kitsu.mystudio.com` | your Kitsu email | your password (or a bot token from the CLI) |
| ftrack | `https://mystudio.ftrackapp.com` | your ftrack user name | your API key (ftrack: My Account > Security settings) |
| Flow | `https://mystudio.shotgrid.autodesk.com` | a script name | that script's key (a Flow admin makes it under Admin > Scripts) |

The login is saved for you only, in `trackers.json` in your user's settings folder, never in
the project. Render farms and launchers can set environment variables instead:
`TIK_KITSU_LOGIN`/`TIK_KITSU_PASSWORD` (or `TIK_KITSU_TOKEN`),
`TIK_FTRACK_API_USER`/`TIK_FTRACK_API_KEY`, `TIK_FLOW_SCRIPT_NAME`/`TIK_FLOW_SCRIPT_KEY`.
The same works from a terminal, for example:

```
tik tracker login --tracker ftrack --url https://mystudio.ftrackapp.com --login arda
tik tracker link D:\Projects\MyShow --tracker ftrack --url https://mystudio.ftrackapp.com --project "My Show"
tik tracker sync D:\Projects\MyShow --dry-run
```

The ftrack and Flow connections have been tested against stand-in servers only so far; try
them on a test project first (`docs/decisions/0008-ftrack-and-flow.md`).

## Check a project after a restore

```
tik verify D:\Projects\MyShow
```

It checks every record, publish version, pointer and claim and exits with status 1 when
something is wrong (see `tik verify --help`).

## What is inside

| Folder | What |
|---|---|
| `python/` | CPython 3.13 from [python-build-standalone](https://github.com/astral-sh/python-build-standalone), the same build on all three systems, pinned by SHA-256 in `packaging/python-pins.json` |
| `src/` | the engine (`tik`), unpacked from its wheel |
| `bridge/` | the DCC integration (`tik_bridge`) |
| `hub/` | the hub, self-contained (.NET included) |
| `bin/` | `tik` (and `tik-hub` on macOS and Linux) |
| `wheels/` | the engine wheel, for installing into another Python 3.11+ with pip |

On macOS the hub is `TikManager.app/Contents/MacOS` and the rest is in
`TikManager.app/Contents/Resources/tik`.

Why python-build-standalone rather than python.org's Windows "embeddable" zip: its builds
carry published SHA-256 checksums we pin (python.org's downloads page lists none in a form a
build can check), it is a complete Python (venv, pip and the full standard library), and it
is the same build on Windows, macOS and Linux. On macOS it means Tik Manager does not depend
on the system or Homebrew Python.

## For developers

Building the packages: `.github/workflows/package.yml` runs `packaging/build.py` (see its
docstring) on GitHub's Windows, macOS and Linux runners, installs each package and runs
`packaging/smoke.py` against the installed copy: `tik --version`, `tik init`,
`tik create`, a first save and publish through the bridge, `tik verify`, the sidecar,
`Tik.Hub --smoke` and `tik dcc list`. The installers and smoke transcripts are uploaded as
workflow artifacts; a `v*` tag also attaches them to a draft release.

Signing runs only when the repository has the secrets: `WINDOWS_CERT_PFX` and
`WINDOWS_CERT_PASSWORD` (Authenticode), `MACOS_CERT_P12`, `MACOS_CERT_PASSWORD` and
`MACOS_SIGN_IDENTITY` (Developer ID), and `APPLE_ID`, `APPLE_TEAM_ID` and `APPLE_APP_PASSWORD`
(notarization). Without them the builds are unsigned and the workflow summary says so.

The version comes from one place, `__version__` in `src/tik/__init__.py`: the wheel, the
hub (`hub/Directory.Build.props`), the installers' names and their version info all read it.

To work from a source checkout instead, see the README ("Develop").
