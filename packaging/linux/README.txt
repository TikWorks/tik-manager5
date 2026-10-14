Tik Manager 5 for Linux (x86-64)

Install for yourself (no root, no network):

    ./install.sh

That copies this folder to ~/.local/share/tik-manager5, adds `tik` and `tik-hub` to
~/.local/bin, adds "Tik Manager Hub" to your applications menu and installs the Tik Manager
menu into every Maya, Houdini, Nuke and Blender it finds (`./install.sh --no-dcc` skips that;
`tik dcc install --all` does it later).

Remove everything again:

    ./install.sh --uninstall

Inside: python/ (a private CPython 3.13 with PySide6), src/ (the engine), bridge/ (the DCC
integration), hub/ (the desktop hub), bin/ (tik, tik-hub), wheels/ (the engine wheel, to pip
install into another Python 3.10+), licenses/.
