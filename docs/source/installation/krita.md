# Krita

|  |  |
|---|---|
| **Works with** | Krita 5.2 or newer |
| **Where to find it** | The **Tik Manager** menu in the menu bar, and **Tools > Scripts**, where you can give it shortcuts |
| **State** | Built and tested, but it has had less time in the real application. [Tell us](https://github.com/TikWorks/tik-manager5/issues) what breaks. |

## Good to know

- The plugin is switched on for you. There is nothing to tick in the Python Plugin Manager.
- Publishing writes a copy of the document, an image, a layered PSD, and an SVG when there are vector
  layers.
- **Reference** adds a file layer that the Scene Inventory can update in place. **Import** copies the
  pixels into a paint layer.

## What it can check, write and bring in

This list comes from the plugins Tik Manager ships. Which of them a publish runs is up to the
[category](../studio_guide/categories.md), and you can [write your own](../developers_guide/plugins.md).

```{tik-plugins} krita
```

## What the installer writes

The `tik_manager5_menu` plugin in `pykrita` (`%APPDATA%\krita`, `~/.local/share/krita`, `~/Library/Application Support/krita`), switched on in `kritarc`.
