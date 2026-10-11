"""Open Tik Manager's main window in Maya, or run one of its actions from a menu or shelf.

Ported from TM4's ``main.launch(dcc="Maya")``: the main window is parented to Maya's
window and replaces an open copy. TM4's "New Version" and "Publish Scene" shelf buttons
ran the main window's own action without showing it (``dont_show=True``); ``run_action``
does the same, so they ask for notes, check the scene and report exactly as the window
does. Nothing here needs a scene or ``TIK_PROJECT_ROOT``: with no project the main window
opens on its empty state and SET picks one.

Python 3.9 syntax.
"""

from __future__ import annotations

from tik_bridge.handlers.maya import MayaHandler

__all__ = ["main_ui", "show_main_ui", "show_panel", "run_action"]

_WINDOW = {"widget": None}


def _alive(widget) -> bool:
    try:
        widget.objectName()  # raises once Maya deleted the Qt object
    except RuntimeError:
        return False
    return True


def main_ui(show: bool = True):
    """The main window. ``show=True`` opens a fresh one (closing an open copy, as TM4 does);
    ``show=False`` returns the open one, or a hidden new one, for running an action."""
    from tik_bridge.ui.main_window import TikMainWindow

    current = _WINDOW["widget"]
    if current is not None and not _alive(current):
        current = None
    if current is not None and not show:
        return current
    if current is not None:
        current.close()
        current.deleteLater()
    handler = MayaHandler()
    window = TikMainWindow(handler, parent=handler.main_window())
    _WINDOW["widget"] = window
    if show:
        window.show()
        window.raise_()
    return window


def show_main_ui():
    """TM4's "Main UI" shelf button."""
    return main_ui(show=True)


def show_panel():
    """Shelves made by earlier Tik Manager 5 builds call this; it opens the main window."""
    return show_main_ui()


def run_action(action: str, notes: str = ""):
    """Run one main-window action without showing the window. ``notes`` is unused: the
    window's dialogs ask for them, as TM4's do."""
    window = main_ui(show=False)
    actions = {
        "increment_version": window.on_increment_version,
        "publish": window.on_publish_scene,
        "save_new_work": window.on_new_work,
        "open_hub": window.on_open_hub,
    }
    if action == "save":  # earlier builds' "Save": TM4 has none; Increment Version saves
        action = "increment_version"
    if action not in actions:
        raise ValueError("unknown action %r" % action)
    if window.session is None:
        if action == "open_hub":
            return window.on_open_hub()
        # No project yet: open the window so the artist can set one, as TM4 asks first.
        return show_main_ui()
    return actions[action]()
