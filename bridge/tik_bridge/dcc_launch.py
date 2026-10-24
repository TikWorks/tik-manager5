"""A ``Session`` for the open scene (the Blender add-on), and a floating panel.

The project is ``TIK_PROJECT_ROOT`` or the nearest folder above the open scene
that holds a ``.tik`` folder. Menu and shelf actions go through
``hub_attach.HubAttach``.

Python 3.9 syntax.
"""

from __future__ import annotations

import os
from typing import Callable, Optional

from tik_bridge.session import EngineUnavailable, Session, find_project_root, open_engine

__all__ = ["make_session", "show_floating_panel"]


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
