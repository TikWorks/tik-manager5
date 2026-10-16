"""Tik Manager 5 Maya startup: add the menu and shelf once the UI exists."""

from maya import cmds


def _tik_install():
    try:
        from tik_bridge.maya_setup import menu
    except ImportError as exc:
        cmds.warning("Tik Manager bridge is not on the Python path: %s" % exc)
        return
    menu.install()
    # Launched from the hub (TM5-174): serve it, so it attaches to this Maya on its own.
    from tik_bridge.maya_setup import launch

    launch.attach_on_start()


if not cmds.about(batch=True):
    cmds.evalDeferred(_tik_install, lowestPriority=True)
