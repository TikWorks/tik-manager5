# Install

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
:alt: The Tik Manager menu in Blender's top bar, with Tik Manager, New Version and Publish Scene
:width: 100%

The menu in Blender. Every application gets the same three tools. A few keep them in another
place: see [your application's page](../dcc/index.md).
```

No menu? Open a **new** terminal (Command Prompt on Windows) and run:

```
tik dcc list
```

It lists every application it found and whether Tik Manager is in it.
`tik dcc install --pick` asks again which ones to install into. If yours is not in the list,
see [Troubleshooting](../help/troubleshooting.md#my-dcc-has-no-tik-manager-menu).

## The first start

The hub asks three things once: the folder your projects live in, the studio folder (leave it
empty if you have none) and how people are known. **Skip for Now** is fine. All of it is in
**Settings** later.

```{image} /images/hub/first-run.webp
:alt: The card the hub shows on its first start
```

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
[Installing for a whole studio](../studio/deploy.md).
:::

Next: [Your first project](first-project.md).
