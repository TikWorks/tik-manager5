Tik Manager 5 for macOS (manual install)

This folder runs as it is: it carries its own Python with PySide6. Install it for
yourself (no admin rights, no network) from Terminal, in this folder:

    xattr -dr com.apple.quarantine .     # once: macOS blocks downloaded programs otherwise
    ./install.sh

That copies this folder to ~/.local/share/tik-manager5, adds `tik` and `tik-hub` to
~/.local/bin and installs the Tik Manager menu into the Maya, Houdini, Nuke, Blender and
other DCCs you pick (`./install.sh --no-dcc` skips that; `tik dcc install --pick` does it
later). Start the hub with:

    tik-hub

(add ~/.local/bin to your PATH, or run ~/.local/bin/tik-hub).

Remove everything again:

    ./install.sh --uninstall

Inside: python/ (a private CPython 3.13 with PySide6), src/ (the engine), bridge/ (the DCC
integration), hub/ (the desktop hub), bin/ (tik, tik-hub), wheels/ (the engine wheel),
licenses/.
