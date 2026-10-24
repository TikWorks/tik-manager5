"""What runs when Houdini starts with the Tik Manager package (``pythonrc.py``).

* ``$JOB`` follows the project: on start (``TIK_PROJECT_ROOT``) and whenever a scene is
  opened or saved (the project the scene is in), so file parameters written as
  ``$JOB/...`` resolve on every machine and OS (TM4 set ``$JOB`` only from its own Set
  Project).
* An attached hub hears about every open, save and new scene (``launch.notify``).
* Tik Import loaders that follow LIVE or PROMOTED re-resolve when a scene opens.
* The Tik Import loader definitions are built and installed on the first start of
  Houdini with a UI (``loaders.ensure_assets``), so there is no installer step. hython
  only installs them when they exist: building them inside ``pythonrc.py`` crashes
  hython 20.5.

Nothing here imports the engine: a Houdini whose Python cannot run it still starts.

Python 3.9 syntax.
"""

from __future__ import annotations

import os

__all__ = ["on_hip_event", "run", "update_job"]

_STATE = {"registered": False}


def update_job() -> str:
    """Point ``$JOB`` at the open scene's project (or ``TIK_PROJECT_ROOT``). Returns it."""
    from tik_bridge.handlers.houdini import HoudiniHandler, set_job
    from tik_bridge.session import find_project_root

    root = find_project_root(HoudiniHandler().current_scene()) or os.environ.get(
        "TIK_PROJECT_ROOT", ""
    )
    if root:
        set_job(root)
    return root or ""


def on_hip_event(event_type) -> None:
    import hou

    events = hou.hipFileEventType
    if event_type not in (events.AfterLoad, events.AfterSave, events.AfterClear):
        return
    try:
        update_job()
        if event_type == events.AfterLoad:
            from tik_bridge.houdini_setup import loaders

            loaders.refresh_scene()
    except Exception as exc:  # a scene event never breaks on Tik Manager
        print("Tik Manager: %s" % exc)
    from tik_bridge.houdini_setup import launch

    if event_type in (events.AfterLoad, events.AfterClear):
        launch.scene_replaced()
    launch.notify()


def _ensure_assets(build: bool = True) -> None:
    try:
        from tik_bridge.houdini_setup import loaders

        if not loaders.ensure_assets(build=build):
            print("Tik Manager: Tik Import nodes are built on the first start of Houdini")
    except Exception as exc:  # no loaders, but everything else works
        print("Tik Manager: could not install the Tik Import nodes: %s" % exc)


def _attach_on_start() -> None:
    """Launched from the hub (TM5-174): serve it, so it attaches to this Houdini."""
    from tik_bridge.houdini_setup import launch

    launch.ATTACH.attach_on_start()


def run() -> None:
    """Register the scene callback (once) and set ``$JOB``; build the loaders after the
    UI is up (in hython only install them when they were built before)."""
    import hou

    if not _STATE["registered"]:
        hou.hipFile.addEventCallback(on_hip_event)
        _STATE["registered"] = True
    try:
        update_job()
    except Exception as exc:
        print("Tik Manager: %s" % exc)
    if hou.isUIAvailable():
        import hdefereval

        hdefereval.executeDeferred(_ensure_assets)
        hdefereval.executeDeferred(_attach_on_start)
    else:
        _ensure_assets(build=False)
