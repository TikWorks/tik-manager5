# Photoshop

|  |  |
|---|---|
| **Works with** | Photoshop 2023 (24.4) or newer, on Windows or macOS |
| **Where to find it** | **Plugins > Tik Manager 5**, a small panel with the same three tools |
| **State** | Built and tested, but it has had less time in the real application. [Tell us](https://github.com/TikWorks/tik-manager5/issues) what breaks. |

## The first time

Photoshop asks once whether the panel may start Tik Manager. Say yes.

If the panel is missing, Creative Cloud was not there to install it. Double-click `tik_manager5.ccx` in the folder
named below.

## Good to know

- Publishing writes the document (a `.psb` stays a `.psb`) and an image, in the format your category chooses.
- What you bring in becomes a **smart object**. **Reference** links it, and the Scene Inventory updates it in place while
  its transform, masks and effects stay. **Import** embeds it.
- A small helper runs in the background while Photoshop or the hub is open, and stops by itself ten minutes
  after both have closed.

## What it can check, write and bring in

This list comes from the plugins Tik Manager ships. Which of them a publish runs is up to the
[category](../studio_guide/categories.md), and you can [write your own](../developers_guide/plugins.md).

```{tik-plugins} photoshop
```

## What the installer writes

The Tik Manager 5 panel, `tik_manager5.ccx` and the host launcher in `%LOCALAPPDATA%\Tik\photoshop` (macOS `~/Library/Application Support/Tik/photoshop`); the `.ccx` is added to Photoshop with Adobe's plugin installer when Creative Cloud has it.
