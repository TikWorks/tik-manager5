"""What the Houdini, Nuke and Blender launchers share: session, actions, a floating panel.

Maya's launcher (``maya_setup/launch.py``) predates this and keeps its own
copy of the same steps. The project is ``TIK_PROJECT_ROOT`` or the nearest
folder above the open scene that holds a ``.tik`` folder.

Python 3.9 syntax.
"""

from __future__ import annotations

import os
from typing import Callable, Optional

from tik_bridge.session import EngineUnavailable, Session, find_project_root, open_engine

__all__ = ["ACTIONS", "make_session", "run_action", "show_floating_panel"]

#: The actions a menu, shelf or add-on button can run without the panel.
ACTIONS = ("save", "increment_version", "publish", "open_hub")


def make_session(handler, tell: Callable[[str], None]) -> Optional[Session]:
    """A ``Session`` for the open scene, or None after telling the artist why not."""
    root = os.environ.get("TIK_PROJECT_ROOT") or find_project_root(handler.current_scene())
    if not root:
        tell("Open a scene inside a Tik Manager project, or set TIK_PROJECT_ROOT.")
        return None
    try:
        engine = open_engine(root)
    except EngineUnavailable as exc:
        tell(str(exc))
        return None
    return Session(engine, handler)


def run_action(session: Session, action: str, notes: str = ""):
    """Run one of ``ACTIONS`` and return its ``ActionResult``."""
    if action == "save":
        return session.save(notes)
    if action == "increment_version":
        return session.increment_version(notes)
    if action == "publish":
        return session.publish(notes)
    if action == "open_hub":
        return session.open_hub()
    raise ValueError("unknown action %r" % action)


def show_floating_panel(session: Session, parent=None, previous=None):
    """Show a ``TikPanel`` as its own window over ``parent``; closes ``previous``."""
    from tik_bridge import qt
    from tik_bridge.panel import TikPanel

    if previous is not None:
        try:
            previous.close()
            previous.deleteLater()
        except RuntimeError:  # already deleted with its window
            pass
    panel = TikPanel(session, parent=parent)
    # A parented QWidget would be drawn inside the parent; make it a tool window.
    panel.setWindowFlags(qt.qt_enum("WindowType", "Tool"))
    panel.show()
    panel.raise_()
    return panel
