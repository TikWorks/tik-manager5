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
