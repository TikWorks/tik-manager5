# Testing Tik Manager 5 on Windows

There are two ways in:

- **The installer (about 5 minutes).** Nothing to install first. Start here.
- **From the source code (about 30 minutes).** Needs Python; for trying a change
  that has no installer yet. It starts at Step 1 below.

Everything you type goes into a **Command Prompt** window. To open one: press the Windows
key, type `cmd`, press Enter. Type or paste each command, then press Enter. Lines starting
with `REM` are notes; you don't need to type them.

---

## The installer

1. Download the installer:
   - from a release: https://github.com/masqu3rad3/tik-manager5/releases, file
     `TikManager5-<version>-win-x64-setup.exe`;
   - or from the newest build: open https://github.com/masqu3rad3/tik-manager5/actions/workflows/package.yml,
     click the newest run with a green tick, scroll to **Artifacts** and download
     **tik-manager5-windows-installer** (sign in to GitHub if asked). Open the ZIP; the
     installer is inside.
2. Double-click `TikManager5-<version>-win-x64-setup.exe`. If Windows says "Windows protected
   your PC", click **More info**, then **Run anyway** (test builds are not signed yet).
3. Click **Install**. The next page lists the DCCs found on this computer: leave the ones
   to test ticked and click **Next** (they get the Tik Manager menu), then **Finish**,
   which opens the hub. No admin password is needed.

Check it in a **new** Command Prompt:

```
tik --version
tik dcc list
```

The first prints `tik 5.0.0...`. The second lists the DCCs it found, the Python each one
uses ("Runs Tik: yes" needs Maya 2025+, Houdini 20.5+, Nuke 16+ or Blender 4.1+) and
"installed" once the menu is in.

Now make a test project and open it in the hub:

```
tik init C:\TikTest\MyShow --name "My Show"
```

In the hub (Start menu: **Tik Manager Hub**), type `C:\TikTest\MyShow` in the "Open a project"
box and click **Open** (or pick the folder with **Browse…**). Or skip `tik init` and make it
in the hub with **New Project…** (Step 5 shows how). Then follow **Step 5** below from "Now build an asset
and a shot", **Step 7** for metadata, and **Step 8** for Maya, with two differences: skip the
`.venv\Scripts\activate` lines, and skip the drag-and-drop in Step 8 (the installer already
added the Tik Manager menu; restart Maya if it was open).

To check a project, for example after restoring it from a backup:

```
tik verify C:\TikTest\MyShow
```

To remove everything: **Settings > Apps > Installed apps > Tik Manager 5 > Uninstall**. That
also takes the Tik Manager menu out of the DCCs. More details: `docs/installing.md`.

---

## From the source code

The rest of this guide installs Tik Manager 5 from its source code. You will:

1. install Python,
2. download Tik Manager 5,
3. make a small test project in the hub (the desktop app),
4. look around it,
5. set the frame rate, frame range and resolution (metadata),
6. save and publish from Maya (optional, needs Maya 2025 or newer),
7. try one of your Tik Manager 4 projects (optional),
8. read what the yellow warning triangle means, should you see one (optional).

## Step 1: Install Python

1. Go to https://www.python.org/downloads/windows/ and download the latest
   **Python 3.13** "Windows installer (64-bit)".
2. Run it. On the first screen, **tick "Add python.exe to PATH"** at the bottom. This matters.
3. Click **Install Now** and wait until it says it finished.

Check it: open a **new** Command Prompt and type:

```
python --version
```

You should see `Python 3.13.x` (3.11 or newer is fine). If Windows opens the Microsoft Store
instead, the PATH box was not ticked: run the installer again, choose **Modify**, and tick
"Add Python to environment variables".

## Step 2: (nothing to install)

The hub is a Python app (PySide6). Step 4 installs everything it needs into Tik Manager's
own Python, so there is no second tool to install.

## Step 3: Download Tik Manager 5

1. Open https://github.com/masqu3rad3/tik-manager5/tree/claude/project-thread-0jenaa
   (sign in to GitHub if asked).
2. Click the green **Code** button, then **Download ZIP**.
3. Right-click the downloaded ZIP, choose **Extract All...**, and extract it to `C:\`.
4. You now have a folder like `C:\tik-manager5-claude-project-thread-0jenaa`.
   Rename it to `C:\tik-manager5` to keep the commands short.

## Step 4: Install the engine

In a Command Prompt:

```
cd C:\tik-manager5
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]" PySide6 pytest-qt
```

The third line turns on a private Python for Tik Manager; your prompt now starts with
`(.venv)`. **Every time you open a new Command Prompt for this guide, run these two lines
first:**

```
cd C:\tik-manager5
.venv\Scripts\activate
```

Check it:

```
tik --version
```

You should see `tik 5.0.0.dev0`.

Optional: run the automatic tests (about two minutes). The last line should say
`passed` with no `failed`:

```
pytest -q
```

## Step 5: Make a test project in the hub

> The hub was rewritten in PySide6 (decision 0010). Steps 5 to 13 were written for the
> earlier hub: the main window, the tree, works and versions, and Maya's buttons are the
> same, but these screens are not in the new hub yet: New Project and Import TM4 Project,
> Project Metadata, the conflicts triangle, trackers (Kitsu), publish workflows and the
> inbox. Until they are, do those steps with the `tik` commands they mention
> (`tik init`, `tik import-tm4`, `tik metadata`...).

Make a folder `C:\TikTest` in Explorer first, then start the hub (the desktop app) with no
project:

```
python hub\run_hub.py
```

If Windows Firewall asks about network access, you can click **Cancel**: the hub only
talks to its helper on your own computer.

The window opens on **Open a project**, with **New Project…** and **Import TM4 Project…**
under the folder box. Make the project there, the way Tik Manager 4's Create New Project
does:

1. Click **New Project…**. Click **Create Project** with the name empty: the dialog says
   "Enter a project name." in red.
2. Name: `MyShow`. Click **Browse…** next to **Goes in** and pick `C:\TikTest`. The grey
   box shows the project folder it will make: `C:\TikTest\MyShow` (TM4 names the project
   folder after the project too).
3. Try a name with a character a folder cannot hold, such as `MyShow: Pilot`. The box says
   the folder becomes `MyShow_ Pilot` while the project keeps its name. Put `MyShow` back.
4. **Structure** lists Tik Manager 4's templates: Empty Project (chosen, as in TM4), Simple,
   Asset, Asset-Shot and Asset-Sequence Project. Click each: the box beside the list shows
   the tree it makes (Asset-Shot: `Assets` with `Characters`, `Props`, `Environment`,
   `Vehicles`, then `Shots`, and the `main` task with TM4's eleven categories) and its
   settings, which fill the boxes below. Click **Empty Project** again for this walk-through:
   the steps below build the asset and the shot by hand.
5. Optional, **Project metadata**: every key the studio defines, TM4's project settings
   first. Tick a key to set it (typing in its box ticks it): fps `25`, resolution
   `1920x1080`, start_frame `1001`, end_frame `1100`. Try end_frame `900` first: Create
   Project says the end frame comes before the start frame. An unticked key is not set.
6. Click **Create Project**. The project opens at once, showing "MyShow", with TM4's `main`
   task in the tree (Model, Assembly, LookDev, Rig, Animation, Layout, Lighting, Fx, Comp,
   Temp, Garbage). Right-click the empty space below it, choose **Project Metadata…**: the
   values you typed are there, "Set here".
7. Click **Projects ▾** at the top, then **New Project…** again, and type `MyShow` once more:
   the dialog says `C:\TikTest\MyShow` is already a Tik Manager project. Click **Cancel**.
   A folder that has other files in it is refused the same way.

The next time, open it from **Recent projects** on the start screen, or pass the folder:
`python hub\run_hub.py C:\TikTest\MyShow`. The command line
still does the same (`tik init C:\TikTest\MyShow --name "My Show" --template empty`;
`tik templates list` shows the templates). **Projects ▾ > Save as Template…** saves an open
project's subprojects, tasks, metadata and project settings as a template. **Save for: Me**
keeps it for you (marked "yours"); **Studio** (once a studio folder is set under Settings >
User > General) puts it in `<studio folder>\templates` for everyone. **Settings > User >
Templates** and **Settings > Studio > Templates** list them with the tree each makes, and
**Rename…**, **Duplicate…** and **Delete** them (a deleted one goes to `.trash` in the same
folder). A studio can also put `.json` files in a folder named by `TIK_TEMPLATES_PATH`
(docs/schema.md, Project templates).

The studio can also give everyone a projects root, bookmarks and viewers. With a studio
folder set, open **Settings > Studio > Projects**: set **Projects root on Windows** to
`C:\TikTest`, click **Add** under **Bookmarked projects** and type `C:\TikTest\MyShow`,
then **OK**. **Projects ▾ > Set Project…** now lists `C:\TikTest` and shows MyShow on the
right, marked "From the studio". Remove the bookmark with **-**: it stays removed even
though the studio has it (**Use the studio's** brings the studio's back). The same goes for
**Settings > Studio > Viewers**: your own viewer under Settings > User > Viewers comes first.
A new computer can be given the studio by the installer:
`TikManager5-<version>-win-x64-setup.exe /STUDIO="\\server\tik_studio"`, or
`tik defaults set --studio \\server\tik_studio`; `tik defaults show` says which studio
applies and why.

Now build an asset and a shot, the way you would in Tik Manager 4. Every action is in the
right-click menu of the tree and in the buttons above it (**+ Subproject**, **+ Task**,
**Edit**, **Delete**). In each dialog, type the name and click **Create**; a mistake (an
empty name, a `/`, a name that is already taken) is shown in red inside the dialog.

1. Click **+ Subproject**. Name: `Assets`. Click the **global** chip. Click **Create**.
2. Right-click **Assets** and choose **New Subproject**. Name: `Hero`, type **asset**.
   **Create**.
3. Right-click **Hero** and choose **New Task**. Name: `model`. Click the **+ Model**,
   **+ Rig** and **+ LookDev** chips (or type a category name and click **Add**).
   **Create**. The task appears under Hero with its three categories.
4. Right-click the empty space below the tree rows and choose **New Subproject**. Name:
   `Sequences`, type **global**. Then right-click **Sequences** > **New Subproject**:
   `SEQ010`, type **sequence**. Then right-click **SEQ010** > **New Subproject**: `SH010`
   (the type is already **shot**).
5. Right-click **SH010** > **New Task**. Name: `anim`, chips **+ Layout** and
   **+ Animation**. **Create**.

Try the editing too:

- Right-click **Hero** > **Edit Subproject…** to rename it or change its type. Renaming
  changes the name you see; folders on disk keep their original names.
- Right-click **model** > **Edit Task…** to add, rename, delete or restore categories.
  A category can also be renamed from its own right-click menu.
- Right-click a subproject > **Delete Subproject…**. The dialog says what disappears with
  it. Nothing is deleted from disk. Tick **Show deleted** under the tree: deleted items
  come back dimmed and crossed out; right-click one > **Restore** (or the **Restore**
  button) brings it back.

Another way, from a second Command Prompt (the open hub picks the changes up by itself):

```
tik create subproject C:\TikTest\MyShow Assets/Hero --type asset
tik create task C:\TikTest\MyShow Assets/Hero/model --categories Model,Rig,LookDev
tik create subproject C:\TikTest\MyShow Sequences/SEQ010/SH010 --type shot
tik create task C:\TikTest\MyShow Sequences/SEQ010/SH010/anim --categories Layout,Animation
tik info C:\TikTest\MyShow
```

`tik info` prints a summary: one project, a few subprojects, two tasks and five
categories. `tik rename`, `tik delete` and `tik restore` edit by path the same way, for
example `tik rename C:\TikTest\MyShow Assets/Hero Heroine`.

To try browsing several places at once (TM5-157): Ctrl-click two subprojects in the
tree. The middle pane lists the works of both subprojects' tasks, each row with its task
and category, its version count and who made it. Click **+ Task**, type `fx` and
**Create**: each of the two subprojects gets an `fx` task. Try again with a name one of
them already has: the dialog names that subproject and nothing is created anywhere. Click
the empty space under the tree and choose **New task at the project root...** for a task
directly under the project. Tick **Everything below** and click a top subproject to see
the works of every task under it. Type in the filters above the tree, the works and the
versions (notes and authors match too), toggle **Mine**, and pick a sort; reopen the hub
and the sort and chips are as you left them.

To try the dialogs' checks (TM5-158): in **+ Subproject**, type `SH0030?`: the dialog says
under the name that it cannot contain `?` and **Create** stays grey. Pick a type: the line
under it says what the type drives. Click **Set its metadata now** to give the new
subproject its own fps or frame range before it exists. **Edit Task** shows how many works
each category holds and asks before removing one that has works. Close a dialog after
typing notes: it asks before throwing them away. In **Settings > Publishing**, set **Notes
are required** to `always` and **Shortest notes** to `10`: every save and publish dialog
holds its button until the notes are that long, and the engine refuses shorter ones from a
DCC or the command line too. In **Projects > Set Project...**, select a folder that is not
a project yet and click **Make This Folder a Project...**: New Project runs on it and its
files stay where they are (a drive, your home folder or a folder inside another project
are refused).

To try Open folder and Copy (TM5-159): right-click a subproject, a task or a category in
the tree, a work, or a version: each has **Open folder** (Explorer opens it; a folder not
on disk yet opens the nearest one and says so) and **Copy** with Folder path, Path in the
project, Id and tik:// link (a work version adds File path, a publish version each
element's path). Rename `Hero` to `Heroine` and **Open folder** still opens
`Assets\Hero`. Each element of a publish version has a **Copy** button beside **View**.
From a terminal, `tik path C:\Projects\MyShow Assets/Hero/model` prints the same folder
(`--file`, `--id`, `--link`, `--json`, `--version N`).

To try the version Info view (TM5-160): pick a version and click **Info** beside its number
(or right-click it, **Info...**). It shows who saved it, on which workstation, with which
application and version, when (the writer's clock, and that writer's change number), every
field of the record (meta.tm4 for an imported TM4 version), the History tab with every
note, delete, live and promote, and the Links tab. **Copy as JSON** copies all of it for a
support ticket. Right-click an old work version and pick **Continue from This Version...**:
the dialog shows the number it will get; the new version is a copy of the old file, and its
Info says "continued from" the old one.

To try moving and duplicating (TM5-171): right-click `Assets / Hero / rig` and pick **Move
to...**, then `Assets / Lantern`: rig shows under Lantern (its tooltip says it was moved)
and its scene file is still under `Assets\Hero\rig`; save a new version and it lands there
too. Drag a subproject onto another to move it the same way (a confirm asks first).
**Duplicate...** on `Hero` makes `Hero_copy` with the same tasks, categories and metadata,
and no works. Drag a category above another in its task, or use **Move Up** / **Move
Down**: the order holds after a refresh and on every machine. From a terminal: `tik move
ROOT Assets/Hero/rig Assets/Lantern` and `tik duplicate ROOT Assets/Hero Assets Villain`.

To try the remembered layout and the shortcuts (TM5-161): drag the pane dividers, pick
**View > Compact**, expand a few tree nodes, tick **Show omitted**, then close and reopen
the hub: it comes back as you left it (the expanded nodes and toggles per project, by the
project's id, so a remapped drive resumes too). Unplug a second monitor the hub was on
and reopen it: the window comes back on the screen you have. **View > Reset the Layout**
undoes it all. Press **F1** for the shortcut list and **Ctrl+K** for every command (F5
refresh, Ctrl+F find, Ctrl+I version info, Ctrl+E open folder, Ctrl+Shift+C copy path,
Delete deletes the selection after its confirm, Ctrl+S increments in a DCC). With a fresh
`%APPDATA%\Tik\hub.json` (rename yours), the start page shows **Set up Tik Manager**
beside Open a project: the projects folder, the studio folder and how people are known,
each skippable.

To try Help (TM5-162): open **Help > About Tik Manager** for the versions, then **Help >
Copy Diagnostics** and paste into Notepad: hub, engine, Python, PySide6, Windows, the
project and the last log lines. **Help > Show Log Folder** opens
`%LOCALAPPDATA%\Tik\logs` with `hub.jsonl` (and `maya.jsonl` once Maya has started the
sidecar). **Help > Check for Updates...** says the check is off and fetched nothing; with
the network unplugged, click **Turn On the Update Check**: it says it could not reach the
feed, and the hub keeps working. To try a studio rollout, put a `feed.json` like
`{"approved": "5.1.2", "releases": [{"version": "5.1.2", "installer": "\\\\server\\tik\\TikManager5-5.1.2.exe", "sha256": "<its hash>"}]}`
in the studio folder and set **Settings > Updates > Feed** to it: the dialog says "Your
studio approved 5.1.2"; **Download Installer** keeps the file only when its SHA-256
matches. **Help > Save Diagnostics...** writes a zip to attach to a report.

Under the search bar a row of chips says, in words and colour, which project is open
(click it to copy its path), the studio, the production tracker, the version-number relay
and who you are; click one to open its settings. **Help > Colours and Badges** lists what
each colour means: green live, cyan good to know, gold promoted, amber worth a look, red
broken or gone, grey off.

## Step 6: Bring a file in and edit works and versions

You don't need a DCC for this step. It uses Tik Manager 4's **New Work from File**: any
file is copied into the project as version 1 (`v001`) of a work. The original stays where
it is.

1. Save any Maya file (or make an empty text file named `layout_blocking.ma`) in
   `C:\TikTest\incoming`.
2. In the hub, click **SH010 > anim > Animation**. The works list is empty. Click
   **+ Work from File** at the top right of the middle panel, or right-click the empty
   works list > **New Work from File…**. You can also drag the file from File Explorer onto
   the works list.
3. **Browse…** to the file. The DCC is picked from the extension (`.ma` is **maya**; files
   no DCC opens become **standalone**). Type the name `blocking`, or click the
   **Use "layout_blocking"** chip to take the file's name. The line under the name shows
   the TM4 work name: `anim_Animation_blocking`. Type a note, then click **Create**. The
   work appears with `v001` selected and your note under **NOTES**. Bringing in another
   file under the same name adds `v002` to that work, and the button reads
   **Add version**.
4. Right-click the work for **Rename Work…**, **Delete Work…**, **Open Folder** and
   **Copy Path**. A rename changes only the name you see. A name with `/` or `?`, or one
   another maya work here already has, is refused in red inside the dialog. **Delete
   Work…** asks first and says how many work versions and publish versions disappear with
   it. Nothing is deleted from disk. Tick **Show deleted** under the tree to see the work
   dimmed and crossed out. Right-click it > **Restore Work**.
5. Right-click a version > **Edit Notes…**. The dialog keeps a history: the notes it was
   saved with, then each edit, with who made it. The version shows the latest edit and an
   **edited** badge. The same menu has **Delete Version…** (Show deleted brings it back
   with a **Restore** button), **Open Folder** and **Copy Path**.

Each of these is also on the keyboard: **F2** renames the selected work, and **Delete**
asks to delete the selected work or version.

To open the hub again later, run the same `python hub\run_hub.py` line from Step 5.

**Without Maya:** the hub's sample builder makes a whole demo project with works,
versions, thumbnails and publishes, and can then act as an artist's Maya on one work. From
`C:\tik-manager5`, after the two "every time" lines from Step 4:

```
python hub\pytests\sample_project.py build C:\TikTest\Demo
python hub\run_hub.py C:\TikTest\Demo
```

The first line prints ids; `anim_work_id` is the work `anim_Animation_main`. With the hub
still open, run this in the first window, using that id:

```
python hub\pytests\sample_project.py dcc C:\TikTest\Demo ANIM_WORK_ID
```

That is what Maya's **Increment Version** and two **Publish Scene** clicks would do. The
open hub shows the new version and the two publish versions within a second or two.

### Publish versions: Set Live and Promote

Open the **Publish** tab of a category whose work has publishes (after Step 8, or in the
demo project, **Sequences > SEQ010 > SH0010 > anim > Animation**). Each publish version
shows its badges: a green **● live** on the one that loaders take by default, and a
yellow **★ promoted** on the approved one. Right-click a publish version (or use the
buttons above its details):

- **Set Live** moves live to it, backwards too. The next publish moves live on again.
- **Promote** marks it as the approved one.
- **Edit Notes…**, **Delete Version…**, **Open Folder**, **Copy Path**. A deleted publish
  version cannot be live or promoted. If it was, loaders fall back to the newest one
  that is not deleted.

Every change shows in other open hubs (a second hub, or a colleague's) within a second or
two, without clicking **Refresh**.

### Every dependency of a version

In the demo project, open **Sequences > SEQ010 > SH0020 > anim > Layout**, the
**Publish** tab, and click **Dependencies...** in the details. **Uses** and **Used by** are the tree;
**All dependencies** lists every version the layout reaches, each once, with its files
under it (here the hero model v001, behind v002). **Copy file list** copies the full path
of every file the layout and its dependencies need; paste it in Notepad to check. The same
from the command line:

```
tik deps closure C:\TikTest\Demo PUBLISH_VERSION_ID --files
```

Anything brought in through Tik Manager is recorded this way, in any DCC or none; a file
you bring into a scene by hand from outside the project is not.

## Step 7: Set the frame rate, frame range and resolution (metadata)

As in Tik Manager 4, the project and every subproject and task carry **metadata**: `fps`,
`start_frame`, `end_frame`, `resolution` and more, plus any key you add. Whatever you set
on the project applies to everything below it, until a subproject or task sets its own
value. Use the project from Step 5.

1. Right-click the empty space below the tree rows and choose **Project Metadata…**. Click
   the **+ fps**, **+ start_frame** and **+ end_frame** chips. Each comes with Tik Manager
   4's default (24, 1001, 1100). Change **fps** to `25` and click **Save**.
2. Click **SH010** in the tree. The box in the middle lists what it uses: `fps 25`,
   `start_frame 1001`, `end_frame 1100`, each "from My Show".
3. Right-click **SH010** > **Edit Metadata…**. The values from above are greyed out, with
   "Inherited from My Show" under each. Click **Override** next to **end_frame**, type
   `1050` and click **Save**. A value the key can't take (for example `soon` for a frame)
   is shown in red inside the dialog.
4. Click **anim** under SH010: it now shows `end_frame 1050` "from SH010". **Hero** and its
   tasks still show 1100 from My Show.
5. To add your own key, type a name and a value under **Add a key** (for example `look` and
   `night`) and click **Add**. **Edit Subproject…** has the same metadata section.
6. To undo the override, open **Edit Metadata…** on SH010 again and click **Reset** next to
   **end_frame**, then **Save**. SH010 and anim use the project's 1100 again.

7. Settings forms keep values in range and show only what applies. Open **Settings >
   Project > Preview**. Scroll the page with the mouse wheel over the combo boxes and
   number fields: nothing changes until you click a field. **CRF value** takes 0 to 51
   only. Set **Format** to `image`: **Video codec** and **CRF value** disappear (they only
   matter for a converted video). Tick **Viewport as it is**: the viewport options
   (Display appearance, Show grid, the gates) disappear; tick **HUDs as they are** and the
   HUD options go too. Set **Thumbnail resolution** to `320 x 180` and **Thumbnail display
   ratio** to `1:1`, click **OK**: the versions list draws square thumbnail frames, and a
   thumbnail you replace from a file (right-click a version > Replace Thumbnail) is scaled
   to fit 320 x 180. In **Settings > Project > Metadata**, give a key a **Range** such as
   `1..` and a value below it is refused (`fps` already refuses 0).

When you save a **new work** from Maya (Step 8), the scene takes the fps, frame range and
resolution its task uses.

From a Command Prompt, the same by path (`/` is the project):

```
tik metadata set C:\TikTest\MyShow / fps 25
tik metadata set C:\TikTest\MyShow Sequences/SEQ010/SH010 end_frame 1050
tik metadata show C:\TikTest\MyShow Sequences/SEQ010/SH010/anim
tik metadata unset C:\TikTest\MyShow Sequences/SEQ010/SH010 end_frame
```

`tik metadata show` prints each value and where it comes from.

## Step 8: Save and publish from Maya (optional)

Needs **Maya 2025 or newer**. Maya 2024 and older use a Python that is too old for now.

1. Open a new Command Prompt, run the two "every time" lines from Step 4, then tell Maya
   which project to use and start it. Change `2025` if you have a different version:

   ```
   set TIK_PROJECT_ROOT=C:\TikTest\MyShow
   "C:\Program Files\Autodesk\Maya2025\bin\maya.exe"
   ```

2. In File Explorer, open `C:\tik-manager5\bridge\tik_bridge\maya_setup`. Drag
   **dragAndDropMe.py** into Maya's 3D viewport. A message says Tik Manager is installed, and
   a **Tik Manager** menu and shelf appear. You only do this once.
3. Make something simple, like a cube.
4. Choose **Tik Manager > Panel**. In the panel:
   - **Save New Work**: pick `Assets / Hero / model / Model`, keep the name `main`, then
     confirm. This saves version 1 (`v001`). The scene first takes the fps, frame range
     and resolution from Step 7; the panel lists what it set.
   - Move the cube, then click **Increment Version**. This saves `v002`.
   - Click **Publish Scene**. This makes the first publish version.
5. Go back to the hub, click **Refresh**, and open **Assets > Hero > model > Model**. You
   should see the work `model_Model_main` with `v001` and `v002` (with thumbnails), and a
   publish version on the **Publish** tab. While Maya has the file open, the hub shows
   "open by" your name.
6. In the hub, select `v001` and click **Open in Maya**. Maya opens that file. If the hub
   can't find Maya, set its path in the hub's **Settings**.
7. Publish without opening Maya. Close Maya, then in the Command Prompt run (use the work
   name you saw in the hub, or the path of its `v002` scene file):

   ```
   tik publish C:\TikTest\MyShow\Assets\Hero\model\Model\maya\model_Model_main\model_Model_main_v002.ma --notes "from the command line"
   ```

   It says `Publishing in mayapy.exe (maya)...`, then prints Maya's start-up lines and
   `Published model_Model_main v002 ...`. Refresh the hub: the **Publish** tab has the new
   publish version with your notes. If it says no `mayapy` was found, add
   `--python "C:\Program Files\Autodesk\Maya2025\bin\mayapy.exe"`.
8. In the hub opened from Maya, click **Tools** in the bar at the top. **Scene > Set FPS...**
   and **Set Frame Range...** show what they would change and ask first; **Apply Project
   Settings...** does fps, frame range and resolution at once. **Inputs > Reload All
   References** reloads every reference (TM4's extension). A studio adds its own tools as
   Python files in `<studio folder>\plugins\maya\extension` (see
   `tik_manager5.plugins.Extension`); they appear in the same menu.
9. Launch Maya from the hub instead: close Maya, open **Settings > Project > Launch
   Profiles**, type `maya` and click **Add**. Set **Version** to `2025` (your version),
   click **Environment...**, add a line such as `MY_TEST=hello`, then **OK** and **Apply**.
   Select the `model` task and click **Launch** (above the works) and pick the profile. Maya
   starts with no scene; after a moment the hub shows the Maya bar and its title says Maya,
   without clicking Tik Manager in Maya. In Maya's Script Editor,
   `import os; print(os.environ["MY_TEST"], os.environ["TIK_TASK_ID"])` prints `hello` and
   the task's id. Close Maya: the hub's Maya bar goes away and it keeps working on its own.

## Step 9: Try a Tik Manager 4 project (optional)

**Use a copy of the project, not the original.** The import adds a hidden `.tik` folder
next to your files; it never moves or changes your files.

1. Copy a TM4 project folder, for example to `C:\TikTest\TM4copy`.
2. In the hub, click **Import TM4 Project…** on the start screen (or **Projects ▾ > Import
   TM4 Project…** while a project is open).
3. Click **Browse…** and pick `C:\TikTest\TM4copy`. The preview runs by itself (or type the
   path and click **Preview**): it writes nothing and shows what the import will make, as
   counts (subprojects, tasks, categories, works, work versions, publishes, publish versions,
   people), and every problem it found in plain words. "left out" problems are not imported;
   "warning" ones are imported with a note. Pick a folder that is not a TM4 project to see it
   refused.
4. The grey text says where the TM5 project goes: the same folder, with its records in
   `C:\TikTest\TM4copy\.tik`. Click **Import**. A progress bar counts the records; the
   project opens when it is done, with TM4's tree on the left.
5. Open **Import TM4 Project…** again on the same folder: the preview says everything is
   already imported. After more work in TM4, importing again brings over only what is new.

The same from the command line:

1. First, a dry run. It only reports what it would do and writes nothing:

   ```
   tik import-tm4 C:\TikTest\TM4copy --dry-run
   ```

2. If the report looks right, import it, then open it in the hub:

   ```
   tik import-tm4 C:\TikTest\TM4copy
   python hub\run_hub.py C:\TikTest\TM4copy
   ```

If your TM4 project keeps its database in a separate folder, add
`--database "path\to\tikDatabase"` to both import commands (the hub's dialog expects
`tikDatabase` inside the project folder).

## Step 10: The yellow warning triangle (optional reading)

You will only see this when two people change the same thing at nearly the same moment, on
machines whose shared project folder had not caught up yet (Dropbox, a slow network drive).
Say Anil renames shot `SH010` to `SH011` while Arda renames it to `SH010A`. Neither change is
lost: both are kept, the hub shows one of them, and it puts a small yellow triangle next to
that shot (in the tree, the works list or a version, wherever the change was).

1. Point at the triangle. The tooltip says what happened in plain words, for example:
   "Renamed to “SH011” by anil and to “SH010A” by arda at the same time; showing “SH011”."
   Clicking the item shows the same sentence in a yellow box with a **Resolve…** button.
2. Click **Resolve…** (or right-click the item > **Resolve Conflict…**). The dialog lists each
   value with who made it; the one shown now is ticked. Pick the one to keep and click
   **Keep**. The triangle goes away, for everyone, once their hub refreshes.
3. Below the tree, "1 conflict needs a decision" counts them; click it to jump to the next one.
   In a Command Prompt, `tik conflicts C:\TikTest\MyShow` lists them too.

Changing the same thing again (renaming it, editing the notes...) also settles it: a change
made after seeing both values always wins.

## Step 11: Link a Kitsu project (optional)

If your studio tracks its work in Kitsu, Tik Manager can copy its assets, shots and tasks
into the project and tell Kitsu about each publish, as Tik Manager 4 does. It only adds:
nothing is ever deleted, in Tik Manager or on Kitsu.

No Kitsu server to try it on? The source code has a practice one (not in the installer). In a
new Command Prompt, after the two "every time" lines from Step 4:

```
python tests\trackers\fake_kitsu.py
```

It prints an address such as `{"event": "ready", "url": "http://127.0.0.1:52817"}`. Keep that
window open while you try this; close it to stop the server. Its login is
`arda@studio.test`, password `sintel-2026`, and it has a project called **Sintel Shorts**.

1. Open your project in the hub (Step 5) and click **Project Settings** at the top right.
2. Under **PRODUCTION TRACKER**, type the Kitsu address (for the practice server, the `url`
   it printed), your Kitsu email and password, and click **Connect**. A wrong password
   says so in red. A right one says who you are logged in as.
   Your login is saved on this computer only, never in the project. Each person logs in
   once on their own machine. Tik Manager keeps the session Kitsu opened, never your
   password, in Windows' own protected storage (DPAPI). To check: open
   `%APPDATA%\Tik\trackers.json` in Notepad. It must not contain your password or any
   token, only `"store": "dpapi"` and a long `blob`. Close and reopen the hub: Connect
   works without typing anything. **Sign out** (right of Connect) forgets it, and the
   login fields come back.
3. Pick the Kitsu project, and optionally type the status a publish should set, for example
   `Waiting For Approval`. Click **Save**. A **Sync with Kitsu** button appears at the top.
4. Click **Sync with Kitsu**. The window lists everything it would add, with a **+** in front
   of each line, and anything it is leaving alone. Nothing has changed yet. Click
   **Apply** to add them.
5. The tree now has **Assets** and **Shots**, with a small blue **Kitsu** badge on everything
   that came from Kitsu. Point at a badge to see what it is linked to. Right-click a shot
   and pick **Open in Kitsu**: your browser opens that shot's page in Kitsu (for the
   practice server the page itself does not exist, but the address ends in the shot's id).
   A publish version's menu and a work's menu (**Open the Category in Kitsu**) have it too. Shots get their
   frame range from Kitsu: click a shot and look at its metadata.
6. Rename something in Kitsu (for the practice server you can skip this), then click **Sync
   with Kitsu** again. The rename shows as one change. After **Apply**, the hub shows the
   new name, and the folder on disk keeps the old one.
7. Publish from Maya (Step 8) in a category under **Assets** or **Shots**. The panel's
   message ends with "Kitsu: Posted to Kitsu", and the task in Kitsu gets a comment. If
   Kitsu can't be reached, the publish still works. The message says the post will be
   retried, and **Apply** in the next **Sync with Kitsu** sends it.

The same works in a Command Prompt: `tik tracker status C:\TikTest\MyShow`, then
`tik tracker sync C:\TikTest\MyShow --dry-run`.

**ftrack or Flow Production Tracking instead?** Pick **ftrack** or **Flow Production
Tracking** at the top of **PRODUCTION TRACKER**. The boxes change: ftrack asks for the
server address, your ftrack user name and your API key; Flow asks for the site address, a
script name and the script's key. Everything else above is the same, and the badge and the
button say **ftrack** or **Flow**. A publish makes a version and a note on the tracker task.
Practice servers for both are in the source code:
`python tests\trackers\fake_trackers.py --tracker ftrack` (user `arda`, API key
`ftrack-key-3c1d9e`) or `--tracker flow` (script `tik_pipeline`, key `flow-key-9d2e41`).

**Flow with your browser (SSO).** A Flow site where people sign in through the browser
needs no script: pick **Flow Production Tracking**, type the site address and click **Sign
in with browser**. Your browser opens Flow's page asking to approve Tik Manager; approve
it, and within a few seconds the hub says **Connected as** you. On the practice Flow server,
the page that opens just says "Approved" (there is nothing to click). From a Command Prompt:
`tik tracker login --tracker flow --url <address> --web`. Signing in to a real Flow site
this way has not been tried yet; please report what happens.

## Step 12: See and pick publish workflows (optional)

A publish workflow says which checks and exports a publish runs, in what order. TDs write them
as small JSON files; the hub shows them and lets you pick one.

1. In a Command Prompt, write a starter workflow: `tik workflow init C:\TikTest\MyShow anim`.
2. In the hub, click **Project Settings**, then **Publish Workflows…** (or right-click the
   tree's empty space). Each workflow is listed with its steps in order, said in words
   ("runs after frame_range only", "only when the category is Animation"). Problems found
   in a file show in yellow (a warning) or red (an error: publishes using it stop).
   Without any file, publishes use the built-in default, as before.
3. Right-click a category (or a task, subproject) and pick **Publish Workflow…**. The top
   says which workflow its publishes use and why. Click a workflow's name, then **Save**.
   **Reset to inherited** takes the choice away again.
4. After publishing from Maya (Step 8), click the publish version on the **Publish** tab:
   **MADE BY WORKFLOW** lists the workflow and each step's plugin version.

### Write and test a plugin (optional)

1. In a Command Prompt, write a starter check into the project:
   `tik plugins new validator no_todo --scope project --project C:\TikTest\MyShow`.
   It says `Wrote C:\TikTest\MyShow\.tik\plugins\no_todo.py`. Open that file in a text
   editor: every line you may change has a comment.
2. Try it on any file:
   `tik plugins test no_todo C:\TikTest\brief.txt --project C:\TikTest\MyShow`. It prints
   `No todo (validator v1, project): OK` and `All good.`
3. In the hub, open **Projects > Plugins...**. Every validator, extractor, ingestor and hook
   is listed with where it comes from (Tik Manager, Studio, Project, User), its version and
   its DCCs. **No todo** shows with the scope **Project**. Click it to see its file.
4. Make the file broken: add a line `import nothing_here` at the top and save it. Click
   **Refresh**: the header says `1 did not load`, and **Load errors** lists the file; click
   it to read the error. Remove the line again.
5. **New Plugin...** in the same window writes a template the same way: pick a kind, a name,
   a DCC and a folder, then **OK**.

## Step 13: The studio's inbox and a freelancer's seat (optional)

Freelancers never publish straight into the project: their publish arrives in the studio's
**Inbox**, quarantined, until someone in the studio validates and accepts it. Setting up a real
gateway is in docs\installing.md ("Running a gateway"); for a try-out, the source code makes
a practice project with a real gateway and two freelancers who already submitted work. In a
Command Prompt (after the two "every time" lines from Step 4):

```
python hub\pytests\sample_project.py build C:\TikTest\Inbox
python hub\pytests\sample_project.py inbox C:\TikTest\Inbox C:\TikTest\InboxGateway
python hub\run_hub.py C:\TikTest\Inbox
```

1. Click **Settings** (top right). Under **INBOX PLUGIN FOLDERS** type
   `C:\TikTest\InboxGateway\plugins` and click **Save**: these are the studio's checks that
   **Validate** runs over a freelancer's files.
2. The top bar shows **Inbox 3**. Click it. The list shows the three submissions, who sent
   each one, for which shot, task and category, and a badge: **validated** or **quarantined**.
3. Click Bob's submission, then **Validate**. It fails, in words: "frame_range: The cache
   stops at frame 1090; the shot ends at 1096." **Accept** stays greyed out.
4. Click Jane's **v002**, then **Reject…**. Clicking **Reject** with an empty reason says a
   reason is needed. Type one and click **Reject**: the badge turns red with your reason.
5. Click Jane's **v001** (validated) and **Accept**. It turns **live**. Click **Show publish
   version**: the hub jumps to it on the **Publish** tab, and it says "Submitted by Jane Doe
   through the inbox".
6. Close the inbox and click the task **anim** under **SH0010**: **ASSIGNED TO ANIM** shows
   Jane's seat and what it may do.

Now be Jane, the freelancer. Keep the hub open or close it. In a second Command Prompt (the
two "every time" lines first) start her studio's gateway and leave the window open:

```
python hub\pytests\sample_project.py gateway C:\TikTest\InboxGateway
```

In a third Command Prompt (the two "every time" lines first), open Jane's sandbox as her:

```
set TIK_SEATS_CONFIG=C:\TikTest\InboxGateway\seats.json
python hub\run_hub.py C:\TikTest\InboxGateway\jane-sandbox
```

7. A blue banner says "Working as Jane Doe for Demo Show — only your assigned tasks are
   shown", with **Studio gateway connected**. Her submissions are listed with their states:
   v001 **live**, v002 **rejected** with your reason. The tree has only her shot; there is no
   **Inbox** button.
8. Close the gateway's window (or press Ctrl+Z, then Enter, in it). Reopen Jane's sandbox:
   the banner says the gateway is unreachable and shows the states as last pulled.

## Step 14: Make a studio and bind projects to it (optional)

A studio folder holds what every project of the studio shares: settings, templates and, later,
people and roles (TM4's commons folder). Tik Manager 5 never turns a folder into a studio by
itself, so a mistyped path cannot become a new, empty studio.

1. Make an empty folder, `C:\TikTest\Studio`.
2. In the hub, click **Settings**, then **User > General**. Set **Studio folder** to
   `C:\TikTest\Studio` and click **Apply**. The left side now shows **Studio** with one page,
   **Studio**: "Not a studio yet". No `.tik-studio` folder was made.
3. Type `Studio X` next to **Create studio here** and click it. The page shows the name, a
   six-character studio id and "Online", and the studio's settings pages appear under it.
4. Close Settings. The top bar shows a chip **Studio X · <id>**; hover it for the folder and
   the full id. Click it to come back to this page.
5. In a Command Prompt: `tik studio show` prints the same studio. Close the hub, rename the folder in
   Explorer and open the hub again: the chip says **Studio offline**. Rename it back.
6. Click **New Project**. Under **Studio**, **Bind to Studio X** is ticked: create a project
   `Locked`. Create a second one, `Mine`, with the box unticked (a personal project).
7. Open `Locked` and hover the chip: "Studio X: it accepted this project". In a Command
   Prompt, `tik studio show --project <the Locked folder>` says the same.
8. Pretend to be another machine: rename `C:\TikTest\Studio` to `C:\TikTest\StudioMoved`,
   then in **Settings > User > General** clear **Studio folder** and delete
   `%APPDATA%\Tik\studios.json`. Open `Locked` again: a banner says it is bound to Studio X,
   which this machine does not know, and nothing can be changed (New Task is refused).
   Click **Locate studio...** and pick `C:\TikTest\Mine` (or any other folder): refused.
   Pick `C:\TikTest\StudioMoved`: the banner goes and you can work again.

## Step 15: People and who you are (optional)

Tik Manager 5 knows who you are from your Windows login, the same in the hub, `tik` and
Maya. Use the studio from Step 14.

1. In a Command Prompt: `tik people whoami`. It shows your login and "a newcomer": the
   studio does not know you yet.
2. `tik people add "Your Name" --login %USERNAME%` (here `%USERNAME%` is only typing help).
   `tik people whoami` now shows **Your Name** and "bound to this studio person".
3. `set USERNAME=someone` then `tik people whoami` again: nothing changes. Tik Manager reads
   the login from Windows itself.
4. Open the `Locked` project in the hub and make a task; in Maya (Step 8) save a work version.
   In **Info** both say they were made by **Your Name**.
5. `tik people deactivate "Your Name"`, then `tik people list`: you show as "(inactive)" and
   your work is still yours. `tik people reactivate "Your Name"` brings you back.

## Step 16: Roles and greyed-out actions (optional)

Use the studio from Step 14 and the person from Step 15. A new studio starts in
**Guardrails**: Tik Manager stops mistakes, not a determined person.

1. `tik access show`. You are **Owner** on the Studio; the mode says "prevents mistakes, not
   a lock".
2. `tik people add "Test Artist" --login testartist`, then
   `tik access grant testartist lead --project <the Locked project> --at <a subproject>`.
3. In the hub open **Settings > Project > Access**: the grant is listed with its place.
   **Settings > Studio > People** lists both people; pick **Enforced** in the mode box and
   read who would lose what, then put it back without pressing Change mode.
4. Ask a colleague (or a second Windows account named `testartist`) to open the hub: the
   chip reads "Test Artist · Artist · Guardrails". Right-click another subproject: **New
   task** and **Delete** are greyed, and the tooltip says "needs Lead" and whom to ask. On
   the subproject from step 2 New task works.
5. As that account, Settings > Studio pages are read-only and say "Managed by Your Name".

## Step 17: A protected studio folder, plugin approval and History (optional)

Use the studio from Step 14 (in Guardrails).

1. `tik access acl-plan`. Read the `icacls` line; on a test share run it as an administrator
   with your own groups. Then, logged in as an artist, `tik studio check` says **Protected**.
   As yourself (an owner) it says "Not proven": that is expected.
2. Copy any TM4 validator into `<studio folder>\plugins\maya\validation`. Publish from
   Maya (Step 8): the validator does not run, and the publish lists it as "not approved by
   the studio".
3. `tik studio approve-plugins` lists it as **pending** and approves it. Publish again: it
   runs. Change one character in the file: it is blocked again until approved again.
   The hub shows the same list in **Settings > Studio > Plugin approval**.
4. In the hub's Publish tab, right-click a publish version > **Promote**, then **Roll back to vNNN**
   on an older one. Right-click > **History...** on the work: each change says who, when
   and on which computer.
5. In Explorer, open the publish version's folder: its files are **Read-only**
   (Properties). `tik verify <project>` says OK.

## Step 18: Bring a TM4 commons in (optional)

You need a TM4 commons folder (where TM4 keeps `users.json`); a copy is fine.

1. `tik studio import-tm4 C:\TikTest\tm4_commons --dry-run`. Each TM4 user is listed with
   a role and a proposed login; TM4's Admin, Experienced, Generic and Observer say
   "seeded, arrives deactivated".
2. Or in the hub: **Settings > Studio > Studio > Import a TM4 commons...**, pick the folder.
   Correct the logins in the table (yours: your Windows login) and click **Import**.
3. **Settings > Studio > People** lists them with TM4's levels as roles; the seeded accounts
   are inactive. Run the import again: nothing new is added.
4. `tik import-tm4` a TM4 project that was locked to this commons. It prints "Studio: bound to
   studio ... and accepted by it". Open it: versions saved by a TM4 user show that person's
   name; ones by Generic show "unknown (TM4: Generic)".

## Step 19: Local work (Localization) (optional)

Artists can work in a folder on their own disk (the **Local Cache Folder**) and send only
what is needed to the project folder on the share. This saves space, time and bandwidth.

1. Open your test project in the hub and click **Settings**. Under **Project**, click
   **Localization Policy** and set **Localization** to `optional`. Click **Apply**.
2. Under **User**, click **Localization**. **Local Cache Folder** already shows a folder on
   this machine (`%LOCALAPPDATA%\Tik\files`) and how much space is free. The options below
   it are greyed out.
3. Type `C:\Users\<you>\Dropbox\tik` into **Local Cache Folder** and press Tab: a red
   sentence says it is inside a Dropbox folder. Clear the field again.
4. Set **This project** to **On for this project**: Cache Work Files and the rest turn on.
   **Cache Publish Files** stays greyed out: the project's policy keeps publishes at the
   studio. Click **OK**.
5. In a Command Prompt: `tik local status C:\TikTest\Demo` prints "Localization: on", every
   localization setting and where its value comes from.
6. In Maya, click **Save New Work** in the Tik Manager panel. The panel says "Saved ... v001
   on this machine (not sent to the studio)." and the scene line ends with "on this machine
   (not sent)". The file is under `%LOCALAPPDATA%\Tik\files\Demo-...`, not in
   `C:\TikTest\Demo`.
7. Click **Send to Studio**. The panel says "Sent v001 to the studio." and the button goes
   away. The file is now in `C:\TikTest\Demo` too. Clicking it again (or running
   `tik local send C:\TikTest\Demo --all`) copies nothing twice.
8. Click **Publish Scene**. The publish appears at the studio only when it is complete: the
   package is extracted on this machine first and copied over, checked, in one step.
9. Optional, Cache Publish Files: in **Project > Localization Policy** tick **Cache Publish
   Files**, then in **User > Localization** tick **Cache Publish Files** too. Publish again:
   the panel says "It is on this machine (not sent to the studio)." and the hub does not make
   it live. Run `tik local send C:\TikTest\Demo --all`: the publish arrives and goes live.
10. What teammates see (needs a second Windows user or machine with its own Local Cache
    Folder, sharing `C:\TikTest\Demo`): save a work version there without sending it. In
    your hub the tree says "1 not sent" next to the task, the version row has an orange
    "On <their machine> (not sent)" badge (hover it: it says who has it and whether their
    hub is open), and the details' **Open** button is greyed out with the reason. The hub
    selects the newest version you can open. Click **Ask to Send...**, type a note, click
    **Ask**: their hub shows "<you> asked for ... v00N" with a **Send** button. **?** next to
    **Not sent** explains every badge; **Not sent** lists only works with unsent versions.
11. Local Files: right-click a work in the hub and click **Make Available Locally**. The
    status line says how many files were copied to this machine. Click **Local Files** in the
    header: **On this machine** lists each copy ("pulled", "local" or "sent") with its size.
    Click **Verify**: "Every local copy is intact." Open **Free Local Space**: the copies the
    studio holds are ticked with "the studio has the same file (verified)"; your unsent
    versions are greyed out with "send it first". Click **Remove N (...)**: the files go from
    `%LOCALAPPDATA%\Tik\files\Demo-...` and nothing changes in `C:\TikTest\Demo`.
    **Unsent Work** lists, per artist and machine, what was never sent. The same from a
    Command Prompt: `tik local clean C:\TikTest\Demo` lists, `--apply` removes.
12. Background sends: save two or three work versions in Maya without sending them. The
    hub's status bar, bottom right, says "This machine only: 3 versions, ..., oldest today"
    with **Send All (3)**. In **Project > Localization Policy** set **Warn after days
    unsent** to `1`: the sentence turns amber. Click **Send All**: it reads "Sending to the
    studio: NN% (3 to go)" and then the status line says "Sending finished.". Turn on
    **Auto-send latest** and save again in Maya: within half a minute the hub sends it.
    Close Maya right after a save: Maya sends it as it closes (up to half a minute); if
    you close Maya with the Task Manager instead, `tik local jobs C:\TikTest\Demo` shows
    the job, and the hub (or `tik local run C:\TikTest\Demo`) finishes it a minute later
    with no half-copied file left in `C:\TikTest\Demo`.

---

## If something goes wrong

- **"python" or "tik" is not recognized:** you are in a new Command Prompt. Run the two
  "every time" lines from Step 4.
- **The hub says it can't start the engine:** check the `--python` path in Step 5 points at
  `C:\tik-manager5\.venv\Scripts\python.exe`.
- **Maya says to open a scene inside a Tik Manager project:** Maya was started without the
  `set TIK_PROJECT_ROOT=...` line. Close Maya and start it again as in Step 8.
- **The Maya panel says there are no categories:** create a task first (Step 5).
- **A yellow warning triangle next to a name or version:** two people changed it at the same
  time. Step 10 explains it; **Resolve…** picks the value to keep.
- **Kitsu says "wrong login or password" or "Could not reach Kitsu":** check the address
  in **Project Settings** (Step 11). For the practice server, its window must still be open.
- **Anything else:** copy the full error text, or take a screenshot, and send it in the
  project thread.

To start over, delete `C:\TikTest`. To remove everything, also delete `C:\tik-manager5`,
and in Maya delete `tik_bridge.mod` from `Documents\maya\modules`.
