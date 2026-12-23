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
:alt: The publish of the Model category: the plugins to add, its validations and extracts, and the settings of the selected one
:width: 760px
```

3. Add what you need from the list on the left. Click the **+** on a row, double-click it, or drag it across. The
   search finds names, applications and file types such as `.fbx`.
4. Drag the **validations** and **extracts** into the order they should run. The **×** on a row takes it out.
5. Select one to change its settings for this category. A value that cannot be used turns red and says why. **OK**
   waits until it is fixed.

The logos on a row are the applications that have it. To see what a publish does in one application, click its logo
at the top: what it does not have is dimmed, and each extract shows the file it writes. Click the logo again to see
them all.

**Run every plugin** is for a category you have not set up yet. Every check and extract the application has runs.

Does one step need the file of another, or should a step run only sometimes? **Advanced publish…** opens these lists
as a graph: see [Advanced publishes](advanced_publishes.md).

## Categories in new tasks

The same page decides what the **New Task** window offers.

- **Type** says which tasks a category is for: assets, shots, or any task.
- **Ticked by default** says whether it comes ticked in those tasks. Untick the ones you rarely need. People can
  still tick them by hand.
- **Archived** takes a category out of the window. Tasks that already have it keep it.

You can add categories of your own at the bottom. Everyone who creates a task is offered them.

This only changes how a new task starts. Tasks you already have stay as they are.

The project's page wins over the studio's, one category at a time.

```{note}
**Ticked by default** came after 5.0.0a2. An older Tik Manager still opens the project, but ticks every category of
the type, and cannot save changes to a category you unticked here. Update everyone before you use it.
```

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
