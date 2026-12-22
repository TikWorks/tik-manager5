# Overview

If you have ever opened a folder and found `bolt_final_v3_FIX_jane.mb`, you know the
problem Tik Manager solves.

You save from inside Maya, Blender, Nuke or whichever application you use. Tik Manager
picks the folder, the file name and the version number, and remembers who saved it, when and
why. When something is ready for others, you **publish** it, and they load that instead of
guessing which file is the right one.

## The whole idea

```{tik-diagram} loop
```

That is all an artist needs to know on the first day:

- **Save** as often as you like. Every save is a new version, and none of them replaces another.
- **Publish** when others should have it. It is checked first, then frozen.
- **Use** what others published. Tik Manager tells you when there is a newer one.

## One window

There is one Tik Manager window, called the **hub**. You can run it on its own to look
around a project, or open it from the **Tik Manager** menu of your application (your *DCC*),
where it can also save, open and publish the scene in front of you.

```{figure} /images/dcc/blender-hub.webp
:alt: Blender with a robot model, and the hub open beside it

The hub opened from Blender. In every application it is the same window.
```

```{tik-diagram} one-hub
```

Nothing is hidden in a database. Your scenes and publishes are normal files in a normal
project folder, and Tik Manager keeps its notes beside them in a small folder named `.tik`.

## How a project is put together

These words are on every page and in every window, so it is worth reading them once. Here is
Bolt, the robot of our example show *The Lighthouse*:

```{tik-diagram} hierarchy
```

This is one way to do it. Here Bolt is a task, but he could as well be a subproject with several tasks in it. You
stack the pieces [the way you like to work](user_guide/layouts.md).

In the hub, the subprojects and tasks are the tree on the left, the works are in the middle,
and the versions of the selected work are beside them:

```{figure} /images/hub/publish-tab.webp
:alt: The hub with Bolt's Model category selected, one published work and its two publish versions

Bolt's model, on the **Publish** tab. Orange means works, cyan means publishes, everywhere.
```

## What you get for it

- **Nothing is overwritten.** Version 12 did not work out? Version 11 is still there, with its picture
  and its note.
- **You always know what is current.** The *live* version is marked, and scenes that use an older one
  say so.
- **You know what is in a shot.** Tik Manager records which publishes went into which scene, by
  itself.
- **Problems are caught before others see them.** A publish checks the scene and offers to fix
  what it can.
- **It is light.** There is no server to run. A folder everyone can reach is enough.

Next: [Installation](installation.md).
