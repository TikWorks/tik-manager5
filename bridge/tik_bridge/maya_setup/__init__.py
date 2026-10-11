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
    "uninstall_module",
    "is_tik_module_file",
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
    return candidate if os.path.isdir(os.path.join(candidate, "tik_manager5")) else None


def module_file_text(module_dir: str, bridge_path: str, engine_path: Optional[str] = None) -> str:
    """The content of a Maya ``.mod`` file with absolute paths.

    Absolute paths take ``+=``; ``+:=`` would resolve them against the module root.
    """
    lines = [
        "+ %s %s %s" % (MODULE_NAME, MODULE_VERSION, module_dir),
        "PYTHONPATH+=%s" % bridge_path,
    ]
    if engine_path:
        lines.append("PYTHONPATH+=%s" % engine_path)
    return "\n".join(line.replace("\\", "/") for line in lines) + "\n"


def _engine_arg(engine_path: Optional[str]) -> Optional[str]:
    """``None`` means "the engine beside this bridge, if any"; ``""`` means no engine path."""
    if engine_path is None:
        return engine_src_dir()
    return engine_path or None


def install_module(
    modules_dir: Optional[str] = None,
    bridge_path: Optional[str] = None,
    engine_path: Optional[str] = None,
) -> str:
    """Write ``tik_bridge.mod`` into ``modules_dir`` (default: Maya's user modules folder).

    ``bridge_path`` defaults to this bridge and ``engine_path`` to the engine beside it
    (pass ``""`` for none), so it also runs outside Maya (``tik dcc install``) when
    ``modules_dir`` is given. Returns the path written. Maya picks it up on its next start.
    """
    if modules_dir is None:
        from maya import cmds

        modules_dir = os.path.join(cmds.internalVar(userAppDir=True), "modules")
    if not os.path.isdir(modules_dir):
        os.makedirs(modules_dir)
    path = os.path.join(modules_dir, MODULE_NAME + ".mod")
    text = module_file_text(
        os.path.join(HERE, "module"), bridge_path or bridge_dir(), _engine_arg(engine_path)
    )
    with open(path, "w") as handle:
        handle.write(text)
    return path


def is_tik_module_file(path: str) -> bool:
    """True when ``path`` is a module file this installer wrote."""
    try:
        with open(path) as handle:
            first = handle.readline()
    except (IOError, OSError):
        return False
    return first.startswith("+ %s " % MODULE_NAME)


def uninstall_module(modules_dir: str) -> Optional[str]:
    """Remove ``tik_bridge.mod`` from ``modules_dir``; return its path, or None if absent."""
    path = os.path.join(modules_dir, MODULE_NAME + ".mod")
    if not is_tik_module_file(path):
        return None
    os.remove(path)
    return path
