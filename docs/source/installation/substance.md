# Substance 3D Painter

|  |  |
|---|---|
| **Works with** | A version with Python 3.9 or newer |
| **Where to find it** | The **Tik Manager** menu in the menu bar |
| **State** | Built and tested, but it has had less time in the real application. [Tell us](https://github.com/TikWorks/tik-manager5/issues) what breaks. |

## Good to know

- Publishing writes a copy of the project and a **texture bundle**: every texture set, exported through an export
  preset. The preset, format, bit depth, size and padding are settings your studio can fix once.
- Leave the resolution empty to keep each texture set's own.
- Bringing in a mesh starts a project if none is open. If one is open, it replaces the mesh and keeps your
  painting. The Scene Inventory updates a mesh the same way.
- A published image lands on the shelf as a project resource.

## What it can check, write and bring in

This list comes from the plugins Tik Manager ships. Which of them a publish runs is up to the
[category](../studio_guide/categories.md), and you can [write your own](../developers_guide/plugins.md).

```{tik-plugins} substance
```

## What the installer writes

`tik_manager5_menu.py` in `Documents\Adobe\Adobe Substance 3D Painter\python\startup` (`~/Documents/...` on macOS and Linux), or in the first folder of `SUBSTANCE_PAINTER_PLUGINS_PATH` when it is set.
