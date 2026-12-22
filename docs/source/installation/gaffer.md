# Gaffer

|  |  |
|---|---|
| **Works with** | Gaffer 1.3 or newer |
| **Where to find it** | The **Tik Manager** menu in every script window |
| **State** | Built and tested, but it has had less time in the real application. [Tell us](https://github.com/TikWorks/tik-manager5/issues) what breaks. |

```{figure} /images/dcc/gaffer-menu.webp
:alt: The Tik Manager menu in Gaffer

The Tik Manager menu in Gaffer
```

## Good to know

- Each window's menu acts on the script of that window.
- The published `.gfr` is a copy. Your open script keeps its name and its unsaved changes.
- Alembic, USD, SCC and VDB come in through a `SceneReader`, images through an `ImageReader`, and a `.gfr`
  into a Box of its own.
- The Scene Inventory points a reader at a newer publish in place.

## What it can check, write and bring in

This list comes from the plugins Tik Manager ships. Which of them a publish runs is up to the
[category](../studio_guide/categories.md), and you can [write your own](../developers_guide/plugins.md).

```{tik-plugins} gaffer
```

## What the installer writes

`gui/tik_manager5.py` in `~/gaffer/startup`, which every Gaffer version reads.
