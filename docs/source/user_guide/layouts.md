# Ways to structure a project

There is no right or wrong structure. Tik Manager gives you three building blocks and does not mind how
you stack them:

- **Subprojects** are folders. Use as many levels as you like, or none.
- **Tasks** are what you work on. A task has its own people and its own status.
- **Categories** are the kinds of work inside a task: Model, Rig, Animation.

The question that decides most of it is: **what do you want to call a task?** Here is the same character
in four projects that all work well. The task is green, and the orange line is a file it makes.

::::{grid} 1 1 2 2
:gutter: 4
:margin: 4 2 0 0

:::{grid-item}
### The asset is the task

```{tik-diagram} layout-asset-task
```

Everything about Bolt is in one place, and file names are short and clear. A shot works the same way:
`SH0010` is the task, with Layout, Animation and Lighting in it.

**Good for** most small and medium teams. The example show in these pages is made like this.
:::
:::{grid-item}
### Every variant is a task

```{tik-diagram} layout-variants
```

Bolt is a folder, and each version of him has its own model and rig.

**Good for** assets that come as clean, damaged, young or old.
:::
:::{grid-item}
### Every discipline is a task

```{tik-diagram} layout-disciplines
```

Modeling and rigging each have their own people and their own status, so you can see that the model is done
while the rig is not.

**Good for** bigger teams, where following who does what matters most.
:::
:::{grid-item}
### One task holds everything

```{tik-diagram} layout-one-task
```

One task, all the categories you need, from model to comp.

**Good for** personal projects, tests and anything you do alone.
:::
::::

You can mix them. Characters can have a task per variant while props are one task each, and a *Tests*
folder can sit beside *Assets* and *Shots*.

## Think about the file names

A file is named after its **task** and its **category**, then the name you give the work, if you give one:

| Task | Category | Work name | File |
|---|---|---|---|
| `Bolt` | Model | | `Bolt_Model_v001.mb` |
| `Bolt` | Model | `helmet` | `Bolt_Model_helmet_v001.mb` |
| `damaged` | Model | | `damaged_Model_v001.mb` |
| `model` | Model | | `model_Model_v001.mb` |

Two things follow from that:

- **A task named after its category stutters**, as in the last row. If you like a task per discipline, a
  name such as `Bolt_body` reads better than `model`.
- **The subproject is not in the file name.** It is in the folder. If you want to know whose `damaged` it is
  from the file alone, call the task `Bolt_damaged`.

## What else depends on the task

- **People and status** belong to a task, not to a category. If two people need to be followed
  separately, give them two tasks. See [People and progress](people_and_progress.md).
- **Freelancers** are invited to tasks. See [Working with freelancers](../studio_guide/freelancers.md).
- **Production trackers** bring their own structure: the asset or the shot becomes the task, and the
  tracker's tasks become its categories. See [Production trackers](../studio_guide/trackers.md).

## Changing your mind

Start simple. You can add subprojects, tasks and categories at any time, and
[move or rename](structure.md) what is there. When you have a structure you like, save it as a template and
the next project starts with it.
