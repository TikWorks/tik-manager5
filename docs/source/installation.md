# Installation

Tik Manager installs without admin rights and without a network connection. It brings its own
Python, so there is nothing to install first. Close your DCCs before you start, or
restart them afterwards.

Download the file for your computer from the
[releases page](https://github.com/TikWorks/tik-manager5/releases):

::::::{tab-set}
:sync-group: os

:::::{tab-item} Windows
:sync: windows

**File:** `TikManager5-<version>-win-x64-setup.exe` (Windows 10 or 11, 64-bit)

1. Double-click it and click **Install**.
2. **Install into your DCCs** lists the applications it found. Leave the ones you use ticked
   and click **Next**.
3. Click **Finish**. The hub starts.

After that, the hub is in the Start menu as **Tik Manager Hub**.

:::{admonition} "Windows protected your PC"
:class: note
You may see this when a build is not signed. Click **More info**, then **Run anyway**.
See the [code signing policy](https://github.com/TikWorks/tik-manager5/blob/main/docs/code-signing-policy.md):
free code signing provided by [SignPath.io](https://about.signpath.io), certificate by
[SignPath Foundation](https://signpath.org).
:::
:::::

:::::{tab-item} macOS
:sync: macos

**File:** `TikManager5-<version>-osx-arm64.dmg` (Apple silicon) or `-osx-x64.dmg` (Intel)

1. Open it and drag **TikManager** onto **Applications**.
2. In the same window, double-click **Install into DCCs.command**. It lists the applications
   it found; press Enter for all of them.
3. Start **TikManager** from Applications.

:::{admonition} macOS refuses to open it
:class: note
Right-click **TikManager** in Applications, choose **Open**, then **Open** again. Do the same
for **Install into DCCs.command**. This is needed once.
:::

A release that has no `.dmg` has a `.tar.gz` for macOS instead. Unpack it and run
`install.sh`, as on Linux.
:::::

:::::{tab-item} Linux
:sync: linux

On Debian, Ubuntu and their relatives, use the `.deb`:

```
sudo apt install ./tik-manager5_<version>_amd64.deb
tik dcc install --pick
```

On any other distribution, or without root, use the `.tar.gz`:

```
tar -xzf tik-manager5-<version>-linux-x64.tar.gz
tik-manager5-<version>-linux-x64/install.sh
```

Both add **Tik Manager Hub** to your applications menu. The second line of the first way asks which
applications get the Tik Manager menu; `install.sh` asks by itself.
:::::
::::::

## Check that it worked

Start one of your applications. There is a **Tik Manager** menu in its menu bar:

```{figure} /images/dcc/blender-menu.webp
:alt: The Tik Manager menu in Blender's top bar, with Tik Manager, New Version, Publish Scene and Send to Review
:width: 100%

The menu in Blender. Every application gets the same four tools. A few keep them in another
place: see [your application's page](#your-application).
```

No menu? Open a **new** terminal (Command Prompt on Windows) and run:

```
tik dcc list
```

It lists every application it found and whether Tik Manager is in it.
`tik dcc install --pick` asks again which ones to install into. If yours is not in the list,
see [Troubleshooting](faq.md#my-dcc-has-no-tik-manager-menu).

## The first start

The hub asks three things once: the folder your projects live in, the studio folder (leave it
empty if you have none) and how people are known. **Skip for Now** is fine. All of it is in
**Settings** later.

```{image} /images/hub/first-run.webp
:alt: The card the hub shows on its first start
```

## Your application

Every application gets the same four tools, usually in a **Tik Manager** menu:

| | |
|---|---|
| **Tik Manager** | Opens the hub, attached to this application and in front of it. |
| **New Version** | Saves the open scene as its next work version. |
| **Publish Scene** | Checks, writes and publishes the open work version. |
| **Send to Review** | Sends the open work version [for review](user_guide/review.md), as it was last saved. |

What you do with them is the same everywhere, and is described in the [User Guide](user_guide.md). These
pages say what is particular to each application.

| Application | Works with | Tik Manager is in |
|---|---|---|
| ![](/images/dcc/logos/maya.png){width=20px} [Maya](installation/maya.md) | 2023 or newer | menu, shelf, hotkeys |
| ![](/images/dcc/logos/houdini.png){width=20px} [Houdini](installation/houdini.md) | 19.5 or newer | menu, shelf, Tik Import nodes |
| ![](/images/dcc/logos/nuke.png){width=20px} [Nuke](installation/nuke.md) | 15 or newer | menu, toolbar |
| ![](/images/dcc/logos/blender.png){width=20px} [Blender](installation/blender.md) | 3.1 or newer | top bar, 3D View sidebar |
| ![](/images/dcc/logos/3dsmax.png){width=20px} [3ds Max](installation/3dsmax.md) | 2024 or newer | menu, macros |
| ![](/images/dcc/logos/substance.png){width=20px} [Substance 3D Painter](installation/substance.md) | with Python 3.9 or newer | menu |
| ![](/images/dcc/logos/mari.png){width=20px} [Mari](installation/mari.md) | 7 or newer | menu |
| ![](/images/dcc/logos/katana.png){width=20px} [Katana](installation/katana.md) | 6 or newer | shelf |
| ![](/images/dcc/logos/gaffer.png){width=20px} [Gaffer](installation/gaffer.md) | 1.3 or newer | menu |
| ![](/images/dcc/logos/krita.png){width=20px} [Krita](installation/krita.md) | 5.2 or newer | menu |
| ![](/images/dcc/logos/cinema4d.png){width=20px} [Cinema 4D](installation/cinema4d.md) | 2023 or newer | menu |
| ![](/images/dcc/logos/zbrush.png){width=20px} [ZBrush](installation/zbrush.md) | 2026 or newer | ZPlugin menu |
| ![](/images/dcc/logos/photoshop.png){width=20px} [Photoshop](installation/photoshop.md) | 2023 (24.4) or newer | panel |
| ![](/images/dcc/logos/affinity.png){width=20px} [Affinity](installation/affinity.md) | 2 and 3 | its own program |

![](/images/dcc/logos/trigger3.png){width=20px} [Trigger](installation/trigger.md), the rigging tool for Maya, has a page of its own. Unreal is not available yet.

### Install into another application

Installed a new application, or changed your mind?

```
tik dcc list             # what was found, and where Tik Manager is
tik dcc install --pick   # choose from the list
tik dcc install maya     # just this one
tik dcc install maya --uninstall
```

Restart the application afterwards.

### Without a window

In a batch session (`mayapy`, `hython`, `nuke -t`, `blender -b`), New Version and Publish Scene run
without asking anything. [Automation](developers_guide/automation.md) has more about that.

## Updating and removing

To update, install the new version over the old one. Your projects and settings stay.

To remove it:

- **Windows:** Settings > Apps > Installed apps > Tik Manager 5 > Uninstall.
- **macOS:** run `tik dcc install --all --uninstall` in Terminal, then drag TikManager to the Bin.
- **Linux:** `install.sh --uninstall`. For the `.deb`, run `tik dcc install --all --uninstall`, then
  `sudo apt remove tik-manager5`.

Your projects are never touched.

:::{seealso}
Installing on many computers, silently, or with a studio folder already set is in
[Installing for a whole studio](studio_guide/deploy.md).
:::

Next: [Getting Started](getting_started.md).

```{toctree}
:hidden:

installation/maya
installation/houdini
installation/nuke
installation/blender
installation/3dsmax
installation/substance
installation/mari
installation/katana
installation/gaffer
installation/krita
installation/cinema4d
installation/zbrush
installation/photoshop
installation/affinity
installation/trigger
```
