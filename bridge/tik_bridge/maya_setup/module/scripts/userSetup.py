"""Tik Manager 5 Maya startup: add the menu and shelf once the UI exists."""

from maya import cmds


def _tik_install():
    try:
        from tik_bridge.maya_setup import menu
    except ImportError as exc:
        cmds.warning("Tik Manager bridge is not on the Python path: %s" % exc)
        return
    menu.install()


if not cmds.about(batch=True):
    cmds.evalDeferred(_tik_install, lowestPriority=True)
