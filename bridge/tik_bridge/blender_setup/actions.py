"""What the Blender add-on's operators call. Blender reports ``(level, message)`` pairs.

Kept apart from the add-on so it imports (and is tested) without Blender;
``bpy`` is only touched by ``show_qt_panel``.

Python 3.9 syntax.
"""

from __future__ import annotations

import os
import sys
from typing import List, Optional, Tuple

from tik_bridge import dcc_launch
from tik_bridge.handlers.blender import BlenderHandler
from tik_bridge.session import find_project_root

__all__ = [
    "context_label",
    "make_session",
    "new_work",
    "refresh",
    "run",
    "show_qt_panel",
    "category_items",
]

Report = Tuple[str, str]

_STATE = {"panel": None, "handler": None, "session": None, "root": None, "label": None}


def _handler():
    if _STATE["handler"] is None:
        _STATE["handler"] = BlenderHandler()
    return _STATE["handler"]


def make_session(handler=None):
    """``(session, None)``, or ``(None, why not)``. Reused while the project stays the same."""
    handler = handler or _handler()
    root = os.environ.get("TIK_PROJECT_ROOT") or find_project_root(handler.current_scene())
    cached = _STATE["session"]
    if cached is not None and root and root == _STATE["root"] and cached.handler is handler:
        return cached, None
    reasons: List[str] = []
    session = dcc_launch.make_session(handler, reasons.append)
    _STATE["session"], _STATE["root"] = session, (root if session is not None else None)
    return session, (reasons[0] if reasons else None)


def _report(result) -> Report:
    if not result.ok:
        return "ERROR", result.message
    if result.fell_back:
        return "WARNING", result.message
    return "INFO", result.message


def run(action: str, notes: str = "", handler=None) -> Report:
    """Run one of ``dcc_launch.ACTIONS``."""
    session, why = make_session(handler)
    if session is None:
        return "ERROR", str(why)
    report = _report(dcc_launch.run_action(session, action, notes))
    _refreshed(handler)
    return report


def new_work(category_id: str, name: str, notes: str = "", handler=None) -> Report:
    """TM4's Save New Work: the open file becomes work ``name`` in ``category_id``."""
    session, why = make_session(handler)
    if session is None:
        return "ERROR", str(why)
    if not category_id:
        return "ERROR", "Pick a category for the work."
    report = _report(session.new_work(category_id, name.strip(), notes))
    _refreshed(handler)
    return report


def category_items(handler=None) -> List[Tuple[str, str, str]]:
    """``EnumProperty`` items for the Save New Work category picker."""
    session, _why = make_session(handler)
    if session is None:
        return []
    return [(c.category_id, c.label, "") for c in session.categories()]


def context_label(handler=None, refresh: bool = False) -> str:
    """The panel's context line. Cached: panels redraw often; pass ``refresh`` to re-read."""
    if _STATE["label"] is not None and not refresh:
        return _STATE["label"]
    handler = handler or _handler()
    session, _why = make_session(handler)
    if session is None:
        label = "Untitled scene" if not handler.current_scene() else "Not in a Tik Manager project"
    else:
        label = session.context_label()
    _STATE["label"] = label
    return label


def _refreshed(handler=None) -> None:
    """After an action or a file load: re-read the context and refresh the Qt panel."""
    context_label(handler, refresh=True)
    panel = _STATE["panel"]
    if panel is not None:
        try:
            panel.refresh()
        except RuntimeError:
            _STATE["panel"] = None


def refresh(handler=None) -> str:
    """Re-read the context (the add-on calls it after every file load)."""
    _refreshed(handler)
    return str(_STATE["label"])


def show_qt_panel(handler=None) -> Report:
    """TM4's way: a ``QApplication`` inside Blender and an unparented window.

    Blender runs no Qt event loop, so a timer pumps Qt events while the panel
    is visible.
    """
    import bpy

    from tik_bridge import qt

    if not qt.available():
        return "ERROR", "The Qt panel needs PySide6 or PySide2 in Blender's Python."
    session, why = make_session(handler)
    if session is None:
        return "ERROR", str(why)
    app = qt.QtWidgets.QApplication.instance() or qt.QtWidgets.QApplication(
        list(sys.argv[:1]) or ["blender"]
    )
    panel = dcc_launch.show_floating_panel(session, parent=None, previous=_STATE["panel"])
    panel.setWindowFlags(panel.windowFlags() | qt.qt_enum("WindowType", "WindowStaysOnTopHint"))
    panel.show()
    _STATE["panel"] = panel

    def pump() -> Optional[float]:
        current = _STATE["panel"]
        try:
            visible = current is not None and current.isVisible()
        except RuntimeError:
            visible = False
        app.processEvents()
        return 0.02 if visible else None  # None unregisters the timer

    bpy.app.timers.register(pump, first_interval=0.02)
    return "INFO", "Tik Manager panel opened."
