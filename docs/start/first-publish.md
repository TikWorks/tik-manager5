# Your first publish

A work version is yours: half finished is fine. A **publish** is what you hand to everyone
else. This page publishes the scene from [the page before](first-project.md) and then uses it in
another scene.

## 1. Publish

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

## 2. Use it in another scene

1. Start a new scene.
2. In the hub, find the publish you just made. It is on the **Publish** tab.
3. Click **Reference** to bring it in linked, or **Import** to bring in a copy.
4. Save the scene somewhere else in your project with **Save New Work**.

Tik Manager remembers that this scene uses version 1 of your publish.

## 3. See what is out of date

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

- [Everyday work](../artist/index.md), if you make things.
- [Running a show](../lead/index.md), if you organise the people who do.
- [Your application's page](../dcc/index.md), for what it can check, write and bring in.
