# Affinity

|  |  |
|---|---|
| **Works with** | Affinity 2 (Photo, Designer, Publisher) and Affinity 3 |
| **Where to find it** | **Tik Manager Affinity**, a program you start instead of a menu |
| **State** | Built and tested, but it has had less time in the real application. [Tell us](https://github.com/TikWorks/tik-manager5/issues) what breaks. |

Affinity takes no plugins, so Tik Manager works beside it instead of inside it. Start **Tik Manager Affinity**, and
pin it to your taskbar or Dock.

```{figure} /images/dcc/affinity-hub.webp
:alt: The hub in front of Affinity, with the lighthouse picture open

The hub next to Affinity
```

## How it works

1. **Load** a work version from the hub. Tik Manager opens a *working copy* of it in Affinity.
2. Work, and save with `Ctrl+S` as usual.
3. Click **New Version** or **Publish Scene** in the hub. Your working copy becomes the next version.

The saved versions are never touched while you work. If you load another version while your copy has changes, you
are asked first.

A document you started in Affinity comes in with **New Work from File**.

## What it cannot do

Pictures of the document, image or PDF exports, and bringing publishes in would need Affinity's help, so they are
not there. Export from Affinity and add the file with **New Work from File**.

## What it can check, write and bring in

This list comes from the plugins Tik Manager ships. Which of them a publish runs is up to the
[category](../studio_guide/categories.md), and you can [write your own](../developers_guide/plugins.md).

```{tik-plugins} affinity
```

## What the installer writes

Nothing in Affinity (it takes no plugins): the **Tik Manager Affinity** launcher in `%LOCALAPPDATA%\Tik\affinity` (macOS `~/Library/Application Support/Tik/affinity`).
