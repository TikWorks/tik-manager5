# Installing for a whole studio

## Windows, without a click

```
TikManager5-<version>-win-x64-setup.exe /VERYSILENT /SUPPRESSMSGBOXES /ALLUSERS /STUDIO="\\nas\studio"
```

| Option | What it does |
|---|---|
| `/ALLUSERS` | Installs for everyone on the computer. Needs an administrator. |
| `/CURRENTUSER` | Installs for one person, without admin rights. This is the default. |
| `/STUDIO="..."` | The studio folder everyone on this computer starts with. |
| `/DCC=maya,houdini` | Only these applications get the Tik Manager menu. |
| `/NODCC` | None of them do. |

Without `/DCC` or `/NODCC`, every application found gets it.

## Linux and macOS

```
./install.sh --studio /mnt/studio --dcc maya,nuke
```

`--no-dcc` leaves the applications alone. Without a terminal to ask in, it installs into all
of them.

With the `.deb`, the program is shared but the menu in each application is per person. Everyone
runs `tik dcc install --pick` once.

## Changing it later

| | |
|---|---|
| Which studio does this computer use, and why? | `tik defaults show` |
| Use another one | `tik defaults set --studio PATH` |
| Which applications have the menu? | `tik dcc list` |
| Add or remove it | `tik dcc install maya`, `tik dcc install maya --uninstall` |

A person's own choice in the settings comes first, then `TIK_STUDIO` in the environment, then what the
installer set. A launcher can use `TIK_STUDIO` to pick a studio for one session.

The studio can also give everyone its projects folder, bookmarks and viewers. Set them in
**Settings > Studio > Projects** and **Viewers**, and they reach everybody at once.

## An application in an unusual place

Tik Manager looks in the usual install folders, the Windows registry and `PATH`. For anything else, set
a variable to the program itself:

`TIK_MAYA_EXE`, `TIK_HOUDINI_EXE`, `TIK_NUKE_EXE`, `TIK_BLENDER_EXE`, `TIK_3DSMAX_EXE`,
`TIK_KRITA_EXE`, `TIK_PHOTOSHOP_EXE`, `TIK_SUBSTANCE_EXE`, `TIK_MARI_EXE`, `TIK_KATANA_EXE`,
`TIK_GAFFER_EXE`, `TIK_CINEMA4D_EXE`, `TIK_ZBRUSH_EXE`, `TIK_AFFINITY_EXE`.

What Tik Manager writes into each application, and where, is on [its page](../installation.md#your-application).

## Updates

Nothing is fetched from the network unless someone turns it on. A studio can say which version it
has approved in **Settings > Studio > Updates**, and the hub then offers that one and no other.

## What is installed

| Folder | What |
|---|---|
| `python/` | Tik Manager's own Python, with PySide6 for the hub |
| `src/` | The engine (`tik_manager5`) |
| `bridge/` | The part that runs inside the applications (`tik_bridge`) |
| `hub/` | The hub |
| `bin/` | `tik` and `tik-hub` |
| `wheels/` | The engine as a wheel, to install into another Python with pip |

On Windows this is in `%LOCALAPPDATA%\Programs\TikManager5`, on macOS inside `TikManager.app`, and on Linux in
`~/.local/share/tik-manager5` or `/opt/tik-manager5`.

Releases for Windows are [signed](https://github.com/TikWorks/tik-manager5/blob/main/docs/code-signing-policy.md), and Tik Manager
[sends nothing](https://github.com/TikWorks/tik-manager5/blob/main/docs/privacy.md) about you or your work anywhere.
