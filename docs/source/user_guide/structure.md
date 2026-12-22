# Build the structure

::::{grid} 1 1 2 2
:gutter: 3

:::{grid-item}
A project is a tree of **subprojects** with **tasks** in them. There is no fixed layout, and no
right or wrong one.

The structure you see here is one example:

- *Assets* and *Shots* came from the project template.
- *Characters* and *SQ010* are subprojects.
- *Bolt* and *SH0010* are tasks.
- *Model*, *Rig* and *Animation* are categories.

[Ways to structure a project](layouts.md) shows others, and what each is good for.
:::
:::{grid-item}
```{image} /images/hub/tree.webp
:alt: The tree of The Lighthouse, with assets and shots
```
:::
::::

## Add things

Right-click the place it belongs in, or use the **+** above the tree.

- **New subproject...** makes a folder. Its **type** (asset, shot, sequence, episode or global)
  decides the icon and which categories its tasks start with.
- **New task...** makes something to work on. The usual categories are ticked for you;
  your studio [decides which](../studio_guide/categories.md#categories-in-new-tasks).
- **New category...** on a task adds one later.

```{image} /images/hub/new-subproject.webp
:alt: The New Subproject window, with a name and a type
:width: 520px
```

Need the same task in thirty shots? Select them all with `Shift` or `Ctrl`, right-click and choose
**New task...** once.

## Change things

Everything is in the same right-click menu: **Edit**, **Move to**, **Duplicate**. You can also drag
a subproject somewhere else in the tree.

Renaming changes the name people see. The folder on disk keeps its old name, so scenes that
already point there keep working.

## Take things away

There are three ways, from gentle to final:

| | What happens | Undo |
|---|---|---|
| **Omit** | Marked as cut from the show and hidden from everyday lists. | **Revive** |
| **Delete** | Hidden from everyone. No file on disk is touched. | **Restore** |
| **Delete Permanently** | The files are really gone. | None |

```{image} /images/hub/delete.webp
:alt: The Delete window says exactly what it hides, and asks why
:width: 520px
```

To see omitted or deleted things, tick **Show deleted** or **Show omitted** in the **View** menu.

An artist can delete their own unpublished work, and a lead can delete empty structure. Someone
else's work, or anything published, takes an admin.

### Get disk space back

Deleting does not free space, because everything can be restored. When you are sure,
**Project > Purge Deleted Files...** lists what is deleted and how big it is, and then removes it for good.
It takes an admin.

## Start the next show faster

Set up one project the way you like it, then choose **Project > Save as Template...**

```{image} /images/hub/save-template.webp
:alt: The Save as Template window
:width: 480px
```

It keeps the subprojects, tasks, metadata and project settings, but no work. **New Project** then offers
it under **Structure**, to you or to the whole studio.

:::{dropdown} From the command line
`tik create`, `tik rename`, `tik move`, `tik duplicate`, `tik delete`, `tik restore`,
`tik omit`, `tik revive`, `tik purge` and `tik templates` do the same. For example, this makes a
shot with two categories:

    tik create task /projects/The_Lighthouse Shots/SQ010/SH0040 --categories Animation,Lighting

Run any of them with `--help`, or see the [command line reference](../developers_guide/cli.md).
:::
