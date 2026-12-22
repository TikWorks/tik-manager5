# Maya

|  |  |
|---|---|
| **Works with** | Maya 2023 or newer |
| **Where to find it** | The **Tik Manager** menu and the **TikManager5** shelf |
| **State** | Tested end to end in the real application. |

## Hotkeys

| Keys | |
|---|---|
| `Ctrl+Alt+Shift+T` | Open the hub |
| `Ctrl+Alt+Shift+V` | New Version |
| `Ctrl+Alt+Shift+P` | Publish Scene |

They work once you use a hotkey set of your own, because Maya locks its default one. Make one in the
**Hotkey Editor**, where the three commands are also listed.

## Good to know

- New works are saved as `.mb`, and publishes always are.
- **Reference** brings a published scene in as a Maya reference, and the Scene Inventory updates it in place. An
  Alembic comes in as a GPU cache when you reference it, and as geometry when you import it.
- **Tools** in the hub has **Set FPS**, **Set Frame Range** and **Apply Project Settings**.
- **Create Preview** makes a playblast of each camera, with the look you chose in the
  [preview settings](../studio/settings.md#preview).

## What it can check, write and bring in

This list comes from the plugins Tik Manager ships. Which of them a publish runs is up to the
[category](../studio/categories.md), and you can [write your own](../develop/plugins.md).

```{tik-plugins} maya
```

## What the installer writes

`tik_bridge.mod` in `Documents\maya\modules` (macOS `~/Library/Preferences/Autodesk/maya/modules`, Linux `~/maya/modules`).
