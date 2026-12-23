"""Katana setup, ported from TM4's ``dcc/katana/setup``.

TM4 had the artist write a block into ``~/.katana/init.py`` by hand, copy a shelf folder
into ``Shelves`` and edit the icon paths in each shelf script. ``install()`` (run by
``tik dcc install katana``) does all of it in the user's Katana folder (``~/.katana``):

- a marked block in ``init.py``, which puts the bridge (and the engine) on ``sys.path``
  and hooks the project events (``tik_bridge.katana_setup.startup``); the rest of the
  file, TM4's block included, is left alone;
- ``Shelves/tik_manager5`` with TM4's three shelf actions (Tik Manager, New Version and
  Publish) and Send to Review.

Python 3.9 syntax. Nothing here imports ``Katana``.
"""

from __future__ import annotations

import os
import shutil
from typing import List, Optional

from tik_bridge.maya_setup import _engine_arg, bridge_dir
from tik_bridge.nuke_setup import END_MARKER, START_MARKER, inject_block, remove_block

__all__ = ["SHELF", "init_block", "install", "shelf_scripts", "uninstall"]

SHELF = "tik_manager5"


def init_block(bridge_path: str, engine_path: Optional[str] = None) -> List[str]:
    paths = [bridge_path] + ([engine_path] if engine_path else [])
    listed = ", ".join(repr(str(p).replace("\\", "/")) for p in paths)
    return [
        START_MARKER,
        "import sys",
        "for _tik_path in (%s,):" % listed,
        "    if _tik_path not in sys.path:",
        "        sys.path.append(_tik_path)",
        "try:",
        "    from tik_bridge.katana_setup import startup as _tik_startup",
        "    _tik_startup.install()",
        "except Exception as _tik_error:  # never break Katana's start",
        "    print('Tik Manager 5 could not start: %s' % _tik_error)",
        END_MARKER,
    ]


def shelf_scripts() -> dict:
    """``{file name: text}`` of the shelf's scripts (Katana reads the header)."""
    from tik_bridge.katana_setup.launch import MENU_ACTIONS

    scripts = {}
    for index, (name, label, _run) in enumerate(MENU_ACTIONS, 1):
        scripts["%d_%s.py" % (index, name)] = "\n".join(
            [
                '"""',
                "NAME: %s" % label,
                "ICON:",
                "KEYBOARD_SHORTCUT:",
                "SCOPE:",
                "Tik Manager 5: written by tik dcc install.",
                '"""',
                "try:",
                "    from tik_bridge.katana_setup import launch",
                "",
                "    launch.menu_action(%r)" % name,
                "except Exception as error:  # never let a click take Katana down",
                "    print('Tik Manager: %s failed: ' + str(error))" % label,
                "",
            ]
        )
    return scripts


def install(
    katana_dir: str, bridge_path: Optional[str] = None, engine_path: Optional[str] = None
) -> List[str]:
    """Write the ``init.py`` block and the shelf into ``katana_dir``; return the paths."""
    os.makedirs(katana_dir, exist_ok=True)
    init = inject_block(
        os.path.join(katana_dir, "init.py"),
        init_block(bridge_path or bridge_dir(), _engine_arg(engine_path)),
    )
    shelf = os.path.join(katana_dir, "Shelves", SHELF)
    if os.path.isdir(shelf):
        shutil.rmtree(shelf)
    os.makedirs(shelf)
    for name, text in shelf_scripts().items():
        with open(os.path.join(shelf, name), "w", encoding="utf-8") as handle:
            handle.write(text)
    return [init, shelf]


def uninstall(katana_dir: str) -> List[str]:
    """Remove what :func:`install` wrote; return what was removed."""
    removed = []
    init = os.path.join(katana_dir, "init.py")
    if remove_block(init):
        removed.append(init)
    shelf = os.path.join(katana_dir, "Shelves", SHELF)
    if os.path.isdir(shelf):
        shutil.rmtree(shelf)
        removed.append(shelf)
    return removed
