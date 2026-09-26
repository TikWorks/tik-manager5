"""Open the panel in Nuke, or run one action from the menu.

TM4 parented its window to Nuke's ``DockMainWindow``; the panel does the same
as a floating tool window. TM4's "New Version" / "Publish" items become
``run_action``.

Nuke 15 runs Python 3.10, below the in-process engine's 3.11: there the
session reports that the sidecar is not built yet. Nuke 16 (Python 3.11) runs
the engine in process.

Python 3.9 syntax.
"""

from __future__ import annotations

from tik_bridge import dcc_launch
from tik_bridge.handlers.nuke import NukeHandler

__all__ = ["make_session", "show_panel", "run_action"]

_PANEL = {"widget": None}


def _tell(message: str) -> None:
    import nuke

    if nuke.GUI:
        nuke.message(message)
    else:
        print("Tik Manager: " + message)


def make_session(handler=None):
    return dcc_launch.make_session(handler or NukeHandler(), _tell)


def show_panel():
    """Show the panel over Nuke's main window, replacing an open one."""
    session = make_session()
    if session is None:
        return None
    panel = dcc_launch.show_floating_panel(
        session, parent=session.handler.main_window(), previous=_PANEL["widget"]
    )
    _PANEL["widget"] = panel
    return panel


def run_action(action: str, notes: str = ""):
    """Run one panel action without the panel; report failures in a dialog."""
    import nuke

    session = make_session()
    if session is None:
        return None
    if action == "increment_version" and nuke.GUI:
        text = nuke.getInput("Increment Version notes:", "")
        if text is None:  # cancelled
            return None
        notes = text
    result = dcc_launch.run_action(session, action, notes)
    if not result.ok or result.fell_back:
        _tell(result.message)
    else:
        nuke.tprint("Tik Manager: " + result.message)
    if _PANEL["widget"] is not None:
        try:
            _PANEL["widget"].refresh()
        except RuntimeError:
            _PANEL["widget"] = None
    return result
