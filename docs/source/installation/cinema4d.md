# Cinema 4D

|  |  |
|---|---|
| **Works with** | Cinema 4D 2023 or newer. USD needs 2024 |
| **Where to find it** | The **Tik Manager** menu in the main menu bar |
| **State** | Built and tested, but it has had less time in the real application. [Tell us](https://github.com/TikWorks/tik-manager5/issues) what breaks. |

:::{important}
Start Cinema 4D once before you install Tik Manager. The folder it installs into appears on the first start.
:::

```{figure} /images/dcc/cinema4d-menu.webp
:alt: The Tik Manager menu in Cinema 4D

The Tik Manager menu in Cinema 4D
```

## Good to know

- The published `.c4d` is a copy. Your open document keeps its name and its unsaved changes.
- Animation, Fx, Layout and Lighting write their Alembic for the frame range, and other categories for the current
  frame.
- **Reference** brings a `.c4d` in as an XRef and an Alembic as a generator. The Scene Inventory updates both in
  place. FBX, USD and OBJ are merged under a Null.

## What it can check, write and bring in

This list comes from the plugins Tik Manager ships. Which of them a publish runs is up to the
[category](../studio_guide/categories.md), and you can [write your own](../developers_guide/plugins.md).

```{tik-plugins} cinema4d
```

## What the installer writes

The `tik_manager5` plugin (`tik_manager5.pyp`) in the `plugins` folder of each version's preferences (`%APPDATA%\Maxon\Maxon Cinema 4D 2025_<id>`, macOS `~/Library/Preferences/Maxon/...`); start Cinema 4D once first, so that folder exists.
