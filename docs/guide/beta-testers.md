# Tik Manager 5 beta: start here

Thank you for testing Tik Manager 5. This page gets you from the installer to your first
publish in about ten minutes. Everything else can wait.

Tik Manager 5 uses Tik Manager 4's words: a **project** holds **subprojects** and
**tasks**, a task holds **categories** (Model, Rig, Animation...), a category holds
**works**, every save of a work is a **work version**, and a **publish** is what other
people load, in **publish versions**.

There is one Tik Manager window, the **hub**. It runs on its own, and every DCC opens the
same hub, attached to that DCC.

## 1. Install

You get one file for your computer. No admin rights, no Python, no internet needed.

| Computer | File | What to do |
|---|---|---|
| Windows 10 or 11 | `TikManager5-<version>-win-x64-setup.exe` | Double-click, **Install**, **Finish**. |
| Mac (Apple silicon) | `TikManager5-<version>-osx-arm64.dmg` | Drag **TikManager** to Applications, then double-click **Install into DCCs.command** in the same window. |
| Mac (Intel) | `TikManager5-<version>-osx-x64.dmg` | The same. |
| Linux | `tik-manager5-<version>-linux-x64.tar.gz` | Unpack it and run `install.sh`. |

The installer lists the DCCs it finds and asks which ones get the Tik Manager menu: on
Windows a page of ticked boxes (untick the ones to leave alone), on a Mac and on Linux a
numbered list (Enter for all). Close your DCCs before you install, or restart them
afterwards.

Beta builds are not signed yet, so your computer warns you once:

- **Windows** says "Windows protected your PC": click **More info**, then **Run anyway**.
- **macOS** refuses the first start: right-click **TikManager** in Applications, choose
  **Open**, then **Open** again. Do the same for **Install into DCCs.command**.

## 2. The hub on its own

Start **Tik Manager Hub** (Windows Start menu), **TikManager** (macOS Applications) or
`tik-hub` (Linux).

1. The first start shows **Set up Tik Manager**: the folder your projects live in, the
   studio folder (leave it empty if you have none) and how people are known. **Skip for
   Now** is fine; all of it is in **Settings** later.
2. Click **Projects ▾ > New Project...**, give it a name and a folder, pick a structure
   (**Asset-Shot Project** gives you assets, shots and Tik Manager 4's categories) and
   click **Create Project**.
3. Right-click the tree to add a **New Subproject** or **New Task**.
4. Select a task and a category. **+ New Work ▾ > New Work from File...** (or drag a
   file onto the works list) makes a work from any file, and **Publish Snapshot...** in
   the details on the right publishes a file as it is, with no DCC.
5. Select a task and click **Launch ▾** to start a DCC for it. The DCC opens and attaches
   to the hub by itself.

Next time, the hub reopens your last project. **Projects ▾ > Set Project...** switches.
**Projects ▾ > Import TM4 Project...** brings a Tik Manager 4 project in.

## 3. Inside a DCC

Every DCC gets the same three tools, as in Tik Manager 4:

- **Tik Manager** opens the hub attached to this DCC, in front of its window.
- **New Version** saves the open work as its next work version.
- **Publish Scene** validates, extracts and publishes the open work version.

The first save of a scene is **Save New Work** in the hub: pick the subproject, task and
category, and the hub shows the file it will write before it saves. After that, the hub's
bar for the DCC has **Increment Version** and **Publish Scene**, and a publish version's
right-click menu has **Import** and **Reference** (Ingest).

### Ready for testing

These were run end to end on real installs: save, publish and ingest from the hub, the
menu, and the hub staying in front of the DCC.

| DCC | Where Tik Manager is | Needs |
|---|---|---|
| Maya | **Tik Manager** menu and the **TikManager5** shelf; hotkeys Ctrl+Alt+Shift+T, V, P | Maya 2023 or newer |
| Houdini | **Tik Manager** menu and shelf; **Tik Import** nodes (SOP and LOP) load publishes | Houdini 19.5 or newer (Tik Import: 20 or newer) |
| Nuke | **Tik Manager** menu and toolbar | Nuke 15 or newer |
| Blender | **Tik Manager** menu in the top bar, and the **Tik** tab in the 3D View sidebar | Blender 3.1 or newer |
| 3ds Max | **Tik Manager** menu in the main menu bar (also macros for toolbars and hotkeys) | 3ds Max 2024 or newer |

### Early: please tell us what breaks

These are built and tested, but have had less time in the real application. Your reports
here help the most.

| DCC | Where Tik Manager is | Needs |
|---|---|---|
| Substance 3D Painter | **Tik Manager** menu | a version with Python 3.9 or newer |
| Mari | **Tik Manager** menu (a work version is a Mari backup) | Mari 7 or newer |
| Katana | the **tik_manager5** shelf (Shelf Actions button) | Katana 6 or newer |
| Krita | **Tik Manager** menu (and **Tools > Scripts**) | Krita 5.2 or newer |
| Gaffer | **Tik Manager** menu in every script window | Gaffer 1.3 or newer |
| Cinema 4D | **Tik Manager** menu (start Cinema 4D once before installing) | Cinema 4D 2023 or newer |
| ZBrush | **ZPlugin > Tik Manager**; start ZBrush from the hub's **Launch** | ZBrush 2026 or newer (2025 and older have no Python) |
| Photoshop | **Plugins > Tik Manager 5** panel: type notes, then **New Version** or **Publish Scene** | Photoshop 2023 (24.4) or newer, Windows or macOS |
| Affinity | no plugin (Affinity takes none): start **Tik Manager Affinity**, which opens the hub and works on a copy of the file | Affinity 2 or 3 |

Unreal is not available yet.

If a DCC has no Tik Manager menu, run `tik dcc list` in a new terminal. It lists each DCC
it found and whether Tik Manager is in it. `tik dcc install --pick` asks which to install
into, `tik dcc install --all` installs into every DCC found, and `tik dcc install maya`
into one. A DCC installed in an unusual folder is found
through `TIK_MAYA_EXE` (or `TIK_HOUDINI_EXE`, `TIK_NUKE_EXE` and so on) set to its
executable.

## 4. Try these

A short loop that covers most of Tik Manager:

1. In a DCC, open the hub with **Tik Manager**, click **Save New Work** and save.
2. Change something, click **New Version** twice. The hub lists three work versions.
3. Click **Publish Scene**. Read what the validators say, then publish.
4. In another scene (or another DCC), right-click that publish version in the hub and
   choose **Reference** or **Import**.
5. Publish again from the first scene. Back in the second scene, the hub's **Scene
   Inventory** shows the loaded publish is behind and updates it in place.
6. Right-click a work version and try **Continue from This Version** and **Info...**.

F1 in the hub lists the keyboard shortcuts and Ctrl+K finds any command.

## 5. Reporting a problem

Use **Help > Save Diagnostics...** in the hub. It writes a zip with the logs and your
settings (passwords taken out) and a check of the open project. Send that zip with:

- what you did, step by step,
- what you expected, and what happened instead,
- the DCC and its version, and a screenshot if something looked wrong.

**Help > Copy Diagnostics** puts a shorter version on the clipboard for a quick message.

## Uninstalling

- **Windows:** Settings > Apps > Installed apps > Tik Manager 5 > Uninstall.
- **macOS:** run `tik dcc install --all --uninstall` in Terminal, then drag TikManager to
  the Bin.
- **Linux:** `install.sh --uninstall`.

Each also takes Tik Manager out of your DCCs. Your projects are never touched.

More detail on every step is in [Installing](../installing.md) and the
[User guide](user-guide.md).
