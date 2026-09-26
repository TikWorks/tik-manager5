"""Maya setup, ported in spirit from TM4's ``dcc/maya/setup``.

Two ways in:

- Drag ``dragAndDropMe.py`` into a Maya viewport. It writes ``tik_bridge.mod``
  to the user's modules folder with absolute paths (``install_module``).
- Or point ``MAYA_MODULE_PATH`` at this folder: ``tik_bridge.mod`` here uses
  paths relative to itself.

Either way Maya adds the bridge (and, when it sits beside the bridge, the
engine's ``src``) to ``PYTHONPATH`` and runs ``module/scripts/userSetup.py``,
which adds the Tik Manager menu and shelf (``menu.install``).

Python 3.9 syntax. Nothing here imports Maya at module level.
"""

from __future__ import annotations

import os
from typing import Optional

__all__ = [
    "MODULE_NAME",
    "MODULE_VERSION",
    "module_file_text",
    "install_module",
    "bridge_dir",
    "engine_src_dir",
]

MODULE_NAME = "tik_bridge"
MODULE_VERSION = "5.0.0"

HERE = os.path.dirname(os.path.abspath(__file__))


def bridge_dir() -> str:
    """The folder that holds the ``tik_bridge`` package."""
    return os.path.dirname(os.path.dirname(HERE))


def engine_src_dir() -> Optional[str]:
    """The engine's ``src`` folder when the bridge sits in a TM5 checkout, else None."""
    candidate = os.path.join(os.path.dirname(bridge_dir()), "src")
    return candidate if os.path.isdir(os.path.join(candidate, "tik")) else None


def module_file_text(module_dir: str, bridge_path: str, engine_path: Optional[str] = None) -> str:
    """The content of a Maya ``.mod`` file with absolute paths."""
    lines = [
        "+ %s %s %s" % (MODULE_NAME, MODULE_VERSION, module_dir),
        "PYTHONPATH+:=%s" % bridge_path,
    ]
    if engine_path:
        lines.append("PYTHONPATH+:=%s" % engine_path)
    return "\n".join(line.replace("\\", "/") for line in lines) + "\n"


def install_module(modules_dir: Optional[str] = None) -> str:
    """Write ``tik_bridge.mod`` into ``modules_dir`` (default: Maya's user modules folder).

    Returns the path written. Maya picks it up on its next start.
    """
    if modules_dir is None:
        from maya import cmds

        modules_dir = os.path.join(cmds.internalVar(userAppDir=True), "modules")
    if not os.path.isdir(modules_dir):
        os.makedirs(modules_dir)
    path = os.path.join(modules_dir, MODULE_NAME + ".mod")
    text = module_file_text(os.path.join(HERE, "module"), bridge_dir(), engine_src_dir())
    with open(path, "w") as handle:
        handle.write(text)
    return path
