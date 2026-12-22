# Katana

|  |  |
|---|---|
| **Works with** | Katana 6 or newer |
| **Where to find it** | The **tik_manager5** shelf, behind the Shelf Actions button |
| **State** | Built and tested, but it has had less time in the real application. [Tell us](https://github.com/TikWorks/tik-manager5/issues) what breaks. |

## Good to know

- The published `.katana` is a copy. Your open project keeps its name and its unsaved changes.
- Alembic comes in through an Importomatic, with a group for each asset. USD comes in through a `UsdIn` node, and
  a `.katana` into a group of its own.
- The Scene Inventory points an Alembic or USD reader at a newer publish in place.

## What it can check, write and bring in

This list comes from the plugins Tik Manager ships. Which of them a publish runs is up to the
[category](../studio_guide/categories.md), and you can [write your own](../developers_guide/plugins.md).

```{tik-plugins} katana
```

## What the installer writes

A marked block in `~/.katana/init.py` (the rest of the file is left alone) and the `Shelves/tik_manager5` shelf.
