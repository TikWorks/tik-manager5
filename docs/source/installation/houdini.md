# Houdini

|  |  |
|---|---|
| **Works with** | Houdini 19.5 or newer. The Tik Import nodes need Houdini 20 |
| **Where to find it** | The **Tik Manager** menu and shelf |
| **State** | Tested end to end in the real application. |

```{figure} /images/dcc/houdini-menu.webp
:alt: The Tik Manager menu in Houdini

The Tik Manager menu in Houdini
```

```{figure} /images/dcc/houdini-hub.webp
:alt: The hub attached to Houdini

The hub attached to Houdini
```

## Tik Import nodes

Houdini gets two nodes that load a publish: **Tik Import** for SOPs, and one for LOPs.

1. Drop one and press **Pick Publish...**
2. Choose whether it follows **LIVE**, **PROMOTED** or one version number.

Nodes that follow LIVE or PROMOTED pick up new versions when the scene opens. The node remembers the publish and
not its path, so renaming a task never breaks it.

## Good to know

- `$JOB` is set to the project on every start, open and save. Paths written as `$JOB/...` work on every
  computer.
- The nodes are built on Houdini's first start, into `otls/tik_manager5_loaders.hda` in your user folder.

## What it can check, write and bring in

This list comes from the plugins Tik Manager ships. Which of them a publish runs is up to the
[category](../studio_guide/categories.md), and you can [write your own](../developers_guide/plugins.md).

```{tik-plugins} houdini
```

## What the installer writes

`packages/tik_bridge.json` in each version's user folder (`houdini20.5`).
