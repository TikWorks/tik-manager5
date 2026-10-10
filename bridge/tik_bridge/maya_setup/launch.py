"""Open the panel in Maya, or run one action from a menu or shelf button.

Ported from TM4's ``Dcc.launch``: the panel docks through Maya's
``MayaQWidgetDockableMixin`` and an older copy's workspace control is closed
first. TM4's headless "New Version" / "Publish Scene" menu items become
``run_action``.

The project is the ``TIK_PROJECT_ROOT`` environment variable, or the nearest
folder above the open scene that holds a ``.tik`` folder.

Python 3.9 syntax.
"""

from __future__ import annotations

import os

from tik_bridge.handlers.maya import MayaHandler
from tik_bridge.session import EngineUnavailable, Session, find_project_root, open_engine

__all__ = ["make_session", "show_panel", "run_action"]

_PANEL = {"widget": None}


def _tell(message: str, title: str = "Tik Manager") -> None:
    from maya import cmds

    if cmds.about(batch=True):
        print("%s: %s" % (title, message))
    else:
        cmds.confirmDialog(title=title, message=message, button=["OK"])


def make_session(handler=None):
    """A ``Session`` for the open Maya scene, or None after telling the artist why not."""
    handler = handler or MayaHandler()
    root = os.environ.get("TIK_PROJECT_ROOT") or find_project_root(handler.current_scene())
    if not root:
        _tell("Open a scene inside a Tik Manager project, or set TIK_PROJECT_ROOT.")
        return None
    try:
        engine = open_engine(root)
    except EngineUnavailable as exc:
        _tell(str(exc))
        return None
    return Session(engine, handler)


def show_panel():
    """Show the dockable panel, replacing an open one."""
    from maya import cmds
    from maya.app.general.mayaMixin import MayaQWidgetDockableMixin

    from tik_bridge.panel import PANEL_OBJECT_NAME, TikPanel

    session = make_session()
    if session is None:
        return None
    control = PANEL_OBJECT_NAME + "WorkspaceControl"
    if cmds.workspaceControl(control, query=True, exists=True):
        cmds.workspaceControl(control, edit=True, close=True)
        cmds.deleteUI(control, control=True)

    class DockablePanel(MayaQWidgetDockableMixin, TikPanel):
        pass

    panel = DockablePanel(session, parent=session.handler.main_window())
    panel.show(dockable=True)
    _PANEL["widget"] = panel
    return panel


def run_action(action: str, notes: str = ""):
    """Run one panel action without the panel; report in a dialog. For menu and shelf items."""
    from maya import cmds

    session = make_session()
    if session is None:
        return None
    if action == "save":
        result = session.save(notes)
    elif action == "increment_version":
        if not cmds.about(batch=True):
            reply = cmds.promptDialog(
                title="Increment Version",
                message="Notes:",
                button=["Save", "Cancel"],
                defaultButton="Save",
                cancelButton="Cancel",
                dismissString="Cancel",
            )
            if reply != "Save":
                return None
            notes = cmds.promptDialog(query=True, text=True)
        result = session.increment_version(notes)
    elif action == "publish":
        result = session.publish(notes)
    elif action == "open_hub":
        result = session.open_hub()
    else:
        raise ValueError("unknown action %r" % action)
    if not result.ok or result.fell_back:
        _tell(result.message)
    else:
        cmds.inViewMessage(assistMessage=result.message, position="topCenter", fade=True)
    if _PANEL["widget"] is not None:
        try:
            _PANEL["widget"].refresh()
        except RuntimeError:  # the Qt object was deleted with its window
            _PANEL["widget"] = None
    return result
