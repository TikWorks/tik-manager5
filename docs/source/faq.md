# FAQ and Troubleshooting

Short answers first. If something is not working, go straight to [Troubleshooting](#troubleshooting).

## Before you start

:::{dropdown} Do I need a server?
No. A folder that everyone can reach is enough. There are two small optional programs for special cases: the
[relay](studio_guide/relay.md) for Dropbox and the like, and the [gateway](studio_guide/gateway.md) for freelancers.
:::

:::{dropdown} Can I use it alone?
Yes. You do not need a studio folder, people or roles. Make a project and go.
:::

:::{dropdown} Is there a right way to structure a project?
No. A task can be a whole character, one variant of it, or a single job. See
[Ways to structure a project](user_guide/layouts.md) for what each is good for.
:::

:::{dropdown} Does it work on Dropbox, Google Drive or OneDrive?
Yes, with the [relay](studio_guide/relay.md), so that two people never get the same version number.
:::

:::{dropdown} What does it cost?
Nothing. It is open source, under the LGPL-3.0.
:::

:::{dropdown} Does it send anything home?
No. There is no telemetry, no account and no crash reports. Even the update check is off until you turn it on. See
[Privacy](https://github.com/TikWorks/tik-manager5/blob/main/docs/privacy.md).
:::

:::{dropdown} Is it finished?
It is an early release. The save, publish and use loop is tested in Maya, Houdini, Nuke, Blender and 3ds Max. The other
applications have had less time, and [each page](installation.md#your-application) says so.
:::

## Files

:::{dropdown} Where are my files?
In your project folder, as normal files. Right-click anything in the hub and choose **Open folder**.
:::

:::{dropdown} What happens if I stop using Tik Manager?
You keep everything. Your scenes and publishes are ordinary files in ordinary folders. You lose only the notes in
the `.tik` folder: who, when, why, and what was made from what.
:::

:::{dropdown} Can I delete the `.tik` folder?
Please do not. It holds the history of the project. Without it, Tik Manager sees a folder full of files it knows nothing
about.
:::

:::{dropdown} Can I rename or move files myself?
Not inside a project. Rename and move things in the hub, and links to them keep working.
:::

:::{dropdown} Can I move the whole project to another drive?
Yes. Paths in Tik Manager's own notes are relative to the project. Open it from its new place.
:::

:::{dropdown} Do I have to save through Tik Manager?
For a new version, yes. A normal `Ctrl+S` in your application is fine too, and saves over the version you have
open.
:::

:::{dropdown} Is this a backup?
No. It protects you from overwriting things, not from a broken disk. Back up the project folder as you would
any other.
:::

## Publishing

:::{dropdown} What is the difference between a version and a publish?
A version is for you, and a publish is for everyone else. A publish has been checked, has the formats others need, and
never changes.
:::

:::{dropdown} Can I undo a publish?
You can [roll back](user_guide/live_and_promoted.md) to an older one, so that nobody gets the new one any more. You can also
publish a corrected version.
:::

:::{dropdown} I published while a colleague did. Whose counts?
Both are there, each with its own number. The higher number is live.
:::

## Coming from Tik Manager 4

:::{dropdown} Can I keep my projects?
Yes. [Import them](studio_guide/migrating_from_tm4.md). Tik Manager 4 keeps working on the same project beside it, and none of its
files are moved.
:::

:::{dropdown} Do my own validators and extractors work?
Yes, as they are. Extensions with their own Qt menus need a [small port](developers_guide/tm4_plugins.md).
:::

:::{dropdown} Is Photoshop supported?
No, not in Tik Manager 5. Your Photoshop works still come along and open from the hub, and a new `.psd` comes in with
**New Work from File**. For painting with a menu of its own, see [Krita](installation/krita.md).
:::

## Troubleshooting

If you do not find it here, **Help > Report a Problem...** in the hub copies what we need to know and opens the
right place to tell us.

:::{dropdown} The picture of a version is blurry
Pictures are captured small, at 220 x 124, so that projects stay light. A project or a studio can
[capture them bigger](user_guide/settings.md#thumbnail-size). Versions you already have keep their picture until you
re-take it.
:::

### Installing and starting

#### My DCC has no Tik Manager menu

1. Restart the DCC. The menu appears after a restart.
2. Open a new terminal and run `tik dcc list`. It shows each application it found, and whether Tik Manager is in it.
3. If yours is listed without Tik Manager, run `tik dcc install maya` (or the name in the list).
4. If yours is not listed, it is in an unusual folder.
   [Tell Tik Manager where](studio_guide/deploy.md#an-application-in-an-unusual-place), then install again.

Cinema 4D and ZBrush have to be started once *before* you install. ZBrush 2025 and older have no Python and
cannot run it.

#### `tik` is not recognised

Open a **new** terminal: one that was open during the installation does not know it yet. On Linux and
macOS, check that `~/.local/bin` is on your `PATH`.

#### Windows or macOS refuses to start it

The build is not signed. [Installation](installation.md) shows the way around it for each system.

### Working

#### The project opens read-only

The bar at the top says why. Usually it is one of these:

- **This computer does not know the project's studio.** Click **Locate studio...** and pick the studio folder.
- **You have no role that may write.** Ask an admin of your studio. **Request access** sends them a note.

#### A button or menu item is grey

Point at it and wait a moment. It says what is missing, such as a role, a selection or an open scene.

#### My work is not in the list

- Is a box **yellow**? Then a filter is on. Clear it.
- Are you on the **Publish** tab? It shows only works that have been published. Click **Works**.
- Is the right category selected in the tree? Tick **Everything below** to see more at once.
- Was it deleted or omitted? Tick **View > Show deleted** or **Show omitted**.

#### I cannot open a version: "on another machine (not sent)"

Its author saved it on their own disk. **Ask to Send** lets them know. See
[Work on your own disk](user_guide/local_work.md).

#### "1 input behind"

Something your scene uses has a newer version. Nothing is broken. **Scene Inventory** shows which, and updates it when
*you* want.

#### An input is "not found in scene"

You brought it in, but the scene no longer has it, for example because it was merged or renamed. Tik Manager still lists
it, to be safe. If you really took it out, click **Remove** in the Scene Inventory.

#### There is no movie with my preview

Tik Manager needs ffmpeg to make one. Set it in **Settings > Project > Preview > ffmpeg path**.

#### There is no "To review" above the tree

It is shown to people who may review somewhere in the project: leads and supervisors, or everyone when
there is no studio. Ask whoever manages people for the role. Sending your own work
[for review](user_guide/review.md) needs no role.

#### I cannot approve my own version

That is on purpose: someone else approves it. A project where you work alone can allow it in
**Settings > Project > Review > Allow approving your own work**.

#### The review window shows one picture and "ffmpeg was not found"

It reads the frames of a movie with ffmpeg. Set it in **Settings > Project > Preview > ffmpeg path**.
Until then you can still write notes and decide.

#### A yellow conflict mark

Two people changed the same thing at the same moment, for example a note. The later one counts, and nothing is lost. Right-click and
choose **Resolve Conflict...** to look at both and pick.

### Publishing

#### The Publish button is grey

Look at the line beside it. Usually the notes are empty, or a check has failed.

#### A check is wrong about my scene

Tick **Ignore** and say why. The reason stays with the publish. If the check is always wrong for you, your lead or TD can
[take it out](studio_guide/categories.md) of the category or change its settings.

#### A check or an extract says "Skipped"

It is not needed for this publish, and the row says why. Nothing is wrong and nothing is waiting for you. Your lead or
TD set that up in an [advanced publish](studio_guide/advanced_publishes.md).

#### My studio's plugin does not run

**Project > Plugins...** names the reason. Most often it waits for
[approval](studio_guide/protecting.md#approve-plugins), which every change to the file needs again.

### Asking for help

**Help > Save Diagnostics...** writes a zip with the logs, your settings without any passwords, and a check of the open project.
Send it along with:

- what you did, step by step,
- what you expected, and what happened,
- the application and its version, and a picture if something looks wrong.

**Help > Show Log Folder** opens the logs themselves.
