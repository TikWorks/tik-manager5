# Maya

|  |  |
|---|---|
| **Works with** | Maya 2023 or newer |
| **Where to find it** | The **Tik Manager** menu and the **TikManager5** shelf |
| **State** | Tested end to end in the real application. |

```{figure} /images/dcc/maya-menu.webp
:alt: The Tik Manager menu and shelf in Maya

The Tik Manager menu and shelf in Maya
```

```{figure} /images/dcc/maya-hub.webp
:alt: The hub attached to Maya

The hub attached to Maya
```

## Hotkeys

| Keys | |
|---|---|
| `Ctrl+Alt+Shift+T` | Open the hub |
| `Ctrl+Alt+Shift+V` | New Version |
| `Ctrl+Alt+Shift+P` | Publish Scene |

They work once you use a hotkey set of your own, because Maya locks its default one. Make one in the
**Hotkey Editor**, where all four commands are listed. **Send to Review** has no
keys until you give it some.

## Good to know

- New works are saved as `.mb`, and publishes always are.
- **Reference** brings a published scene in as a Maya reference, and the Scene Inventory updates it in place. An
  Alembic comes in as a GPU cache when you reference it, and as geometry when you import it.
- **Tools** in the hub has **Set FPS**, **Set Frame Range** and **Apply Project Settings**.
- **Create Preview** makes a playblast of each camera, with the look you chose in the
  [preview settings](../user_guide/settings.md#preview).

## In pictures

```{figure} /images/dcc/maya-save-new-work.webp
:alt: Save New Work in Maya

**Save New Work**: a scene that is not in the project yet.
```

```{figure} /images/dcc/maya-increment.webp
:alt: New Version in Maya

**New Version**: straight from the menu, without the hub.
```

```{figure} /images/dcc/maya-inventory.webp
:alt: The Scene Inventory in Maya

What the scene uses, and whether there is something newer.
```

## What it can check, write and bring in

This list comes from the plugins Tik Manager ships. Which of them a publish runs is up to the
[category](../studio_guide/categories.md), and you can [write your own](../developers_guide/plugins.md).

```{tik-plugins} maya
```

## What the installer writes

`tik_bridge.mod` in `Documents\maya\modules` (macOS `~/Library/Preferences/Autodesk/maya/modules`, Linux `~/maya/modules`).
