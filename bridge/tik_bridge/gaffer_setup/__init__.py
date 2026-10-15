"""Gaffer setup, ported from TM4's ``dcc/gaffer/setup``.

TM4 had the artist copy ``tik_4_init.py`` into ``startup/gui`` inside Gaffer's install
folder (so every Gaffer upgrade lost it, and it needed admin rights) and edit a path in
it by hand. ``install()`` (run by ``tik dcc install gaffer``) writes
``gui/tik_manager5.py`` into the user's own startup folder (``~/gaffer/startup``, which
Gaffer reads for every version), with the bridge (and engine) paths filled in. It adds
the Tik Manager menu to every script window (``tik_bridge.gaffer_setup.menu``).

Python 3.9 syntax. Nothing here imports ``Gaffer``.
"""

from __future__ import annotations

import os
from typing import List, Optional

from tik_bridge.maya_setup import _engine_arg, bridge_dir

__all__ = ["SCRIPT_NAME", "install", "is_tik_script", "startup_text", "uninstall"]

SCRIPT_NAME = "tik_manager5.py"
MARKER = "# Tik Manager 5 for Gaffer: written by tik dcc install."


def startup_text(bridge_path: str, engine_path: Optional[str] = None) -> str:
    paths = [bridge_path] + ([engine_path] if engine_path else [])
    listed = ", ".join(repr(str(p).replace("\\", "/")) for p in paths)
    return "\n".join(
        [
            MARKER,
            "import sys",
            "",
            "for _tik_path in (%s,):" % listed,
            "    if _tik_path not in sys.path:",
            "        sys.path.append(_tik_path)",
            "try:",
            "    from tik_bridge.gaffer_setup import menu as _tik_menu",
            "",
            "    _tik_menu.install(application)  # noqa: F821 - Gaffer's startup global",
            "except Exception as _tik_error:  # never break Gaffer's start",
            "    print('Tik Manager 5 could not start: %s' % _tik_error)",
            "",
        ]
    )


def is_tik_script(path: str) -> bool:
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.readline().strip() == MARKER
    except OSError:
        return False


def install(
    startup_dir: str, bridge_path: Optional[str] = None, engine_path: Optional[str] = None
) -> List[str]:
    """Write ``gui/tik_manager5.py`` into Gaffer's startup folder; return the paths."""
    folder = os.path.join(startup_dir, "gui")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, SCRIPT_NAME)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(startup_text(bridge_path or bridge_dir(), _engine_arg(engine_path)))
    return [path]


def uninstall(startup_dir: str) -> List[str]:
    """Remove what :func:`install` wrote (never a file of the same name it did not write)."""
    path = os.path.join(startup_dir, "gui", SCRIPT_NAME)
    if os.path.isfile(path) and is_tik_script(path):
        os.remove(path)
        return [path]
    return []
