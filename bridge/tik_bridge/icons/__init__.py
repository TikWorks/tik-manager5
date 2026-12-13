"""Tik Manager's icons: the one folder every user of them reads.

The Maya shelf and menu, the Houdini shelf, the hub's window, and Trigger's Tik Manager
buttons (through the ``tik_manager`` provider) all take their images from here, so an
icon changed in this folder changes everywhere at once. Nothing keeps a copy: a DCC
that needs a variable rather than a path (Houdini's shelf file) gets this folder from
:data:`ENV`, which its package sets.

Today these are TM4's official images (TIK, New Version, Publish).

Python 3.9 syntax, standard library only.
"""

from __future__ import annotations

import os

__all__ = ["ENV", "FOLDER", "HUB", "NEW_VERSION", "PUBLISH", "path"]

#: This folder.
FOLDER = os.path.dirname(os.path.abspath(__file__))
#: The environment variable a DCC package points at :data:`FOLDER`.
ENV = "TIK_ICONS"

#: The Tik Manager logo: the hub, the provider, the menus.
HUB = "tik_hub.png"
#: New Version.
NEW_VERSION = "tik_new_version.png"
#: Publish.
PUBLISH = "tik_publish.png"


def path(name: str) -> str:
    """The icon ``name`` in :data:`FOLDER`, with forward slashes (as Maya and Houdini
    want them)."""
    return os.path.join(FOLDER, name).replace("\\", "/")
