# Questions people ask

## Before you start

:::{dropdown} Do I need a server?
No. A folder that everyone can reach is enough. There are two small optional programs for special cases: the
[relay](../studio/relay.md) for Dropbox and the like, and the [gateway](../studio/gateway.md) for freelancers.
:::

:::{dropdown} Can I use it alone?
Yes. You do not need a studio folder, people or roles. Make a project and go.
:::

:::{dropdown} Is there a right way to structure a project?
No. A task can be a whole character, one variant of it, or a single job. See
[Ways to structure a project](../lead/layouts.md) for what each is good for.
:::

:::{dropdown} Does it work on Dropbox, Google Drive or OneDrive?
Yes, with the [relay](../studio/relay.md), so that two people never get the same version number.
:::

:::{dropdown} What does it cost?
Nothing. It is open source, under the LGPL-3.0.
:::

:::{dropdown} Does it send anything home?
No. There is no telemetry, no account and no crash reports. Even the update check is off until you turn it on. See
[Privacy](../privacy.md).
:::

:::{dropdown} Is it finished?
It is an early release. The save, publish and use loop is tested in Maya, Houdini, Nuke, Blender and 3ds Max. The other
applications have had less time, and [each page](../dcc/index.md) says so.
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
You can [roll back](../lead/live-and-promoted.md) to an older one, so that nobody gets the new one any more. You can also
publish a corrected version.
:::

:::{dropdown} I published while a colleague did. Whose counts?
Both are there, each with its own number. The higher number is live.
:::

## Coming from Tik Manager 4

:::{dropdown} Can I keep my projects?
Yes. [Import them](../studio/migrating-from-tm4.md). Tik Manager 4 keeps working on the same project beside it, and none of its
files are moved.
:::

:::{dropdown} Do my own validators and extractors work?
Yes, as they are. Extensions with their own Qt menus need a [small port](../develop/tm4-plugins.md).
:::
