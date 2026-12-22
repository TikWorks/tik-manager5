# ZBrush

|  |  |
|---|---|
| **Works with** | ZBrush 2026 or newer. Older versions have no Python and cannot run it |
| **Where to find it** | **ZPlugin > Tik Manager** |
| **State** | Built and tested, but it has had less time in the real application. [Tell us](https://github.com/TikWorks/tik-manager5/issues) what breaks. |

:::{important}
Start ZBrush once before you install Tik Manager. If you installed first, start ZBrush and then run
`tik dcc install zbrush`.
:::

```{figure} /images/dcc/zbrush-menu.webp
:alt: Tik Manager in the ZPlugin menu of ZBrush

Tik Manager in the ZPlugin menu of ZBrush
```

## Good to know

- A work is a whole project (`.zpr`) or a single tool (`.ztl`).
- ZBrush cannot tell whether something changed since the last save, so **Publish Scene** always saves a new
  work version first. Nothing you sculpted is left out.
- ZBrush runs Python only when asked to. When the hub needs something from it, it presses **Hub Sync** (`Alt+K`)
  for you. It waits while you are sculpting or a ZBrush window is open.
- Sending [local files](../user_guide/local_work.md) to the studio does not need ZBrush, so it does not interrupt
  you.
- Others see that you have a work open from when you open or save it with Tik Manager. ZBrush cannot keep that up
  to date in between.
- A published `.ztl` loads as a tool. An OBJ, FBX or GoZ becomes a tool of its own, and never replaces the one you
  have open.

## What it can check, write and bring in

This list comes from the plugins Tik Manager ships. Which of them a publish runs is up to the
[category](../studio_guide/categories.md), and you can [write your own](../developers_guide/plugins.md).

```{tik-plugins} zbrush
```

## What the installer writes

2026 and newer only (2025 and older have no Python, so the install is skipped and says so): `tik_manager5.py` in `ZStartup\ZPlugs64` of ZBrush's asset folder `%APPDATA%\Maxon\Maxon ZBrush 2026_<id>` (ZBrush runs it on every start) and in `%LOCALAPPDATA%\Tik\zbrush` (macOS `~/Library/Application Support/Tik/zbrush`), which the hub adds to `ZBRUSH_PLUGIN_PATH` when it starts ZBrush.
