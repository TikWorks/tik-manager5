"""Drag and drop this file into a Maya viewport to install Tik Manager 5's Maya module."""

import os
import sys


def onMayaDroppedPythonFile(*args, **kwargs):
    from maya import cmds

    if sys.version_info[:2] < (3, 9):
        cmds.confirmDialog(
            title="Tik Manager",
            message="Tik Manager needs Maya's Python 3.9 or newer.",
            button=["OK"],
        )
        return
    bridge = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if bridge not in sys.path:
        sys.path.append(bridge)
    from tik_bridge.maya_setup import engine_src_dir, install_module, menu

    # This session gets the paths the .mod file gives every later Maya start.
    engine = engine_src_dir()
    if engine and engine not in sys.path:
        sys.path.append(engine)

    path = install_module()
    menu.install()
    cmds.confirmDialog(
        title="Tik Manager",
        message="Tik Manager installed (%s).\nThe menu and shelf load on every Maya start." % path,
        button=["OK"],
    )
