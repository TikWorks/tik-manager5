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

```{image} /images/hub/settings-preview.webp
:alt: The Preview page
```

```{tik-settings} preview
```

#### Thumbnail size

**Thumbnail resolution** is the size Tik Manager captures the picture of a version at when you save. A screen region
or an image of your own is made to fit in it too. It starts at 220 x 124. If you want to see more in the details
panel and in the full view, make it bigger.

```{admonition} Bigger thumbnails add up
:class: warning

Every version of every work keeps its own picture, and the versions list reads them from your project folder. At
960 x 540 a picture takes about six times the space of one at 220 x 124, and about four times as long to read. That
is nothing for a small project. For thousands of versions on a slow network drive, go up in small steps: 480 x 270
is a good first one.
```

| Thumbnail resolution | One picture | 1,000 versions | To read one for the list |
|---|---|---|---|
| 220 x 124 (default) | 4 KB | 4.5 MB | 0.2 ms |
| 480 x 270 | 10 KB | 10.5 MB | 0.3 ms |
| 960 x 540 | 26 KB | 27 MB | 0.7 ms |

:::{dropdown} How this was measured
These are averages of 15 rendered pictures of the show in this documentation, saved as JPEG at quality 85 and read
from a local disk by the hub's own code. A network drive adds its own time to each picture.

Your scenes can be heavier. In Maya 2027, a plain shaded view took 19 KB at 960 x 540, and a view full of wireframe
226 KB. In that test a save took 0.08 seconds, against 0.06 seconds at 220 x 124.
:::

A new size counts from the next save. Versions you already have keep their picture. To take one again, open it and
choose **Re-take** on the picture.

### Review

Who may approve a version sent for [review](review.md), and what an approval does.

```{image} /images/hub/settings-review.webp
:alt: The Review page, with both settings off
```

```{tik-settings} review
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

### Publish Workflows

```{image} /images/hub/advanced-page.webp
:alt: The Publish Workflows page, with one advanced publish and the categories that use it
```

The project's advanced publishes: publishes drawn as a graph, for when a step needs another step's file or should
run only sometimes. Most projects have none, and the categories' lists are enough. See
[Advanced publishes](../studio_guide/advanced_publishes.md).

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
