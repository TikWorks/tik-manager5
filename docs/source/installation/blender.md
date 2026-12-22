# Blender

|  |  |
|---|---|
| **Works with** | Blender 3.1 or newer |
| **Where to find it** | The **Tik Manager** menu in the top bar, and the **Tik** tab in the sidebar of the 3D View (`N`) |
| **State** | Tested end to end in the real application. |

```{figure} /images/dcc/blender-hub.webp
:alt: Blender with the hub in front of it

The hub attached to Blender.
```

## Good to know

- The sidebar also shows where the open file sits in the project.
- The published `.blend` is a copy. Your open file keeps its name, and relative paths inside the copy are
  corrected.
- Alembic, FBX and USD hold the objects the category chooses, by object or collection name. When nothing is
  chosen, every visible object goes in.
- What you bring in lands in a collection named after the file. **Reference** links a `.blend`; **Import**
  appends it. Linked files and Alembic caches update in place from the Scene Inventory.
- Blender from the Microsoft Store works too. It updates itself: after it moves to a new version (5.3 to
  5.4), run `tik dcc install blender` again.
- The hub is a separate program, so Blender stays usable while it works.

## What it can check, write and bring in

This list comes from the plugins Tik Manager ships. Which of them a publish runs is up to the
[category](../studio_guide/categories.md), and you can [write your own](../developers_guide/plugins.md).

```{tik-plugins} blender
```

## What the installer writes

The `tik_manager5_menu` add-on in each version's `scripts/addons`, plus `scripts/startup/tik_manager5_enable.py`, which enables it.
