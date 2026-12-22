# Troubleshooting

If you do not find it here, **Help > Report a Problem...** in the hub copies what we need to know and opens the
right place to tell us.

## Installing and starting

### My DCC has no Tik Manager menu

1. Restart the DCC. The menu appears after a restart.
2. Open a new terminal and run `tik dcc list`. It shows each application it found, and whether Tik Manager is in it.
3. If yours is listed without Tik Manager, run `tik dcc install maya` (or the name in the list).
4. If yours is not listed, it is in an unusual folder.
   [Tell Tik Manager where](../studio/deploy.md#an-application-in-an-unusual-place), then install again.

Cinema 4D and ZBrush have to be started once *before* you install. ZBrush 2025 and older have no Python and
cannot run it.

### `tik` is not recognised

Open a **new** terminal: one that was open during the installation does not know it yet. On Linux and
macOS, check that `~/.local/bin` is on your `PATH`.

### Windows or macOS refuses to start it

The build is not signed. [Install](../start/install.md) shows the way around it for each system.

## Working

### The project opens read-only

The bar at the top says why. Usually it is one of these:

- **This computer does not know the project's studio.** Click **Locate studio...** and pick the studio folder.
- **You have no role that may write.** Ask an admin of your studio. **Request access** sends them a note.

### A button or menu item is grey

Point at it and wait a moment. It says what is missing, such as a role, a selection or an open scene.

### My work is not in the list

- Is a box **yellow**? Then a filter is on. Clear it.
- Are you on the **Publish** tab? It shows only works that have been published. Click **Works**.
- Is the right category selected in the tree? Tick **Everything below** to see more at once.
- Was it deleted or omitted? Tick **View > Show deleted** or **Show omitted**.

### I cannot open a version: "on another machine (not sent)"

Its author saved it on their own disk. **Ask to Send** lets them know. See
[Work on your own disk](../artist/local-work.md).

### "1 input behind"

Something your scene uses has a newer version. Nothing is broken. **Scene Inventory** shows which, and updates it when
*you* want.

### An input is "not found in scene"

You brought it in, but the scene no longer has it, for example because it was merged or renamed. Tik Manager still lists
it, to be safe. If you really took it out, click **Remove** in the Scene Inventory.

### There is no movie with my preview

Tik Manager needs ffmpeg to make one. Set it in **Settings > Project > Preview > ffmpeg path**.

### A yellow conflict mark

Two people changed the same thing at the same moment, for example a note. The later one counts, and nothing is lost. Right-click and
choose **Resolve Conflict...** to look at both and pick.

## Publishing

### The Publish button is grey

Look at the line beside it. Usually the notes are empty, or a check has failed.

### A check is wrong about my scene

Tick **Ignore** and say why. The reason stays with the publish. If the check is always wrong for you, your lead or TD can
[take it out](../studio/categories.md) of the category or change its settings.

### My studio's plugin does not run

**Project > Plugins...** names the reason. Most often it waits for
[approval](../studio/protecting.md#approve-plugins), which every change to the file needs again.

## Asking for help

**Help > Save Diagnostics...** writes a zip with the logs, your settings without any passwords, and a check of the open project.
Send it along with:

- what you did, step by step,
- what you expected, and what happened,
- the application and its version, and a picture if something looks wrong.

**Help > Show Log Folder** opens the logs themselves.
