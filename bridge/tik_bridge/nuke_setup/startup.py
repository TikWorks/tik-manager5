"""What runs when Nuke starts with Tik Manager (the ``menu.py`` block, or the site
folder's ``menu.py``).

* The script's project directory follows the project: whenever a script is opened or
  saved, it is set to the project the script is in (TM4 set it only from its Set
  Project), so relative paths resolve in the project; the modified flag is kept.
* An attached hub hears about every open, save and close (``launch.notify``). An open or
  close first drops the ingests held for the script before (``launch.scene_replaced``).

Nothing here imports the engine: a Nuke whose Python cannot run it still starts.

Python 3.9 syntax.
"""

from __future__ import annotations

import os

__all__ = ["on_script_event", "on_script_load", "run", "update_project_directory"]

_STATE = {"registered": False}


def update_project_directory() -> str:
    from tik_bridge.handlers.nuke import NukeHandler, set_project_directory
    from tik_bridge.session import find_project_root

    root = find_project_root(NukeHandler().current_scene()) or os.environ.get(
        "TIK_PROJECT_ROOT", ""
    )
    if root:
        set_project_directory(root)
    return root or ""


def on_script_event() -> None:
    try:
        update_project_directory()
    except Exception as exc:  # a script event never breaks on Tik Manager
        print("Tik Manager: %s" % exc)
    from tik_bridge.nuke_setup import launch

    launch.notify()


def _scene_replaced() -> None:
    from tik_bridge.nuke_setup import launch

    try:
        launch.scene_replaced()
    except Exception as exc:  # a script event never breaks on Tik Manager
        print("Tik Manager: %s" % exc)


def on_script_load() -> None:
    """Another script is open: what was held for the one before never came into it."""
    _scene_replaced()
    on_script_event()


def _on_close() -> None:
    from tik_bridge.nuke_setup import launch

    _scene_replaced()
    launch.notify()


def run() -> None:
    """Register the script callbacks, once."""
    import nuke

    if _STATE["registered"]:
        return
    nuke.addOnScriptLoad(on_script_load)
    nuke.addOnScriptSave(on_script_event)
    nuke.addOnScriptClose(_on_close)
    _STATE["registered"] = True
    if nuke.GUI:
        # Launched from the hub (TM5-174): serve it, so it attaches to this Nuke on its own.
        from tik_bridge.nuke_setup import launch

        launch.ATTACH.attach_on_start()
