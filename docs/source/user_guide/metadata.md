# Frame ranges and other metadata

Metadata is what a scene should know about its shot: the frame rate, the frame range, the
resolution, and anything else you add.

You set it once, high up in the tree, and everything below inherits it. Where a shot differs, you
override just that value.

```{figure} /images/hub/metadata.webp
:alt: The metadata of a shot: only end_frame is set here, the rest is inherited

SH0020 is longer than the others. Only its **end_frame** is set here; the rest comes from the
project.
```

- **Project > Project Metadata...** sets it for the whole show.
- Right-click a subproject or task and choose **Edit Metadata...** to override it there.
- **Reset** goes back to the inherited value.

## What it does

- A DCC's **Tools** menu has **Set FPS**, **Set Frame Range** and **Apply Project Settings**, which bring the
  open scene in line.
- Tik Manager compares the scene with it before a save and warns when they differ.
- Extracts use it. An Alembic, for example, is written for the shot's frame range.
- A new Mari project gets the frame range too.
- `maya_version`, `houdini_version` and the like say which version of an application the show
  uses. **Launch** then starts that one.

## The keys a project starts with

```{tik-metadata}
```

You can add your own in the same window, or for the whole studio in **Settings > Studio >
Metadata**.
