# Save

| You want to | Do this |
|---|---|
| Save a scene for the first time | **Save New Work** in the hub |
| Save your progress as a new version | **Tik Manager > New Version** |
| Keep the same version number | Save as you always do, with `Ctrl+S` in your DCC |
| Go back to an old version | Select it in the hub and click **Open** |
| Continue from an old version | Right-click it, **Continue from This Version...** |

## Save New Work

A **work** is one scene and its whole history. Start a new one when you begin something
different, not when you make progress.

Select where it belongs in the tree and click **Save New Work**.

```{image} /images/dcc/blender-save-new-work.webp
:alt: The Save New Work window over Blender
```

The name is only the short part, such as `main` or `damaged`. Tik Manager adds the rest, and
shows you the file it will write.

## New Version

**Tik Manager > New Version** saves the open scene as the next version of the same work. The
old file stays as it was.

```{image} /images/dcc/blender-new-version.webp
:alt: The New Version window over Blender, with a note
```

A good note says what changed: *Rounder boots, wider visor*. In three weeks it is the only
thing that tells version 7 from version 8.

Two people can save the same work at the same moment. Each gets their own number.

### When someone else has it open

The details of a version say who has the work open: *Jane Doe has this open in Maya*, and since when. It
is only a hint, and never stops you from opening or saving. It goes away when they close the hub or their DCC.

## Look back

Every version is in the list with its picture, note, date and author.

```{image} /images/hub/versions.webp
:alt: Two versions of a lighting work
```

Double-click one to open it. When you open an old version and save, you get a **new** version on
top. The versions in between are kept.

## Other ways to start a work

```{image} /images/hub/new-work-menu.webp
:alt: The New Work menu
```

- **New Work from File** brings in a file you already have. Dragging it onto the works list does
  the same.
- **New Work from Template** starts from a scene your studio prepared, such as a lighting rig.
- **New Work from Selection** saves only what is selected in your DCC.
- **Ingest Version**, in a work's right-click menu, saves the open scene as the next version of
  *that* work, even if it came from somewhere else.

## Before it saves

Tik Manager may stop you with a question. For example, the scene runs at 25 frames per second
and the project at 24. You can fix it on the spot or carry on. What is checked, and how
strictly, is in the project's [settings](settings.md#scene-checks).

## Pictures and previews

Every save takes a picture of your viewport. It is what makes a list of versions readable.

- **Point at the picture** in the details to replace it: **Re-take** takes it again from the viewport,
  **Region** lets you drag a box anywhere on your screen, and **File** uses a picture you have.
- **Paste** or **drag** an image onto it. An animated GIF works too, and plays when you point at it.
- **Click it**, or press `Space` in the version list, to see it full size.

If the pictures look soft, your studio can have them
[captured bigger](settings.md#thumbnail-size). They are kept small to begin with, so that projects stay light.

### Movies

**Create Preview** on the DCC's bar makes a playblast and keeps it with the version. The play
button on the picture's corner opens it.

To get `.mp4` files, Tik Manager needs a program called ffmpeg. If a preview says *No movie: ffmpeg was
not found*, set its path in **Settings > Project > Preview > ffmpeg path**, or ask your TD to do it
once for the whole studio.

What the movie looks like (its size, and the frame number, scene name or gate burnt into it) is on the same
page. See [Preview settings](settings.md#preview).

Tick **Send to Review** in the Create Preview dialog to send the version to your lead with the movie
it makes. See [Review](review.md).

## Save Works

A tool that makes several files at once, such as TikWorks' Auto Face, asks where all of them go in one
window, **Save Works**, before it makes anything.

Each row is one file the tool will save: what it is, where it goes and what that saves (the first version of
a new work, or the next version of a work that already has that name). Pick a category in the tree and every
empty row takes it. To send one row somewhere else, select the row, then pick its category. **Name** is the
name the works get.

When the works exist already, the tool may ask first whether to increment their versions or to overwrite the
latest ones, as Auto Face does. Overwriting follows the rules of Save: a version someone else saved is kept,
and that work gets its next version. What was published stays as it was, and the new files get a publish
version of their own.

Tik Manager remembers the places for each tool and project, and offers them the next time.

A tool may publish a file beside a row's work without a row of its own. Auto Face does so with the skin's
texture: it is published as it is (a snapshot publish) in the Model row's category.

A tool may also add a row when an option asks for one. With its Line-up option on, Auto Face adds a
**Line-up** row: a Maya scene with a camera for each photo, saved and published like any scene, which reads
the published Model as a reference. The poses it keys on the rig's controls are saved with the Rig row's
work, as the rig's other data is.
