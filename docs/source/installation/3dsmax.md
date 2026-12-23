# 3ds Max

|  |  |
|---|---|
| **Works with** | 3ds Max 2024 or newer, on Windows |
| **Where to find it** | The **Tik Manager** menu in the main menu bar |
| **State** | Tested end to end in the real application. |

```{figure} /images/dcc/3dsmax-menu.webp
:alt: The Tik Manager menu in 3ds Max

The Tik Manager menu in 3ds Max
```

```{figure} /images/dcc/3dsmax-hub.webp
:alt: The hub attached to 3ds Max

The hub attached to 3ds Max
```

## Good to know

- Each tool is also a macro in the **Tik Manager** category of **Customize User Interface**, so you can put it on a
  toolbar or a hotkey.
- The published `.max` is a copy. Your open scene keeps its name.
- Alembic, FBX, USD and STL hold the objects the category chooses, by object or layer name. When nothing is chosen,
  every visible object goes in.
- What you bring in lands in a layer named after the file. **Reference** uses an XRef scene. XRefs and Alembic
  caches update in place from the Scene Inventory.
- An Alembic comes in with the up axis it was published with. When the file does not say, Tik Manager uses the
  `up_axis` [metadata](../user_guide/metadata.md), and Y without it.
- An FBX brings its animation, except in the Model category.

## What it can check, write and bring in

This list comes from the plugins Tik Manager ships. Which of them a publish runs is up to the
[category](../studio_guide/categories.md), and you can [write your own](../developers_guide/plugins.md).

```{tik-plugins} 3dsmax
```

## What the installer writes

`scripts/startup/tik_manager5.ms` and `tik_manager5_startup.py` in each version's user folder (`%LOCALAPPDATA%\Autodesk\3dsMax\2025 - 64bit\ENU\scripts`).
