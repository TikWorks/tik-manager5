"""Finding the DCCs installed on this computer and installing the Tik Manager integration.

``detect`` looks for Maya, Houdini, Nuke and Blender in the usual install folders, the
Windows registry and ``PATH``; ``install`` writes the bridge's start-up files (Maya module,
Houdini package, Nuke ``init.py``/``menu.py`` blocks, Blender add-on) into each DCC's user
folders using the bridge's own setup code. Both work through a ``Host`` so tests can point
them at fake install trees and home folders for any operating system.

Standard library only; nothing here runs a DCC or needs the network.
"""

from tik_manager5.integrations.detect import DCCS, DccInstall, Host, detect
from tik_manager5.integrations.install import Action, find_bridge, install, uninstall

__all__ = [
    "DCCS",
    "Action",
    "DccInstall",
    "Host",
    "detect",
    "find_bridge",
    "install",
    "uninstall",
]
