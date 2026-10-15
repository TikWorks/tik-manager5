"""Substance 3D Painter setup, ported from TM4's ``dcc/substance/setup``.

TM4 had the artist copy ``tik_4_init.py`` into Substance Painter's Python startup folder
and replace a placeholder path inside it by hand. ``install()`` (run by ``tik dcc install
substance``) writes ``tik_manager5.py`` there itself, with the bridge (and engine) paths
filled in. Substance Painter loads every module in that folder on start and calls its
``start_plugin``, which adds the Tik Manager menu (``tik_bridge.substance_setup.plugin``).

Python 3.9 syntax. Nothing here imports ``substance_painter``.
"""

from __future__ import annotations

import os
from typing import List, Optional

from tik_bridge.maya_setup import _engine_arg, bridge_dir

__all__ = ["SCRIPT_NAME", "install", "is_tik_script", "startup_text", "uninstall"]

SCRIPT_NAME = "tik_manager5.py"
MARKER = "# Tik Manager 5 for Substance 3D Painter: written by tik dcc install."


def startup_text(bridge_path: str, engine_path: Optional[str] = None) -> str:
    """The startup module: paths, then the plugin's ``start_plugin``/``close_plugin``."""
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
            "",
            "",
            "def start_plugin():",
            "    try:",
            "        from tik_bridge.substance_setup import plugin",
            "",
            "        plugin.start_plugin()",
            "    except Exception as error:  # never break Substance Painter's start",
            "        print('Tik Manager 5 could not start: %s' % error)",
            "",
            "",
            "def close_plugin():",
            "    try:",
            "        from tik_bridge.substance_setup import plugin",
            "",
            "        plugin.close_plugin()",
            "    except Exception as error:",
            "        print('Tik Manager 5 could not stop: %s' % error)",
            "",
        ]
    )


def is_tik_script(path: str) -> bool:
    """True when ``path`` is a startup module this installer wrote."""
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.readline().strip() == MARKER
    except OSError:
        return False


def install(
    startup_dir: str, bridge_path: Optional[str] = None, engine_path: Optional[str] = None
) -> List[str]:
    """Write ``tik_manager5.py`` into Substance Painter's ``python/startup``; return the
    paths written."""
    os.makedirs(startup_dir, exist_ok=True)
    path = os.path.join(startup_dir, SCRIPT_NAME)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(startup_text(bridge_path or bridge_dir(), _engine_arg(engine_path)))
    return [path]


def uninstall(startup_dir: str) -> List[str]:
    """Remove what :func:`install` wrote (never a file of the same name it did not
    write); return what was removed."""
    path = os.path.join(startup_dir, SCRIPT_NAME)
    if os.path.isfile(path) and is_tik_script(path):
        os.remove(path)
        return [path]
    return []
