# Mari

|  |  |
|---|---|
| **Works with** | Mari 7 or newer |
| **Where to find it** | The **Tik Manager** menu in the menu bar |
| **State** | Built and tested, but it has had less time in the real application. [Tell us](https://github.com/TikWorks/tik-manager5/issues) what breaks. |

## A work version is a backup

Mari keeps projects in its own cache and has no *Save As*. A Tik Manager work version is therefore a Mari
**backup** in the work's folder. Opening a version restores that backup. The project remembers which one
it came from.

## Good to know

- Publishing writes a backup, an archive of the whole project, and a **texture bundle** with every channel of
  every object, one file per UDIM.
- Bringing in a mesh starts a project if none is open, with the frame range from the
  [metadata](../user_guide/metadata.md). If one is open, it is added as another object.
- The Scene Inventory updates a mesh as a new **geometry version** of the same object, so your paint stays.
- Published images go into the Image Manager.

## What it can check, write and bring in

This list comes from the plugins Tik Manager ships. Which of them a publish runs is up to the
[category](../studio_guide/categories.md), and you can [write your own](../developers_guide/plugins.md).

```{tik-plugins} mari
```

## What the installer writes

`tik_manager5_menu.py` in `Documents\Mari\Scripts` (`~/Mari/Scripts` on macOS and Linux).
