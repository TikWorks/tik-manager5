# Advanced publishes

A category's publish is two lists: the validations that run, and the extracts that write files. **For most
studios that is enough**, and it stays the normal way. If yours does what you need, you can skip this page.

An **advanced publish** is the same publish drawn as a graph. You need one when:

- a step uses a file that another step wrote, such as a movie made from the USD file that was just published;
- a check should look at a published file, not at the scene, and only at that one;
- a step should run only sometimes, such as no preview while a shot is still in blocking;
- the same extract should run twice, with different settings.

Artists do not see the graph. Their Publish window stays the list they know.

```{image} /images/hub/advanced-graph.webp
:alt: An advanced publish in the hub: the plugins on the left, the graph in the middle, the settings of the picked step on the right
```

In this one, both USD Check and Preview from USD use the file that USD writes, and the preview is left out while the
shot's `stage` is `blocking`.

```{note}
The pictures on this page are real captures of the hub, in the made-up show *The Lighthouse*. **USD Check** and
**Preview from USD** are two sample plugins of that show. Tik Manager does not ship them. Your own can say which
files they need in the same way: see [Writing plugins](../developers_guide/plugins.md).
```

## Start from a category

You do not start from an empty page. The graph opens already filled in from the category's two lists.

1. Open **Settings > Project > Categories** and click the category's button in the **Publish** column.
2. Click **Advanced publish…** at the bottom.

```{image} /images/hub/category-publish.webp
:alt: The publish of the Model category, with the Advanced publish button at the bottom
:width: 760px
```

3. The graph opens. It does what the lists did.

```{image} /images/hub/advanced-from-lists.webp
:alt: The lists of the Model category as a graph: its seven validations in one box, then the Source Scene and Alembic extracts
```

4. Change what you like, then click **Save**. Nothing is written before that. From then on the category publishes
   with the graph in this project, and its window says so:

```{image} /images/hub/advanced-line.webp
:alt: The line above the lists: In this project, Model publishes with the advanced publish model, with the buttons Open graph and Use these lists again
```

- **Open graph** opens it again.
- **Use these lists again** goes back to the two lists. The advanced publish is kept, so you can choose it again
  later.

If a subproject or a task has chosen for itself, the line says so, and **Where…** names it. An advanced publish can
also be shared by every category. The line says that too, and opening it asks first, because your changes reach them
all.

An advanced publish belongs to one project. That is why the button is off while no project is open, and on the studio's
**Categories** page when the project has its own version of the category. Its tooltip tells you why.

## Read the graph

Each step is a box, and the publish runs from left to right. An orange edge marks a validation, a blue one an extract.

- **Scene checks** is one box for every validation that looks at the scene. They run from top to bottom. Drag a row to
  change the order.
- A **dashed line** means only "runs after".
- A **blue line** is a file going from the step that wrote it to a step that uses it. The names beside the dots say
  which file: `usd`, `alembic`, `preview`.
- An **amber label** under a step is its condition.
- While you [preview a DCC](#preview-it-in-a-dcc), a dimmed step marked **Added automatically** is a hook of your
  studio that runs in every publish there. To choose its place yourself, drag it in from **Actions** on the left.

Two steps with no line between them do not wait for each other. They run one at a time, in the order they have in the
file, wherever you place them on the canvas.

## Change it

**Add a step.** Drag a plugin from the left onto the graph, or double-click it. Drop a validation on the scene checks
box to put it in the list.

**Wire it.** Drag from a dot on the right edge of a step and let go on another step. That one now runs after the first.
If it needs a file the first one writes, the line is blue. Two steps cannot wait for each other: nothing
changes then, and a note beside the mouse says why.

**Remove it.** Select a step or a line and press **Delete**. **Ctrl+Z** takes back any change.

| | |
|---|---|
| Zoom | Mouse wheel |
| Move around | Middle mouse button, or hold **Space** and drag |
| See everything | **F** |
| Select several | **Shift** and click, or drag a frame around them |
| Place every step automatically | **Tidy** |

Moving a step only changes where it is drawn, so Undo leaves it where it is.

## Set up a step

Click a step to see it on the right.

```{image} /images/hub/advanced-step.webp
:alt: The settings of a step: the file it needs, when it runs, and its own values
:width: 340px
```

- **Needs** lists the files that earlier steps write. Tick one, and this step uses it: when that file is not written,
  because its step was skipped, this one is skipped too. A tick you cannot remove is a file the plugin always needs.
- **Runs** is the condition: *Always*, or only when one value is, or is not, what you say. The value can be a
  [metadata](../user_guide/metadata.md) key, one of the step's own settings, the category, the work name or the DCC. A
  step has one condition.
- **Settings** are this step's own values. Empty fields keep the project's.

With no step selected, the right side sums up the whole publish and holds its description.

## When something is wrong

Tik Manager checks the graph after every change. The top bar says **No problems**, or how many there are. Click it to
see them, and pick one to go to its step.

```{image} /images/hub/advanced-problem.webp
:alt: USD Check with a red outline and a red usd input, because nothing writes that file for it any more. The top bar says 1 problem and Save is off.
```

Here the line from USD to USD Check was removed. The red `usd` says that nothing before this step writes the file it
needs. An error like this has to be solved before you can save. A warning does not stop you.

## Preview it in a DCC

Not every DCC has every plugin. Click a DCC's logo at the top to see what the publish does there.

```{image} /images/hub/advanced-preview.webp
:alt: The same publish previewed in Houdini: Unique Names and Preview from USD are grey, and a line says that 2 steps do not run there
```

What is grey does not run in that DCC, and neither does a step that needs its file. The rest of the publish
goes on. When none of the extracts runs there, the scene file is published, as it is for a category. Click the logo
again to leave the preview.

## Save, and work with others

Every save that changes the publish raises its version by one. It stands under the name, as in *anim_usd, v3*. Each
publish version records which advanced publish made it and in which version, so you can always tell afterwards.

If somebody else saved the same one while you had it open, Tik Manager asks before anything is lost:

- **Reload** shows their version. Your changes since you opened it are gone.
- **Save over it** replaces theirs with yours.
- **Cancel** changes nothing, so you can talk to them first.

If somebody took the name of a new one in the meantime, you are asked for another name. Closing the window with unsaved
changes asks you too, also when you only moved steps.

Saving needs the right to change the project's settings. Choosing who publishes with it needs the right to change
metadata. **Advanced publish…** checks the first before it opens. It checks the second only when the category does not
use an advanced publish yet, because only then does saving choose one. When a right is missing, it says who can help.

## See them all

**Settings > Project > Publish Workflows** lists every advanced publish of the project, who uses it, and whether
something is wrong with it. When Check shows an error or a warning, click it to read why.

```{image} /images/hub/advanced-page.webp
:alt: The Publish Workflows page: two advanced publishes with their steps, who uses them and their check
```

- **New…** starts from nothing or from a category's lists. **Duplicate** copies one to try something out. Nobody uses
  the new one until you choose it.
- **Used by…** decides who publishes with it: the whole project, or one subproject or task and everything
  below it. Tick the categories, then click **Use it here**. The closest choice wins, so one shot can publish
  differently from the rest of the show.

```{image} /images/hub/advanced-used-by.webp
:alt: The Used by window: the places that publish with it, and a place and a category picked to add
:width: 540px
```

- **Delete** first names the places that still use it. Where the same place, or one above it, chooses another advanced
  publish for every other category, they publish with that one, and the question names it. Everywhere else they go back
  to their category's lists, or to the project's `default` advanced publish when there is one. The file is moved to the
  project's `_deleted` folder. If you may not see some of the places, or a choice could not be removed, Tik Manager says
  so: somebody has to choose again there before the next publish.

## What the artist sees

The [Publish window](../user_guide/publishing.md) they know. It lists the validations of the scene and the extracts of
the advanced publish in the order they run, with the same buttons and settings.

```{image} /images/hub/advanced-publish-window.webp
:alt: The Publish window with the steps of the advanced publish: two validations and three extracts
:width: 760px
```

- When one extract or validation is in the publish twice, each has its own row, with the step's name behind it. The
  artist can switch off, set, run or ignore one without touching the other.
- A step whose condition does not hold is skipped by the publish. That is not a failure.
- A validation or an extract whose condition does not hold says **Skipped**, with the reason, as soon as the window
  opens. The artist cannot switch such an extract on.
- **Validate All** does not run a skipped validation, it never stops the publish, and nobody has to say why it may be
  ignored.
- The publish version keeps the reason for every step that was skipped.

## Good to know

- An advanced publish is a small text file in the project's `.tik/workflows` folder. You can keep it in version control
  or write it by hand. The graph opens both, and keeps what it does not show.
- Changing the category's lists no longer changes its publish while an advanced one is in use.
- The format, the command line and the rules a publish follows are in
  [Publish workflows](../developers_guide/workflows.md).
