# Build the structure

::::{grid} 1 1 2 2
:gutter: 3

:::{grid-item}
A project is a tree of **subprojects** with **tasks** in them. There is no fixed layout. Most shows
have *Assets* and *Shots*, and go as deep as they need.

The structure you see here:

- *Assets* and *Shots* came from the project template.
- *Bolt* is a subproject of type **asset**.
- *SH0010* is one of type **shot**.
- *model*, *rig*, *anim* and *light* are tasks.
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
- **New task...** makes something to do. The usual categories are ticked for you.
- **New category...** on a task adds one later.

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
task in a shot:

    tik create task /projects/The_Lighthouse Shots/SQ010/SH0040/anim --categories Animation

Run any of them with `--help`, or see the [command line reference](../reference/cli.md).
:::
