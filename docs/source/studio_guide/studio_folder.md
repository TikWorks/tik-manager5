# The studio folder

## Make it

1. Create an empty folder on a drive that everyone can reach, such as `\\nas\studio`.
2. In the hub, open **Settings > User > General** and set **Studio folder** to it.
3. Go to **Settings > Studio > Studio** and click **Create studio here**.

```{image} /images/hub/settings-studio.webp
:alt: The Studio page of the settings
```

Or in a terminal:

```
tik studio init \\nas\studio --name "Northlight Studio"
```

Tik Manager never creates a studio by itself, so a mistyped path cannot start a second one.

## Point the other computers at it

On each computer, set the same folder in **Settings > User > General > Studio folder**. To have it filled in
for everybody, see [Installing for a whole studio](deploy.md).

The path may differ between computers (`\\nas\studio` on one, `/mnt/studio` on another). The studio has a
permanent id, so Tik Manager still knows it is the same one.

## Projects and their studio

A new project is tied to your studio from the start. Whoever opens it gets that studio's settings
and roles, even a freelancer whose own computer points at another studio.

If a computer does not know the studio of a project, it opens the project **read-only** and
offers **Locate studio...** Pick the studio's folder once and it is remembered.

**Settings > Studio > Studio** lists the projects of the studio, and under them the other studios this
computer knows.

### Release a project

When a project is no longer yours to manage, right-click it in the **Projects** list and choose
**Release...** It takes an admin.

| Stops | Stays |
|---|---|
| The studio's roles, and roles given on the project | The files, and who made what |
| The studio's access mode | The studio's other settings, such as categories |

So after a release, **anyone who can reach the project folder can change everything in it**. To keep roles
checked, open the project first and run `tik access mode guardrails --project FOLDER`: the project
then has its own access mode, and its roles come from the project alone.

The project still names your studio. A computer that does not know the studio keeps opening it
read-only.

A released project stays in the list, greyed out. Right-click it and choose **Take Back** to undo the
release: the studio's roles and access mode apply again, with the roles people had on the project. If
another studio has accepted it since, release it from that one first.

### Forget a studio

Right-click a studio under **Other studios on this machine** and choose **Forget...** It only leaves the
list on this computer. Nothing in the studio's folder changes, and opening one of its projects lists it
again. Your own studio folder cannot be forgotten: pick another one first.

:::{dropdown} From the command line

    tik studio projects
    tik studio release The_Lighthouse
    tik studio take-back The_Lighthouse
    tik studio known
    tik studio forget "Studio X"

When two projects have the same name, `release` and `take-back` list their ids. Give one of those instead.
:::

## What is in it

```
studio/
├── .tik-studio/     people, roles, settings, accepted projects
├── plugins/         checks, extracts and hooks for every project
├── templates/       project structures, and scenes to start from
└── workflows/       publish workflows
```

Everyone needs to read it. Only admins need to write it: see
[Protect the studio folder](protecting.md).
