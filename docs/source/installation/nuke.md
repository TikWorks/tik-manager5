# Nuke

|  |  |
|---|---|
| **Works with** | Nuke 15 or newer |
| **Where to find it** | The **Tik Manager** menu and toolbar |
| **State** | Tested end to end in the real application. |

```{figure} /images/dcc/nuke-menu.webp
:alt: The Tik Manager menu in Nuke

The Tik Manager menu in Nuke
```

```{figure} /images/dcc/nuke-hub.webp
:alt: The hub attached to Nuke

The hub attached to Nuke
```

## Good to know

- Publishing renders every enabled Write node through the frame range set for the category, and records
  the colorspace of each output.
- The script's project directory is set to its Tik Manager project, so Read and Write paths can stay
  relative.
- Read nodes made by Tik Manager remember their publish, so the Scene Inventory can update them.

:::{dropdown} Installing through a shared NUKE_PATH folder
A studio that loads its Nuke plugins from one shared folder can have the two files written there
instead of in everyone's `~/.nuke`:

```python
from tik_bridge import nuke_setup

nuke_setup.write_site_folder("/mnt/studio/nuke")
```
:::

## What it can check, write and bring in

This list comes from the plugins Tik Manager ships. Which of them a publish runs is up to the
[category](../studio_guide/categories.md), and you can [write your own](../developers_guide/plugins.md).

```{tik-plugins} nuke
```

## What the installer writes

A marked block in `~/.nuke/init.py` and `menu.py`; the rest of those files is left alone.
