# Installing Tik Manager 5

Tik Manager 5 installs without admin rights and without a network connection, so it also
works in locked-down studios. Each package carries its own Python, the engine, the DCC
integration and the hub. You do not need to install Python or Qt first.

## Where to get it

- **A release:** open https://github.com/TikWorks/tik-manager5/releases and download the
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
| Linux, 64-bit (x86-64): Debian, Ubuntu and relatives | `tik-manager5_<version>_amd64.deb` |
| Linux, 64-bit (x86-64): any distribution, no root | `tik-manager5-<version>-linux-x64.tar.gz` |

## Windows: three clicks

1. Double-click `TikManager5-<version>-win-x64-setup.exe` and click **Install**.
2. **Install into your DCCs** lists every DCC found on the computer (Maya, Houdini, Nuke,
   Blender, 3ds Max, Krita, Substance 3D Painter, Mari, Katana, Gaffer, Cinema 4D, ZBrush,
   Photoshop, Affinity), each with a box. The ones that can run Tik Manager are ticked;
   untick any you want left alone and click **Next**. The Tik Manager menu goes into the
   ticked ones, and an unticked one that an earlier install set up loses it. If one fails, the installer shows why (the full log is
   `dcc-install.log` in the install folder).
3. Click **Finish**. **Open Tik Manager Hub** starts the hub.

To change the choice later, run `tik dcc install --pick` in a new Command Prompt.

Start Maya (or another DCC), choose **Tik Manager > Tik Manager** to open the hub attached
to it and click **Save New Work**: that is your first save. Start the hub later from the Start menu: **Tik Manager Hub**.

Good to know:

- It installs for you only, in `%LOCALAPPDATA%\Programs\TikManager5`. No admin password is
  asked. An administrator can install for everyone with `/ALLUSERS`.
- `tik` works in any **new** Command Prompt or PowerShell window (the installer adds it to
  your PATH).
- Release installers are signed (free code signing by SignPath.io, certificate by
  SignPath Foundation; see the [code signing policy](code-signing-policy.md)), so Windows
  names the publisher. If a build is not signed, Windows SmartScreen says "Windows protected your PC". Click
  **More info**, then **Run anyway**. The workflow's summary page says whether a build is
  signed.
- Silent install for deployment tools:
  `TikManager5-<version>-win-x64-setup.exe /VERYSILENT /SUPPRESSMSGBOXES /CURRENTUSER`
  installs into every DCC found (add `/DCC=maya,houdini` for only those, `/NODCC` to leave
  the DCCs alone, `/ALLUSERS` instead of `/CURRENTUSER` for every
  user, and `/STUDIO="\\server\tik_studio"` to give every person on the computer that
  studio folder until they pick their own).
- To remove it: **Settings > Apps > Installed apps > Tik Manager 5 > Uninstall**. That also
  takes the Tik Manager menu out of your DCCs.

## macOS

1. Double-click the `.dmg` and drag **TikManager** onto **Applications**.
2. In the same window, double-click **Install into DCCs.command**. It lists the DCCs it
   found and asks which to add the Tik Manager menu to (Enter for all, `none` for none),
   and puts `tik` in `~/.local/bin`.

Alpha releases ship macOS as a manual install instead, as Tik Manager 4 did:
`tik-manager5-<version>-osx-arm64.tar.gz` (or `-osx-x64`) with an `install.sh` that works
as on Linux (see its README.txt and the release's INSTALL.md).

Start **TikManager** from Applications. If the build is not notarized, macOS refuses the
first start: right-click TikManager in Applications, choose **Open**, then **Open** again
(or allow it in **System Settings > Privacy & Security**). The same goes for
**Install into DCCs.command**.

## Linux

On Debian, Ubuntu and their relatives, install the `.deb` (it asks for your password):

```
sudo apt install ./tik-manager5_<version>_amd64.deb
tik dcc install --pick
```

It puts Tik Manager 5 in `/opt/tik-manager5` with its own Python, adds `tik` and `tik-hub`
to `/usr/bin` and **Tik Manager Hub** to the applications menu. The Tik Manager menu inside
the DCCs is per user, so each person runs `tik dcc install --pick` once (and
`tik dcc install --all --uninstall` before the package is removed with
`sudo apt remove tik-manager5`). Upgrades install over the old version.

On any other distribution, or without root, use the tarball:

```
tar -xzf tik-manager5-<version>-linux-x64.tar.gz
tik-manager5-<version>-linux-x64/install.sh
```

It installs to `~/.local/share/tik-manager5`, adds `tik` and `tik-hub` to `~/.local/bin`, adds
**Tik Manager Hub** to your applications menu and asks which of the DCCs it finds to install
into (`--dcc maya,nuke` names them instead, `--no-dcc` skips that; without a terminal it
installs into all of them; `--studio /mnt/tik_studio` sets the studio folder this install
starts with). `install.sh --uninstall` removes all of it.

## The default studio

A new workstation takes its studio folder from the installer (`/STUDIO=` or `--studio`,
kept in `defaults.json` at the top of the installed folder; `tik defaults set --studio PATH`
changes it later, `tik defaults show` says which studio applies and why). A launcher's
`TIK_STUDIO` comes before it for that session, and the person's own studio folder
(Settings > User > General) before both. The studio then gives everyone its projects root
for each OS, its bookmarked projects and its viewers (Settings > Studio > Projects and
Viewers), read live: a change there reaches everyone at once, and a person's own choices
sit on top.

## The DCCs

`tik dcc list` shows what was found: each DCC's version, the Python it embeds and whether that
Python can run Tik Manager (3.9 or newer: Maya 2023+, Houdini 19.5+, Nuke 14+, Blender 2.93+,
3ds Max 2023+; the engine runs inside the DCC itself, TM5-156;
Photoshop needs no Python: 2023 or newer runs the panel),
and whether the integration is installed.

```
tik dcc list
tik dcc install --pick         # list the DCCs found and ask which
tik dcc install --all          # every DCC found
tik dcc install maya nuke      # only these
tik dcc install --all --uninstall
```

It looks in the usual install folders (`C:\Program Files\Autodesk\Maya2025`,
`/Applications/Houdini/...`, `/opt/hfs20.5...`, `/usr/autodesk/maya2025`, and so on), in the
Windows registry and on `PATH`. A DCC installed elsewhere is found through `TIK_MAYA_EXE`,
`TIK_HOUDINI_EXE`, `TIK_NUKE_EXE`, `TIK_BLENDER_EXE`, `TIK_3DSMAX_EXE`, `TIK_KRITA_EXE`,
`TIK_PHOTOSHOP_EXE`, `TIK_SUBSTANCE_EXE`, `TIK_MARI_EXE`, `TIK_KATANA_EXE`, `TIK_GAFFER_EXE`,
`TIK_CINEMA4D_EXE`, `TIK_ZBRUSH_EXE` or `TIK_AFFINITY_EXE` (the hub reads the same variables).
What it writes, all in your own user folders:

| DCC | File |
|---|---|
| Maya | `tik_bridge.mod` in `Documents\maya\modules` (macOS `~/Library/Preferences/Autodesk/maya/modules`, Linux `~/maya/modules`) |
| Houdini | `packages/tik_bridge.json` in each version's user folder (`houdini20.5`) |
| Nuke | a marked block in `~/.nuke/init.py` and `menu.py`; the rest of those files is left alone |
| Blender | the `tik_manager5_menu` add-on in each version's `scripts/addons`, plus `scripts/startup/tik_manager5_enable.py`, which enables it |
| 3ds Max | `scripts/startup/tik_manager5.ms` and `tik_manager5_startup.py` in each version's user folder (`%LOCALAPPDATA%\Autodesk\3dsMax\2025 - 64bit\ENU\scripts`) |
| Krita | the `tik_manager5_menu` plugin in `pykrita` (`%APPDATA%\krita`, `~/.local/share/krita`, `~/Library/Application Support/krita`), switched on in `kritarc` |
| Substance 3D Painter | `tik_manager5_menu.py` in `Documents\Adobe\Adobe Substance 3D Painter\python\startup` (`~/Documents/...` on macOS and Linux), or in the first folder of `SUBSTANCE_PAINTER_PLUGINS_PATH` when it is set |
| Mari | `tik_manager5_menu.py` in `Documents\Mari\Scripts` (`~/Mari/Scripts` on macOS and Linux) |
| Katana | a marked block in `~/.katana/init.py` (the rest of the file is left alone) and the `Shelves/tik_manager5` shelf |
| Gaffer | `gui/tik_manager5.py` in `~/gaffer/startup`, which every Gaffer version reads |
| Cinema 4D | the `tik_manager5` plugin (`tik_manager5.pyp`) in the `plugins` folder of each version's preferences (`%APPDATA%\Maxon\Maxon Cinema 4D 2025_<id>`, macOS `~/Library/Preferences/Maxon/...`); start Cinema 4D once first, so that folder exists |
| ZBrush | 2026 and newer only (2025 and older have no Python, so the install is skipped and says so): `tik_manager5.py` in `ZStartup\ZPlugs64` of ZBrush's asset folder `%APPDATA%\Maxon\Maxon ZBrush 2026_<id>` (ZBrush runs it on every start) and in `%LOCALAPPDATA%\Tik\zbrush` (macOS `~/Library/Application Support/Tik/zbrush`), which the hub adds to `ZBRUSH_PLUGIN_PATH` when it starts ZBrush |
| Affinity | nothing in Affinity (it takes no plugins): the **Tik Manager Affinity** launcher in `%LOCALAPPDATA%\Tik\affinity` (macOS `~/Library/Application Support/Tik/affinity`) |
| Trigger | only when named (`tik dcc install trigger3`): the `tik_manager` provider and `tik_publish` action under `plugins` in `%LOCALAPPDATA%\Tik\trigger3` (macOS `~/Library/Application Support/Tik/trigger3`, Linux `~/.local/share/tik/trigger3`); and `tik_trigger3.mod` in Maya's user modules folder, which puts that `plugins` folder on `TRIGGER_PLUGIN_PATH` for every Maya |
| Photoshop | the Tik Manager 5 panel, `tik_manager5.ccx` and the host launcher in `%LOCALAPPDATA%\Tik\photoshop` (macOS `~/Library/Application Support/Tik/photoshop`); the `.ccx` is added to Photoshop with Adobe's plugin installer when Creative Cloud has it |

Restart the DCC afterwards.

In every DCC, **New Version** and **Publish Scene** (**Publish** in some) open only the hub's
own Increment Version dialog or Publish window (validators, extract settings and notes) for
the open work version, in front of the DCC, as Tik Manager 4's shelf did; the rest of the hub
stays closed, and so does the dialog's hub once the dialog closes. When the open scene is not
a work version yet, they only say so; Save New Work in the hub saves it into a category. A DCC running without a UI (batch Maya,
hython, `nuke -t`, `blender -b`) runs them with no dialog.

### Houdini

The **Tik Manager** menu and shelf have three tools, as in Tik Manager 4: **Tik Manager**
opens the hub attached to this Houdini (in front of its main window), **New Version** and
**Publish Scene** open the hub's dialog for the open work version. On every start, open and
save, `$JOB` is set to the project the scene is in (or `TIK_PROJECT_ROOT`), so file paths
written as `$JOB/...` work on every machine.

On first start Houdini builds the **Tik Import** nodes into
`<user folder>/otls/tik_manager5_loaders.hda` (SOP and LOP). Drop one, press **Pick
Publish...**, and choose whether it follows the publish's **LIVE** or **PROMOTED** version
or a pinned number; LIVE and PROMOTED nodes pick up new versions when the scene opens.
The node stores the publish's id, so renaming tasks or works never breaks it. Tik Import
needs a Houdini whose Python runs Tik Manager (Houdini 20 or newer).

### Nuke

The **Tik Manager** menu and toolbar have the same three tools: **Tik Manager** opens the
hub attached to this Nuke, **New Version** and **Publish Scene** open the hub's dialog for
them. When a script opens or saves, the script's project
directory is set to its Tik Manager project, so Read and Write paths can stay relative,
and an attached hub refreshes.

A studio that installs Nuke plugins through a shared `NUKE_PATH` folder instead of each
artist's `~/.nuke` writes the two files there with
`tik_bridge.nuke_setup.write_site_folder(folder)`.

Publishing renders every enabled Write node through the frame range set for the category
and records each output's colorspace; Read nodes made by **Load** or **Import** carry the
publish's id, so the hub's scene inventory can update them. Tik Manager in Nuke needs
Nuke 15 or newer.

### Blender

The **Tik Manager** menu in the top bar, and the **Tik** tab of the 3D View sidebar, have
the same three tools; the sidebar also shows where the open file sits in the project.
**New Version** and **Publish Scene** open the hub's dialog for them. Blender's Python
needs no PySide: the hub is its own program, and its requests run on Blender's main
thread through a timer, so the hub drives Blender while you keep working. On Windows the
hub stays in front of Blender's window.

Publishing writes the source `.blend` (as a copy, relative paths remapped), Alembic, FBX
and USD of the objects a category chooses (object or collection names; empty means
every visible object), and a viewport preview per camera. Ingest links or appends
`.blend` files and imports Alembic, FBX and USD into a collection named after the file;
linked libraries and Alembic caches update in place from the scene inventory. Tik
Manager in Blender needs Blender 3.1 or newer.

### 3ds Max

The **Tik Manager** menu in the main menu bar has the same three tools (3ds Max 2025 and
newer build it through the new menu system, 2024 through the old one); each is also a
macro in the **Tik Manager** category of **Customize User Interface**, so it can go on a
toolbar or a hotkey. **New Version** and **Publish Scene** open the hub's dialog for
them. The hub's requests run on 3ds Max's main thread, and the hub stays in front of
its window. Opening, saving, resetting or starting a new scene refreshes an attached hub.

Publishing writes the source `.max` (as a copy), Alembic, FBX, USD and an STL bundle of
the objects a category chooses (object or layer names; empty means every visible
object), and a viewport preview per camera. Ingest merges or XRefs `.max` files and
imports Alembic, FBX, USD and STL into a layer named after the file; XRef scenes and
Alembic caches update in place from the scene inventory. Tik Manager in 3ds Max needs
3ds Max 2024 or newer.

### Krita

The **Tik Manager** menu in Krita's menu bar (also under **Tools > Scripts**, where
shortcuts can be set) has the same three tools; **New Version** and **Publish Scene** open
the hub's dialog for them. The plugin is switched on by the installer, so there is
nothing to tick in the Python Plugin Manager. No Tik Manager window runs inside Krita:
the hub is its own program, in front of Krita's window.

Publishing writes the source `.kra` (a copy: the open document keeps its name), an image
(png, jpg, tga, tif or webp, with Tik Manager 4's options), a layered PSD and an SVG of
the visible vector layers (skipped when there are none). Ingest brings a published
image, `.kra` or `.psd` in as a layer: Reference adds a file layer that the scene
inventory updates in place, Import copies the pixels into a paint layer in the
document's color space. Missing Files stops a publish whose file layers lost their
files. Tik Manager in Krita needs Krita 5.2 or newer.

### Substance 3D Painter

The **Tik Manager** menu in Substance Painter's menu bar has the same three tools; **New
Version** and **Publish** open the hub's dialog for them. Unlike Tik Manager
4, no Tik Manager window loads inside Substance Painter, and there is no path to edit by
hand: the installer writes the startup script with the paths filled in.

Publishing writes the source `.spp` (a copy: the open project keeps its name) and a
texture bundle: every texture set exported through an export preset. The preset, its
shelf (`starter_assets` by default, or your own), the file format, bit depth, resolution
and dilation are settings a studio can set for every publish; an empty resolution keeps
each texture set's own. Texture Sets stops a publish with nothing to export.

Ingest brings a published mesh (fbx, abc, obj, gltf, usd and more) in: with no project
open it starts one from the mesh (UV tiles, as Tik Manager 4 did); with a project open it
replaces the project's mesh and keeps the painting, and the scene inventory updates the
mesh to a newer publish the same way. A published image comes in as a project resource,
on the shelf. Tik Manager in Substance Painter needs one whose Python is 3.9 or newer.

### Mari

The **Tik Manager** menu in Mari's menu bar has the same three tools; **New Version** and
**Publish** open the hub's dialog for them. Mari keeps projects in its own cache and has
no Save As, so a work version is a Mari **backup** in the work folder, named after the
version (`Project-<work>_v003.mri`, with Mari's data beside it). The project remembers
which backup it was saved to, so Tik Manager always knows the open work version (Tik
Manager 4 guessed from the newest backup in the folder). Opening a work version restores
its backup; an `.mra` archive is extracted and opened.

Publishing writes a backup (`.mri`), an archive of the whole project (`.mra`) and a
texture bundle: every channel of every object, one file per UDIM, through a file
template and format the studio can set. Ingest brings a published mesh in: with no
project open it starts one (Base Color, Specular, Roughness and Bump, as Tik Manager 4
did); with a project open it is added as another object. The scene inventory updates a
mesh to a newer publish as a new **geometry version** of the same object, so the paint
stays. Published images go into the Image Manager. Missing Meshes stops a publish whose
meshes lost their files. Tik Manager in Mari needs Mari 7 or newer.

### Katana

The **tik_manager5** shelf (the Shelf Actions button) has the same three tools; **New
Version** and **Publish** open the hub's dialog for them. Tik Manager 4's setup had you
edit `init.py`, copy a shelf and fix icon paths by hand; the installer does it, and
leaves anything else in `init.py` (Tik Manager 4's block included) as it was.

Publishing writes the source `.katana` (a copy: the open project keeps its name and its
unsaved state). Ingest brings published Alembic in through an Importomatic (one group
per asset, as Tik Manager 4 did), USD through a `UsdIn` node and a `.katana` into a group
of its own. Each node is stamped, so the scene inventory lists it and points an Alembic
or USD reader at a newer publish in place. Missing Files stops a publish whose readers
lost their files. Tik Manager in Katana needs Katana 6 or newer (Python 3.9).

### Gaffer

The **Tik Manager** menu in every script window has the same three tools; **New Version**
and **Publish** open the hub's dialog for the script of the window you used.
Tik Manager 4 had you copy a file into Gaffer's install folder (lost with every Gaffer
upgrade); the installer writes it into your own startup folder instead.

Publishing writes the source `.gfr` (a copy: the script keeps its name and unsaved
state). Ingest brings published scenes (Alembic, USD, SCC, VDB) in through a
`SceneReader`, images through an `ImageReader` and a `.gfr` into a Box of its own. Each
node is stamped, so the scene inventory lists it and points a reader at a newer publish
in place. Missing Files stops a publish whose readers lost their files. Tik Manager in
Gaffer needs Gaffer 1.3 or newer (Python 3.10).

### Cinema 4D

The **Tik Manager** menu in the main menu bar has the same three tools; **New Version**
and **Publish Scene** open the hub's dialog for them. The hub's requests run on
Cinema 4D's main thread.

Publishing writes the source `.c4d` (a clone of the document: it keeps its name and its
unsaved state), an Alembic (Animation, Fx, Layout and Lighting write their frame range,
other categories the current frame), an FBX and a USD (Cinema 4D 2024 or newer); each
can export the selected objects only. Missing Assets stops a publish whose textures,
caches or XRefs are not on disk. Ingest brings a published `.c4d` in as an XRef
(Reference) or merged under a Null (Import), Alembic as an Alembic generator (Reference)
or merged, and FBX, USD and OBJ merged under a Null. Each is stamped in the document, so
the scene inventory lists it and points an XRef or an Alembic generator at a newer
publish in place. **Export Selection as Work** saves the selected objects as a work of
their own. Tik Manager in Cinema 4D needs Cinema 4D 2023 or newer (Python 3.9).

### ZBrush

**ZPlugin > Tik Manager** has the same three tools, plus **Hub Sync** (Alt+K). ZBrush runs no
Python while it is idle, so the hub presses Hub Sync for you whenever it needs ZBrush
(to save, open or publish); ZBrush is busy only while that request runs. A request
waits while you hold the mouse button on the canvas or a ZBrush dialog is open. It needs ZBrush 2026 or newer:
Maxon added Python in ZBrush 2026, and ZBrush 2025 and older cannot run it at all, so
`tik dcc install` skips them and says why. ZBrush runs the Tik Manager script from its own
asset folder (**Preferences > Asset Directory**), in `ZStartup\ZPlugs64`, which ZBrush
puts on `ZBRUSH_PLUGIN_PATH` itself, so the menu is there however you start ZBrush. That folder only appears once
ZBrush has run: if you installed Tik Manager before ever starting ZBrush 2026, start it
once and run `tik dcc install zbrush` again (until then the hub's **Launch** still loads
it, from `%LOCALAPPDATA%\Tik\zbrush`).

A work is a project (`.zpr`) or a single tool (`.ztl`). ZBrush cannot say whether a
project changed since it was saved, so **Publish Scene** always saves a new work version
first: nothing sculpted since the last save is left out. Publishing writes the source
file, the current tool as a `.ztl` and the current subtool as an OBJ. Ingest loads a
published `.ztl` as a tool and imports an OBJ, FBX or GoZ mesh as a tool of its own (it
never replaces the open tool's mesh); the stamps are kept in `<project>.zpr.tik.json`
beside the project. Tik Manager in ZBrush needs ZBrush 2026 or newer (its first release
with Python).

### Affinity

Affinity (Photo, Designer and Publisher 2, and Affinity 3) has no Python, no scripting
and no plugins, so Tik Manager cannot run inside it or add a panel to it. Instead it
works on files: start **Tik Manager Affinity** (from Tik Manager's Affinity folder, or
pin it to the taskbar or Dock). It opens the hub attached to Affinity:

- **Load** copies the work version to a *working copy* in Tik Manager's Affinity folder
  and opens that in Affinity. Work and save there as usual (Ctrl+S). The work version
  itself is never changed, so what was saved and published stays what it was.
- **New Version** and **Publish Scene** in the hub copy the working copy in as the next
  work version; the working copy stays open in Affinity. Loading another version over a
  working copy with changes asks first, as in any DCC.
- A document started in Affinity comes in with **New Work from File** (the hub knows
  `.af`, `.afphoto`, `.afdesign` and `.afpub`).

Publishing writes the source document. Thumbnails, image or PDF exports and ingest need
Affinity to act, so they are not offered; export from Affinity and bring the file in with
**New Work from File** or a dropped delivery.

### Trigger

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

#### The version picker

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

#### Save New Work for a file the DCC writes

```
tik-hub --new-work trigger3 --category <category id> --name weights /projects/demo
```

shows only the hub's Save New Work window (Subproject, Task, Category, Name, Notes, and
where it would write), starting at that category. **Save** prints the choice as one JSON
line (`category_id`, `name`, `notes`) and exits 0; it writes nothing, and the caller
makes the work (`Engine.create_work_from_file`). **Cancel** prints nothing and exits 1.
It offers the project's own categories only. From Python,
`tik_bridge.picker.ask_new_work(root, dcc, category_id, name)` runs it.

### Photoshop

Photoshop has no Python, so Tik Manager does not run inside it. **Plugins > Tik Manager 5**
opens a small panel (a UXP plugin) with the same three tools; **New Version** and
**Publish Scene** open the hub's dialog for them. The first click starts Tik
Manager's Photoshop host in the background (Photoshop asks once whether the panel may
start it); the panel and the host talk over a connection only this computer can open,
with a key that changes every time the host starts. **Tik Manager** opens the hub
attached to Photoshop, in front of its window on Windows. The host stops by itself when
Photoshop and the hub have been closed for ten minutes; its log is `host.log` beside its
link file (`%LOCALAPPDATA%\Tik\run\photoshop`).

If the installer could not add the panel (Creative Cloud is not installed, or Adobe's
installer refused it), double-click `tik_manager5.ccx` in Tik Manager's Photoshop folder.
Nothing goes in the registry: unlike Tik Manager 4's panel there is no debug mode to
unlock and no file to edit by hand.

Publishing writes the document as a `.psd` (a `.psb` stays a `.psb`) and an image (png,
jpg, tif or tga, set per category); Missing Links stops a publish whose linked smart
objects lost their files. Ingest places a published image or document as a smart
object: Reference links it, so the scene inventory updates it in place to a new version
(its transform, masks and effects stay), Import embeds it. Tik Manager in Photoshop
needs Photoshop 2023 (24.4) or newer, on Windows or macOS.

## Running a relay

How it works and the artist's side are in [Relay and gateway](guide/relay-and-gateway.md).

Only needed when your team shares a project through Dropbox, Google Drive, OneDrive or
another sync folder. On a sync folder, two people can save at the same moment and both get
`v006`; the relay stops that. It is a small program that hands out version numbers from one
place. It never sees or stores your files, only numbers.

**1. Start it** on a computer that stays on and that everyone can reach (a NAS, a small
server, or one always-on workstation). The relay comes in the **Tik Manager 5 Server**
package (`tik-manager5-server-<version>-win-x64.zip`, or `-linux-x64.tar.gz`), a separate
download from the artist's installer: it carries its own Python, the engine, the relay and
the gateway, so the computer needs nothing else. Unpack it anywhere, then from that folder:

```
bin\tik-relay serve --db D:\relay\relay.sqlite3 --host 0.0.0.0 --port 8765
```

(From the source code it is `python relay\run_relay.py ...` with the same arguments.)

Leave it running. Without `--host` it only answers on that computer itself, which is
handy for trying it out. Keep the `.sqlite3` file: it remembers the numbers. If the relay
is reachable over the internet, put it behind HTTPS (any reverse proxy can do that).

**2. Add your project** on the same computer. Give it the project folder (or its id from
`tik info`):

```
bin\tik-relay add-project D:\Dropbox\MyShow --db D:\relay\relay.sqlite3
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
duplicate. To stop using the relay for the whole team: `tik relay disable <folder>`. To take a
project off the relay itself (its secret stops working), on the relay computer:

```
bin\tik-relay remove-project D:\Dropbox\MyShow --db D:\relay\relay.sqlite3
```

## Linking a production tracker

Kitsu, ftrack and Flow Production Tracking (formerly ShotGrid) need nothing installed: Tik
Manager talks to them over the web. In the hub, open **Project Settings**, pick the tracker
under **PRODUCTION TRACKER**, and log in:

| tracker | address | login | secret |
|---|---|---|---|
| Kitsu | `https://kitsu.mystudio.com` | your Kitsu email | your password (or a bot token from the CLI) |
| ftrack | `https://mystudio.ftrackapp.com` | your ftrack user name | your API key (ftrack: My Account > Security settings) |
| Flow | `https://mystudio.shotgrid.autodesk.com` | a script name | that script's key (a Flow admin makes it under Admin > Scripts) |

Tik Manager never keeps your password. It keeps the session the tracker opens when you
sign in (or the API key you typed), for you only, in your computer's own secret store: the
Windows account's protected storage (DPAPI), the macOS Keychain, or the Linux desktop's
keyring (GNOME Keyring or KWallet, through `secret-tool`). A computer with none of these (a
headless Linux box) keeps the session token in `trackers.json` in your settings folder,
readable by you only, and the hub and `tik tracker login` say so. Nothing goes in the
project. The session renews itself; when the tracker ends it, sign in again. **Sign out**
(or `tik tracker logout --url ...`) forgets it.

A Flow site that signs people in through the browser (SSO, Autodesk Identity) needs no
script key: click **Sign in with browser** (or run `tik tracker login --tracker flow --url
... --web`), approve Tik Manager in the page that opens, and you are signed in as yourself.

Render farms and launchers can set environment variables instead:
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

## Setting up a studio

A studio folder is TM4's commons: the settings, templates, people and roles every project of
the studio shares. Tik Manager 5 never makes one by itself, so a mistyped path stays a
mistyped path:

```
tik studio init \\nas\studio --name "Studio X"
```

or **Settings > Studio > Create studio here** in the hub. The studio gets a permanent id that
does not change when the share is mounted somewhere else. Each machine points at its default
studio with **Settings > User > General > Studio folder**; a launcher can set `TIK_STUDIO` for
one session instead (never saved).

New projects are bound to the studio from both sides (the studio lists the projects it
accepted), so every machine opens a Studio X project with Studio X's settings, even a
freelancer's laptop whose default studio is their own. A machine that does not know the
studio opens the project read-only until someone clicks **Locate studio...** and picks the
studio's folder (`tik studio locate PROJECT FOLDER`). `tik studio show --project PROJECT`
says which studio a project uses and why.

People are studio records too. Add each person once and bind their OS logins, and the same
person id is written from the hub, `tik` and every DCC, on every machine:

```
tik people add "Adam Young" --login adam --login STUDIOX\adam --email adam@studiox.com
tik people list
tik people whoami --project \\nas\jobs\Show
```

A login the studio does not know works as a newcomer (`login:<login>`) and can ask for
access; `tik people deactivate NAME` keeps a leaver's history theirs. Logins come from the
operating system, never from `USERNAME`; `TIK_USER` and `--user` count only in access mode
open, or for the farm's service person started with `tik sidecar --service`.

Roles come from TM4's levels: Observer, Artist, Lead, Admin and Owner. A role is given at
the studio (every project) or at one place in a project:

```
tik access show                                   # the mode, the roles, who holds what
tik access grant adam lead --project \\nas\jobs\Show --at Shots/SQ010
tik access can create_task --project \\nas\jobs\Show --at Shots/SQ020
tik access preview --mode enforced                # who would lose what, before changing
tik access mode guardrails
```

The hub has the same in **Settings > Studio > People** and **Settings > Project > Access**,
and greys out what you may not do, saying whose role it needs and whom to ask. Nobody can
change their own role, give more than they hold, or remove the last owner. If every owner
has left, IT runs `tik studio recover-owner FOLDER --principal NAME --reason TEXT` on the
studio folder; the recovery stays as a red banner until another owner acknowledges it.

## Who can change what: what each setup guarantees

People, roles and the access mode are the same records in every setup (decision 0013). What
changes is who can write the files, so moving up a row is a configuration change, not a
migration. The hub's person chip always names the row you are in, and no setup ever keeps a
password or a password hash on a share.

| Setup | What it really guarantees | What it does not |
|---|---|---|
| **Open** (personal projects, solo work) | Every record says who wrote it and on which machine. | Nothing is refused: the file system is the only gate. |
| **Guardrails** (a plain share; the default for a new studio) | Every Tik Manager entry point (hub, DCCs, `tik`, farm, inbox) checks roles, grants and the ownership rules on the artist's machine, so an observer cannot publish and an artist cannot delete a sequence, even from a script that uses `tik`. A project whose studio this machine does not know opens read-only. | It prevents mistakes, not malice. The login is self-asserted, anyone who can write the project folder can hand-write records, and anyone who can read it can copy it. |
| **Hardened studio folder** (a plain share where only admins can write the studio folder) | The file server protects the studio's people, roles, grants, access mode, settings, accepted projects and plugin approvals. `tik studio check` says "protected" only when it proves that the person running it cannot write there. | The project folder stays writable by artists, so work, publishes and project records stay at guardrails level. |
| **Folder seat** (Phase 2, no server, for outsiders) | Only the outsider's part of a project is copied into a folder shared with them, and what they send back is checked before anyone accepts it. | Revoking cannot recall files already copied. |
| **Gateway** (external seats today; studio members in Phase 2) | Real sign-in, a 403 for everything outside the person's view, immediate revocation and an audit log of every request. | Staff who can still write the share directly are only under guardrails until the share's permissions make the gateway the only writer. |
| **Server** (Phase 3) | The server is the only writer of project records and publish folders; artists have read-only access to the share. The only setup that also holds against insiders. | |

### Coming from Tik Manager 4

Turn the TM4 commons into the studio first, then import the projects:

```
tik studio import-tm4 "\\nas\tik_commons" --dry-run
tik studio import-tm4 "\\nas\tik_commons" --name "Studio X" --login "Arda Kutlu=arda" --login Adam=adam
tik import-tm4 "\\nas\projects\Show"
```

The dry run lists every TM4 user with the role their level becomes (0 Observer, 1 Artist, 2
Lead, 3 Admin) and a proposed login. Confirm or correct each with `--login TM4NAME=LOGIN`
(`--accept-proposed-logins` takes them all); a user without one is bound later on the People
page when they first sign in. Passwords are never read. TM4's seeded Admin, Experienced,
Generic and Observer accounts arrive deactivated. Category definitions, metadata, preview
settings and extra structures come along; anything TM5 cannot hold is listed. TM4 plugins in
the commons wait for approval (`tik studio approve-plugins`). A project TM4 locked to the
commons then imports bound to this studio; an unrestricted one imports as personal. The hub
does the first step in **Settings > Studio > Import a TM4 commons...**.

### Hardening the studio folder

Guardrails trust everyone who can write the studio folder, since its records are just
files. On a plain share, let only admins write it: then the studio's people, roles, grants,
access mode, settings, accepted projects and plugin approvals are protected by the file
server, not by Tik Manager. `tik access acl-plan` prints the commands for your studio folder
(it changes nothing):

```
tik access acl-plan --admins "STUDIOX\tik-admins" --artists "STUDIOX\tik-artists"
```

- **Windows file server** (an elevated Command Prompt), the whole studio folder, its
  `.tik-studio`, `templates`, `plugins` and `workflows` included:
  `icacls "\\nas\x_common" /inheritance:r /grant:r "STUDIOX\tik-admins:(OI)(CI)F"
  "STUDIOX\tik-artists:(OI)(CI)RX" "SYSTEM:(OI)(CI)F" /T`
- **Linux or macOS file server** (as root): `chown -R root:tik-admins /srv/x_common`,
  `chmod -R u=rwX,g=rwX,o=rX /srv/x_common` and
  `find /srv/x_common -type d -exec chmod g+s {} +`. A file's owner can make it writable
  again, so nothing in there may be owned by an artist.

Then log in as an **artist** and run `tik studio check`. It tries to write a probe file in
each part and says **Protected** only when every write is refused; run as an admin it says
"Not proven", since an admin's writes prove nothing. Projects stay writable by artists, so
their records stay at guardrails level.

**Plugins.** A studio or project plugin runs inside every artist's DCC, so outside access
mode open Tik Manager imports only the plugin files an admin approved (by sha256). After
adding or changing one, approve it: `tik studio approve-plugins` lists every file and
approves the pending ones (`--list` only lists, `--file` picks, `--revoke SHA` takes one
back), or use **Settings > Studio > Plugin approval** in the hub. An unapproved plugin shows
up in the publish's plugin errors with the reason.

**Published files** are made read-only once they are hashed (`publish.write_protect`, on by
default), so a DCC or a script cannot save over a publish by mistake; `tik verify` notes
any that became writable again. Promote and Set Live record who did it, from which
machine and why before the pointer moves; `tik verify --repair-pointers` rebuilds a pointer
a sync folder lost. Every record has a **History** (right-click > History...).

## Running a gateway

How it works, what is built, and the freelancer's side are in
[Relay and gateway](guide/relay-and-gateway.md).

Only needed when freelancers outside the studio work on a project. A freelancer never mounts
your share or joins your VPN: they get an invitation, see only the tasks you assign them (and
the published files those tasks use), and what they publish waits in your **inbox** until
someone in the studio checks and accepts it. When the job ends you revoke the seat and it
stops working at once.

The gateway comes in the **Tik Manager 5 Server** package (see Running a relay above). Run it
on a studio machine that can reach the project folder, from the unpacked package's folder.
The commands below use `python gateway\run_gateway.py`, the source-code form; with the
package, `bin\tik-gateway` takes the same arguments.

**1. Add the project** (once). `--url` is the address freelancers will reach the gateway at:

```
python gateway\run_gateway.py add-project D:\Projects\MyShow --url https://gateway.mystudio.com --db D:\gateway\gateway.sqlite3
```

**2. Start it** and leave it running:

```
python gateway\run_gateway.py serve --db D:\gateway\gateway.sqlite3 --host 0.0.0.0 --port 8770 --tls-cert D:\gateway\cert.pem --tls-key D:\gateway\key.pem
```

Freelancers connect over the internet, so use HTTPS: give it a certificate with `--tls-cert`
and `--tls-key`, or put it behind any HTTPS reverse proxy. Without `--host` it only answers on
that machine itself, which is handy for trying it out. Keep the `.sqlite3` file: it holds the
seats, their sessions and the audit log.

**3. Invite a freelancer** to one or more tasks:

```
python gateway\run_gateway.py invite D:\Projects\MyShow --task Shots/SQ010/SH0010/anim --name "Jane Doe" --email jane@example.com --db D:\gateway\gateway.sqlite3
```

It prints an **invitation** (a line starting with `tik-invite:`). Send it to them privately;
it works once, for 7 days (`--days` changes that).

**4. The freelancer** installs Tik Manager 5 and runs, on their own machine:

```
tik seat join tik-invite:...           (add --sandbox D:\Work\MyShow to choose the folder)
tik seat pull                          the files their task needs, into that folder
tik seat save Shots/SQ010/SH0010/anim/Animation shot.ma --work main --dcc maya
tik seat submit <work version id> --element scene=shot_publish.ma --entry scene
tik seat status                        their tasks, and whether each submission is live yet
```

**5. In the studio**, the inbox shows what arrived. Check it with the project's publish
workflow, then accept it (it becomes a normal, live publish version that records who sent
it) or reject it with a reason the freelancer sees:

```
tik inbox list D:\Projects\MyShow
tik inbox validate D:\Projects\MyShow <submission>
tik inbox accept D:\Projects\MyShow <submission>
tik inbox reject D:\Projects\MyShow <submission> --reason "Wrong frame range"
```

Validation runs with the publish plugins installed on that machine (`--plugins <folder>` adds
a folder of them).

**6. When the job ends**, revoke the seat. Its access stops at once and its assignments end:

```
python gateway\run_gateway.py list-seats --db D:\gateway\gateway.sqlite3
python gateway\run_gateway.py revoke <seat id> --reason "job done" --db D:\gateway\gateway.sqlite3
```

If a token may have leaked, rotate the project's token key. It refuses every access token of
the project at once; seats that are not revoked get a new one with their refresh token:

```
python gateway\run_gateway.py rotate-key D:\Projects\MyShow --db D:\gateway\gateway.sqlite3
```

Every request a freelancer makes, file downloads included, is in the gateway's audit log.
`python gateway\run_gateway.py audit export --out audit.jsonl` writes it as JSON lines.

## Check a project after a restore

```
tik verify D:\Projects\MyShow
```

It checks every record, publish version, pointer and claim and exits with status 1 when
something is wrong (see `tik verify --help`).

## What is inside

| Folder | What |
|---|---|
| `python/` | CPython 3.13 from [python-build-standalone](https://github.com/astral-sh/python-build-standalone), the same build on all three systems, with PySide6 (QtCore, QtGui, QtWidgets) for the hub; both pinned by SHA-256 in `packaging/python-pins.json` |
| `src/` | the engine (`tik`), unpacked from its wheel |
| `bridge/` | the DCC integration (`tik_bridge`) |
| `hub/` | the hub (`run_hub.py` and `tik_manager5_hub`), run by `python/` |
| `bin/` | `tik` and `tik-hub` (`tik.cmd` and `tik-hub.cmd` on Windows) |
| `wheels/` | the engine wheel, for installing into another Python 3.9+ with pip |

On macOS all of it is in `TikManager.app/Contents/Resources/tik`, and
`TikManager.app/Contents/MacOS/TikManager` starts the hub with that Python. On Windows the
Start menu entry runs `python\pythonw.exe hub\run_hub.py`, so no console window opens.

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
the hub's `--smoke` (which opens the project and builds its window off screen) and
`tik dcc list`. The installers and smoke transcripts are uploaded as
workflow artifacts; a `v*` tag also attaches them to a draft release.

Signing runs only when the repository has the secrets. Windows release tags (`v*`) are signed
through SignPath with the SignPath Foundation certificate (in the SignPath organization
Tik Manager 4 uses) when the secret `SIGNPATH_API_TOKEN` exists; the workflow waits
until a maintainer approves the request in SignPath (the artifact configuration is
`packaging/windows/signpath-artifact-configuration.xml`). A certificate of our own also
works: `WINDOWS_CERT_PFX` and `WINDOWS_CERT_PASSWORD` (Authenticode). For macOS,
`MACOS_CERT_P12`, `MACOS_CERT_PASSWORD` and
`MACOS_SIGN_IDENTITY` (Developer ID), and `APPLE_ID`, `APPLE_TEAM_ID` and `APPLE_APP_PASSWORD`
(notarization). Without them the builds are unsigned and the workflow summary says so.

The version comes from one place, `__version__` in `src/tik_manager5/__init__.py`: the wheel,
the installers' names and their version info all read it.

To build the packages on your own computer, `make installer` (`make.bat` on Windows) runs
the same steps; see [Building the packages](guide/packaging.md). To work from a source
checkout instead, see the README ("Develop").

The documentation starts at `docs/index.md` and reads as it is on GitHub, where the hub's
Help > Documentation opens it. `mkdocs.yml` builds the same pages as a site
(`pip install mkdocs`, then `mkdocs serve`); it is optional and nothing installs it.
`docs/reference/cli.md` and `docs/reference/sidecar-methods.md` are generated from the code
by `python tools/gen_reference.py`; a test fails when they are out of date.
