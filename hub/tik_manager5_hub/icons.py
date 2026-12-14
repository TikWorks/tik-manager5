"""Tik Manager's icons for the hub, from the one icon folder (``tik_bridge.icons``).

The hub keeps no images of its own: it reads the bridge's folder, beside it in a checkout
and in an installed build (``bridge/tik_bridge/icons``), so an icon changed there changes
the hub, the DCC shelves and Trigger's buttons at once.
"""

from __future__ import annotations

import os

__all__ = ["folder", "path"]

_BESIDE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "bridge",
    "tik_bridge",
    "icons",
)


def folder() -> str:
    """The icon folder: ``tik_bridge.icons`` when it imports, else the bridge beside the
    hub. ``""`` when neither is there."""
    try:
        from tik_bridge import icons
    except ImportError:
        return _BESIDE if os.path.isdir(_BESIDE) else ""
    return icons.FOLDER


def path(name: str) -> str:
    """The icon ``name``, or ``""`` when there is no such file."""
    root = folder()
    found = os.path.join(root, name) if root else ""
    return found if found and os.path.isfile(found) else ""
