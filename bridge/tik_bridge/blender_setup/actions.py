"""The add-on's context line: where the open file sits in the project. Kept apart from
the add-on so it imports (and is tested) without Blender.

Python 3.9 syntax.
"""

from __future__ import annotations

import os

from tik_bridge.handlers.blender import BlenderHandler
from tik_bridge.session import EngineUnavailable, Session, find_project_root

__all__ = ["context_label", "make_session", "refresh"]

_STATE = {"handler": None, "session": None, "root": None, "label": None}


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
    session, why = None, "Open a scene inside a Tik Manager project, or set TIK_PROJECT_ROOT."
    if root:
        # the menu actions' Engine: one full read of the project per Blender session
        from tik_bridge.blender_setup import launch

        try:
            session, why = Session(launch.ATTACH.engine_for(root), handler), None
        except EngineUnavailable as exc:
            why = str(exc)
    _STATE["session"], _STATE["root"] = session, (root if session is not None else None)
    return session, why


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


def refresh(handler=None) -> str:
    """Re-read the context (after every load and save, and after each action)."""
    return context_label(handler, refresh=True)
