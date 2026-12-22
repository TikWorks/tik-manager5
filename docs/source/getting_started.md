# Getting Started

You will make a project, save a scene into it, publish it, and use it in another scene. It takes about ten
minutes, and you can stop after any step.

Already using Tik Manager 4? Your projects come along: see
[Coming from Tik Manager 4](studio_guide/migrating_from_tm4.md).

## 1. Make the project

```{image} /images/hub/start-page.webp
:alt: The hub before a project is open
:width: 520px
```

Click **New Project...** here, or choose **Project > New Project...** in the menu.

```{image} /images/hub/new-project.webp
:alt: The New Project window with a name, a folder and a list of structures
```

1. Type a **name**.
2. Under **Goes in**, pick the folder your projects live in. If other people should see it, pick a
   folder they can reach too.
3. Pick a **structure**. **Asset-Shot Project** suits most shows: it starts you with places for
   assets and shots.
4. Click **Create Project**.

Everything else in that window can wait, and can be changed later.

## 2. Add something to work on

The tree on the left has only the folders of the structure you picked. Right-click the folder your
work belongs in, for example **Characters**, and choose **New task...** Name it after what you are
making and click **Create**.

```{image} /images/hub/new-task.webp
:alt: The New Task window, with a name and tick boxes for categories
```

The ticked **categories** are the kinds of work the task can hold: Model, Rig and so on. The usual ones
are ticked already, because Tik Manager knows this is an asset and not a shot.

:::{tip}
A task can be a whole character, one variant of it, or a single job such as rigging. It is up to
you, and you do not have to decide now. When you are curious, see
[Ways to structure a project](user_guide/layouts.md).
:::

## 3. Save a scene into it

1. Start your DCC and open or make a scene.
2. Choose **Tik Manager > Tik Manager**. The hub opens in front of it, attached to it.
3. Select your task's category in the tree, for example **Model**.
4. Click **Save New Work**.

```{figure} /images/dcc/blender-save-new-work.webp
:alt: The Save New Work window over Blender, with a name and notes filled in

The window shows the file it will write before it writes it.
```

Write what it is in the notes. The name is only needed when a category holds more than one work. Click **Save**. That
is version 1.

## 4. Save again

Change something in the scene, then choose **Tik Manager > New Version**.

```{image} /images/dcc/blender-new-version.webp
:alt: The New Version window over Blender, asking for notes
```

A line about what changed is enough. In the hub, both versions are now listed with their
picture, their note and who saved them. To go back to an older one, select it and click **Open**.

:::{tip}
No DCC at hand? In the hub, **+ New Work > New Work from File...** makes a work from any file.
You can also drag a file onto the list of works.
:::

## 5. Publish

A work version is yours: half finished is fine. A **publish** is what you hand to everyone
else. This step publishes your scene, and the next one uses it in another scene.

With your saved scene open, choose **Tik Manager > Publish Scene**.

```{figure} /images/dcc/blender-publish.webp
:alt: The Publish window over Blender, with checks at the top, extracts below and notes at the bottom

The Publish window, from top to bottom: checks, files to write, notes.
```

- **Validations** look for problems. A yellow warning is worth a look. A red failure stops the
  publish until you fix it. Where **Fix** is lit, Tik Manager can repair it for you, and **Select**
  shows you what is wrong in the scene.
- **Extracts** are the files it will write: your scene, and formats that other applications
  read, such as Alembic or USD.
- **Notes** tell others what is in it.

Click **Publish**.

```{figure} /images/dcc/blender-published.webp
:alt: The hub over Blender after the publish, on the Publish tab, with version 1 marked live

Version 1 is published and **live**: it is the one others get.
```

A published version never changes again. If you find a mistake, keep working and publish again. That
makes version 2.

## 6. Use it in another scene

1. Start a new scene.
2. In the hub, find the publish you just made. It is on the **Publish** tab.
3. Click **Reference** to bring it in linked, or **Import** to bring in a copy.
4. Save the scene somewhere else in your project with **Save New Work**.

Tik Manager remembers that this scene uses version 1 of your publish.

## 7. See what is out of date

Publish the first scene again, so there is a version 2. Go back to the second scene and click
**Scene Inventory** in the hub.

```{image} /images/dcc/blender-inventory.webp
:alt: The Scene Inventory over Blender, listing one publish and its version
```

It lists everything the scene uses. When something has a newer live version, **Update** swaps it in
place.

## That was the whole loop

Save, publish, use, update. Everything else in this documentation makes one of those four
easier. Where to go now:

- [User Guide](user_guide.md), for everyday work and for running a show.
- [Your application's page](installation.md#your-application), for what it can check, write and bring in.
- [Studio Guide](studio_guide.md), when several people share projects.
