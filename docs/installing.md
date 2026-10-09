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
