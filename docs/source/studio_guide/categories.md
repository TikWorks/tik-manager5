# Checks and extracts per category

A **category** is a kind of work: Model, Rig, Animation. It decides what happens when someone
publishes, so that every model in the studio gets the same checks and comes out in the same formats.

## What you start with

```{tik-categories}
```

A check that does not exist in an application is left out there. The *Locked Normals* check, for example, runs
only in Maya.

## Change it

1. Open **Settings > Studio > Categories**, or **Settings > Project > Categories** for one show.
```{image} /images/hub/settings-categories.webp
:alt: The Categories page of Settings, with the number of validations and extracts of each
```

2. Click the category's button in the **Publish** column.

```{image} /images/hub/category-publish.webp
:alt: The publish settings of the Model category: its validations, its extracts, and what each application will do
:width: 640px
```

3. Add, remove and order the **validations** and **extracts**. The text below them spells out what a publish
   will do in each application.
4. Select one to change its settings for this category. A value that cannot be used turns red and says why. **OK**
   waits until it is fixed.

You can also add categories of your own here. Everyone who creates a task is offered them.

## Which setting wins

A check or an extract can be set in several places. The most specific one wins:

```{tik-diagram} settings-layers
```

- The studio's and the project's values are in **Settings > Studio > Plugin Settings** and **Settings >
  Project > Plugin Settings**.
- The category's values are in the window above.
- The artist can change an extract's options for one publish in the Publish window.

## Checks of your own

Naming rules, a polygon budget, a texture size: write it once and add it here like any
other. See [Writing plugins](../developers_guide/plugins.md). Tik Manager 4 checks work as they are.
