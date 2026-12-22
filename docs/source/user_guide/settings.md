# Settings

Choose **Settings** in the menu bar (`Ctrl+,`). There are three groups on the left:

- **User** is about you and this computer.
- **Project** counts for everyone in the open project.
- **Studio** counts for every project of the studio, unless a project says otherwise.

```{image} /images/hub/settings-user.webp
:alt: The settings window with the User, Project and Studio groups
```

Not sure where something is? Type a word in **Search settings...** and only the pages and rows that
match stay.

```{image} /images/hub/settings-search.webp
:alt: The settings filtered by the word ffmpeg
```

Beside each value you can see where it comes from: *Default*, *Studio*, *Project* or *Set here*. **Reset** goes back
to what is above it.

This page lists every setting. It is written from Tik Manager's own code, so it is always
complete. The name under each label is its key in the settings files.

## For you

### General

```{tik-settings} general
```

### DCC applications

**Settings > User > DCC Applications** says which program **Launch** and **Open** start. **Detect
installed** fills it in for you.

```{image} /images/hub/settings-dccs.webp
:alt: The DCC Applications page
```

### Localization

What it does for you is in [Work on your own disk](local_work.md).

```{tik-settings} local_cache
```

## For a project or the studio

### Preview

Pictures and playblasts.

**Thumbnail resolution** is the size a thumbnail is captured at when you save, and the most a screen region or an
image file you put in its place keeps. It is 220 x 124 to keep projects light. Make it bigger, such as 960 x 540, for
more detail in the details panel and the full view. Every version then takes more space. Thumbnails you already have
keep their size; re-take one from its right-click menu.

```{image} /images/hub/settings-preview.webp
:alt: The Preview page
```

```{tik-settings} preview
```

### Scene checks

What Tik Manager looks at before a save or an open.

```{tik-settings} checks
```

### Publishing

```{image} /images/hub/settings-publish.webp
:alt: The Publishing page
```

```{tik-settings} publish
```

### Categories

Which categories new tasks are offered, which come ticked, and what each checks and writes. See
[Categories in new tasks](../studio_guide/categories.md#categories-in-new-tasks).

### Metadata

Which keys a project knows, what type each one is and what it starts as. See
[Frame ranges and other metadata](metadata.md).

```{image} /images/hub/settings-metadata.webp
:alt: The Metadata page
```

### Launch profiles

How the hub starts each application for this project: which version, with which environment variables, extra paths and
arguments. The profile named after an application, such as `maya`, is the one **Launch** and **Open** use.

```{image} /images/hub/settings-launch.webp
:alt: The Launch Profiles page
```

### Localization policy

Whether people may work on their own disk, and what goes there.

```{image} /images/hub/settings-local-policy.webp
:alt: The Localization Policy page
```

```{tik-settings} localization
```

### Path roots

When the same share has another path on each system, list them here, so scenes open everywhere.

```{tik-settings} paths
```

## For the studio and for you

The studio's values are everyone's default. Yours come first.

### Projects

```{tik-settings} projects
```

### Viewers

Which program opens a published file from the hub.

```{tik-settings} viewers
```

### Updates

```{tik-settings} updates
```

### Help and support

```{tik-settings} help
```
