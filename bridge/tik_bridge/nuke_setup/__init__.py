"""Nuke setup, ported from TM4's ``dcc_install.nuke_setup``.

As TM4, two marked blocks go into the user's ``~/.nuke`` startup scripts:

- ``init.py`` puts the bridge (and, in a TM5 checkout, the engine's ``src``)
  on ``sys.path``;
- ``menu.py`` calls ``tik_bridge.nuke_setup.menu.install()``, which adds a
  "Tik Manager" menu to the main menu bar and to the Nodes toolbar.

``install()`` writes both blocks, replacing an older Tik Manager 5 block and
leaving the rest of the files (TM4's own block included) alone. From Nuke's
script editor::

    import sys; sys.path.append("/path/to/tik-manager5/bridge")
    from tik_bridge import nuke_setup; nuke_setup.install()

then restart Nuke.

Python 3.9 syntax. Nothing here imports ``nuke``.
"""

from __future__ import annotations

import os
from typing import List, Optional, Tuple

from tik_bridge.maya_setup import bridge_dir, engine_src_dir

__all__ = [
    "START_MARKER",
    "END_MARKER",
    "init_block",
    "menu_block",
    "inject_block",
    "install",
]

START_MARKER = "# Tik Manager 5 [Start]"
END_MARKER = "# Tik Manager 5 [End]"


def init_block(bridge_path: str, engine_path: Optional[str] = None) -> List[str]:
    """The ``init.py`` lines: the bridge and the engine on ``sys.path``."""
    paths = [bridge_path] + ([engine_path] if engine_path else [])
    listed = ", ".join(repr(str(p).replace("\\", "/")) for p in paths)
    return [
        START_MARKER,
        "import sys",
        "for _tik_path in (%s,):" % listed,
        "    if _tik_path not in sys.path:",
        "        sys.path.append(_tik_path)",
        END_MARKER,
    ]


def menu_block() -> List[str]:
    """The ``menu.py`` lines: build the Tik Manager menu."""
    return [
        START_MARKER,
        "try:",
        "    from tik_bridge.nuke_setup import menu as _tik_menu",
        "    _tik_menu.install()",
        "except ImportError as _tik_error:",
        "    print('Tik Manager bridge is not on the Python path: %s' % _tik_error)",
        END_MARKER,
    ]


def inject_block(path: str, block: List[str]) -> str:
    """Put ``block`` into the file at ``path``, replacing a previous one (TM4's Injector)."""
    lines: List[str] = []
    if os.path.isfile(path):
        with open(path) as handle:
            lines = handle.read().splitlines()
    try:
        start = lines.index(START_MARKER)
        end = lines.index(END_MARKER, start)
        lines[start : end + 1] = block
    except ValueError:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend(block)
    with open(path, "w") as handle:
        handle.write("\n".join(lines) + "\n")
    return path


def install(nuke_dir: Optional[str] = None) -> Tuple[str, str]:
    """Write the blocks into ``nuke_dir`` (default ``~/.nuke``); return (init.py, menu.py)."""
    nuke_dir = nuke_dir or os.path.join(os.path.expanduser("~"), ".nuke")
    if not os.path.isdir(nuke_dir):
        os.makedirs(nuke_dir)
    init_path = inject_block(
        os.path.join(nuke_dir, "init.py"), init_block(bridge_dir(), engine_src_dir())
    )
    menu_path = inject_block(os.path.join(nuke_dir, "menu.py"), menu_block())
    return init_path, menu_path
