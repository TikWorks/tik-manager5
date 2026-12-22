# Use what others published

## Bring it in

1. Open your scene, and the hub from its **Tik Manager** menu.
2. Find the publish and select a version on the **Publish** tab. The live one is on top and marked green.
3. In the details, pick **Reference** or **Import** on the file you want.

```{image} /images/dcc/blender-published.webp
:alt: The Publish tab over Blender, with Reference and Import buttons in the details
```

| | Reference | Import |
|---|---|---|
| What you get | A link to the published file | Your own copy |
| Updating | One click in the Scene Inventory | Bring it in again |
| Good for | Rigs, models, caches in a shot | Something you will change |

Beside the buttons you can choose **which version** the link follows:

- **Pinned to v002** stays on that version until you update it. This is the normal choice.
- **Follow LIVE** always reads the newest live version.
- **Follow PROMOTED** always reads the version a supervisor has promoted.

```{figure} /images/dcc/maya-reference.webp
:alt: A published model referenced into a Maya scene

The same in Maya.
```

## Keep up to date

When something your scene uses has a newer live version, the hub says so on the version:
*1 input behind*. Click **Scene Inventory** to see which.

```{image} /images/dcc/blender-inventory.webp
:alt: The Scene Inventory of a shot
```

**Update** swaps one, **Update All** swaps everything, and **Switch to** picks any other version,
older ones too. If it made things worse, switch back.

## See what a scene is made from

Tik Manager writes down what you bring in, by itself. You never fill in a list.

```{tik-diagram} dependencies
```

Right-click any version and choose **Dependencies...**

```{image} /images/hub/dependencies.webp
:alt: The Dependencies window of a lighting scene, with everything it uses as a tree; one is behind
```

- **Uses** is what went into this version, and what went into that.
- **Used by** is the other direction. Look at it before you change something others rely on.
- **All dependencies** lists every file it needs. **Copy file list** copies all of their paths, which is handy for a
  hand-over.

```{figure} /images/hub/dependencies-used-by.webp
:alt: Who uses Bolt's model: the lookdev, the rig, and the shots after them

Who is affected if Bolt's model changes?
```

:::{note}
Tik Manager can only follow what you bring in through it. A texture dragged in by hand is yours
to keep track of.
:::

## Start a new work from a publish

Right-click a published version and choose **Create Work From...** It makes a new work of yours from the published
scene. **Open Read-only** just lets you look.
