# Your application

Every application gets the same three tools, usually in a **Tik Manager** menu:

| | |
|---|---|
| **Tik Manager** | Opens the hub, attached to this application and in front of it. |
| **New Version** | Saves the open scene as its next work version. |
| **Publish Scene** | Checks, writes and publishes the open work version. |

What you do with them is the same everywhere, and is described in [Everyday work](../artist/index.md). These
pages say what is particular to each application.

| Application | Works with | Tik Manager is in |
|---|---|---|
| [Maya](maya.md) | 2023 or newer | menu, shelf, hotkeys |
| [Houdini](houdini.md) | 19.5 or newer | menu, shelf, Tik Import nodes |
| [Nuke](nuke.md) | 15 or newer | menu, toolbar |
| [Blender](blender.md) | 3.1 or newer | top bar, 3D View sidebar |
| [3ds Max](3dsmax.md) | 2024 or newer | menu, macros |
| [Substance 3D Painter](substance.md) | with Python 3.9 or newer | menu |
| [Mari](mari.md) | 7 or newer | menu |
| [Katana](katana.md) | 6 or newer | shelf |
| [Gaffer](gaffer.md) | 1.3 or newer | menu |
| [Krita](krita.md) | 5.2 or newer | menu |
| [Cinema 4D](cinema4d.md) | 2023 or newer | menu |
| [ZBrush](zbrush.md) | 2026 or newer | ZPlugin menu |
| [Photoshop](photoshop.md) | 2023 (24.4) or newer | panel |
| [Affinity](affinity.md) | 2 and 3 | its own program |

[Trigger](trigger.md), the rigging tool for Maya, has a page of its own. Unreal is not available yet.

## Install into another application

Installed a new application, or changed your mind?

```
tik dcc list             # what was found, and where Tik Manager is
tik dcc install --pick   # choose from the list
tik dcc install maya     # just this one
tik dcc install maya --uninstall
```

Restart the application afterwards.

## Without a window

In a batch session (`mayapy`, `hython`, `nuke -t`, `blender -b`), New Version and Publish Scene run
without asking anything. [Automation](../develop/automation.md) has more about that.

```{toctree}
:hidden:

maya
houdini
nuke
blender
3dsmax
substance
mari
katana
gaffer
krita
cinema4d
zbrush
photoshop
affinity
trigger
```
