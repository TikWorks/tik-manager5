"""Open the panel in Houdini, or run one action from the menu or shelf.

TM4 opened its main window parented to ``hou.qt.mainWindow()``; the panel
does the same as a floating tool window. TM4's "New Version" / "Publish
Scene" shelf tools become ``run_action``.

Python 3.9 syntax.
"""

from __future__ import annotations

from tik_bridge import dcc_launch
from tik_bridge.handlers.houdini import HoudiniHandler

__all__ = ["make_session", "show_panel", "run_action"]

_PANEL = {"widget": None}


def _tell(message: str, title: str = "Tik Manager") -> None:
    import hou

    if hou.isUIAvailable():
        hou.ui.displayMessage(message, title=title)
    else:
        print("%s: %s" % (title, message))


def make_session(handler=None):
    return dcc_launch.make_session(handler or HoudiniHandler(), _tell)


def show_panel():
    """Show the panel over Houdini's main window, replacing an open one."""
    session = make_session()
    if session is None:
        return None
    panel = dcc_launch.show_floating_panel(
        session, parent=session.handler.main_window(), previous=_PANEL["widget"]
    )
    _PANEL["widget"] = panel
    return panel


def run_action(action: str, notes: str = ""):
    """Run one panel action without the panel; report in a dialog or the status bar."""
    import hou

    session = make_session()
    if session is None:
        return None
    if action == "increment_version" and hou.isUIAvailable():
        button, text = hou.ui.readInput(
            "Notes:",
            buttons=("Save", "Cancel"),
            default_choice=0,
            close_choice=1,
            title="Increment Version",
        )
        if button != 0:
            return None
        notes = text
    result = dcc_launch.run_action(session, action, notes)
    if not result.ok or result.fell_back:
        _tell(result.message)
    elif hou.isUIAvailable():
        hou.ui.setStatusMessage("Tik Manager: " + result.message)
    else:
        print("Tik Manager: " + result.message)
    if _PANEL["widget"] is not None:
        try:
            _PANEL["widget"].refresh()
        except RuntimeError:  # the Qt object was deleted with its window
            _PANEL["widget"] = None
    return result
