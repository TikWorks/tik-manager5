"""Mari setup, ported from TM4's ``dcc/mari/setup``.

TM4 had the artist copy ``tikmanager4_init.py`` into Mari's Scripts folder and replace a
placeholder path inside it by hand. ``install()`` (run by ``tik dcc install mari``)
writes ``tik_manager5_menu.py`` there itself, with the bridge (and engine) paths filled in.
Mari runs the scripts in that folder on start; this one adds the Tik Manager menu
(``tik_bridge.mari_setup.menu``).

Python 3.9 syntax. Nothing here imports ``mari``.
"""

from __future__ import annotations

import os
from typing import List, Optional

from tik_bridge.maya_setup import _engine_arg, bridge_dir, remove_written

__all__ = ["SCRIPT_NAME", "install", "startup_text"]

#: Not ``tik_manager5``: Mari can import the scripts of this folder by name, and that
#: name is the engine's package.
SCRIPT_NAME = "tik_manager5_menu.py"
#: What installs before 5.0.0a3 wrote; :func:`install` removes it.
OLD_SCRIPT_NAME = "tik_manager5.py"
MARKER = "# Tik Manager 5 for Mari: written by tik dcc install."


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
            "    from tik_bridge.mari_setup import menu as _tik_menu",
            "",
            "    _tik_menu.install()",
            "except Exception as _tik_error:  # never break Mari's start",
            "    print('Tik Manager 5 could not start: %s' % _tik_error)",
            "",
        ]
    )


def install(
    scripts_dir: str, bridge_path: Optional[str] = None, engine_path: Optional[str] = None
) -> List[str]:
    """Write ``tik_manager5_menu.py`` into Mari's Scripts folder; return the paths written."""
    os.makedirs(scripts_dir, exist_ok=True)
    path = os.path.join(scripts_dir, SCRIPT_NAME)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(startup_text(bridge_path or bridge_dir(), _engine_arg(engine_path)))
    remove_written(os.path.join(scripts_dir, OLD_SCRIPT_NAME), MARKER)
    return [path]
