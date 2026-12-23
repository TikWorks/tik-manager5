# Installing Tik Manager 5 (alpha)

Thank you for testing. This is an **alpha**: expect rough edges, and expect that a later
alpha may change how projects are stored. Use copies of real projects, not the originals.

Pick the file for your computer. Each one carries its own Python and Qt; you need no
Python, no admin rights and no internet connection. Each file has a `.sha256` beside it
(and all of them are in `SHA256SUMS`) if you want to check your download.

| Computer | File |
|---|---|
| Windows 10 or 11, 64-bit | `TikManager5-<version>-win-x64-setup.exe` |
| Mac with Apple silicon (M1 or newer) | `tik-manager5-<version>-osx-arm64.tar.gz` |
| Mac with an Intel processor | `tik-manager5-<version>-osx-x64.tar.gz` |
| Linux, 64-bit | `tik-manager5-<version>-linux-x64.tar.gz` |

Close your DCCs before installing, or restart them afterwards.

## Windows: the installer

1. Double-click `TikManager5-<version>-win-x64-setup.exe`.
2. The alpha is not signed yet, so Windows says "Windows protected your PC". Click
   **More info**, then **Run anyway**.
3. Tick the DCCs that should get the Tik Manager menu, click **Install**, then **Finish**.

It installs for you only (`%LOCALAPPDATA%\Programs\TikManager5`), adds **Tik Manager Hub**
to the Start menu and `tik` to new terminals. To remove it: **Settings > Apps > Installed
apps > Tik Manager 5 > Uninstall** (that also takes the menu out of your DCCs).

## macOS: manual install

In Terminal:

```
cd ~/Downloads
tar -xzf tik-manager5-<version>-osx-arm64.tar.gz      # or -osx-x64 on an Intel Mac
cd tik-manager5-<version>-osx-arm64
xattr -dr com.apple.quarantine .                      # macOS blocks downloaded programs otherwise
./install.sh
```

`install.sh` copies Tik Manager 5 to `~/.local/share/tik-manager5`, puts `tik` and
`tik-hub` in `~/.local/bin` and asks which DCCs get the Tik Manager menu (Enter for all).
Start the hub with `~/.local/bin/tik-hub` (or `tik-hub` once `~/.local/bin` is on your
PATH). `./install.sh --uninstall` removes everything again.

## Linux: manual install

```
tar -xzf tik-manager5-<version>-linux-x64.tar.gz
tik-manager5-<version>-linux-x64/install.sh
```

The same as macOS, plus a **Tik Manager Hub** entry in your applications menu.
`--dcc maya,nuke` names the DCCs instead of asking, `--no-dcc` skips them,
`--uninstall` removes everything.

## First steps

1. Start the hub. The first start asks for the folder your projects live in and a studio
   folder (leave it empty if you have none). **Skip for Now** is fine.
2. **Projects > New Project...** makes a project; **Projects > Import TM4 Project...**
   brings a Tik Manager 4 project in (it is copied, the TM4 project is left alone).
3. Right-click the tree for **New Subproject** and **New Task**, pick a task and a
   category, then **Launch** a DCC for it. Inside the DCC, the Tik Manager menu has
   **Save New Work**, **New Version**, **Publish Scene** and **Send to Review**.

## Reporting a problem

Say what you did, what you expected and what happened, with your OS, the DCC and its
version, and the Tik Manager version (**Help > About Tik Manager**, or `tik --version`).
**Help > Save Diagnostics...** in the hub writes everything else we need into one file:
attach it.
