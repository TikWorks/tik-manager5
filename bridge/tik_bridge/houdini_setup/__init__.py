"""Houdini setup, ported in spirit from TM4's ``dcc/houdini/setup`` and ``dcc_install.py``.

TM4 appended its path to ``456.py`` and wrote a ``tik_manager4.shelf`` into each
Houdini user folder. Here one Houdini package does both:

- ``install_package()`` writes ``tik_bridge.json`` into
  ``$HOUDINI_USER_PREF_DIR/packages``. It appends the bridge (and, in a TM5
  checkout, the engine's ``src``) to ``PYTHONPATH`` and adds this folder's
  ``houdini/`` to ``HOUDINI_PATH``.
- ``houdini/MainMenuCommon.xml`` adds a "Tik Manager" main menu and
  ``houdini/toolbar/tik_manager5.shelf`` a "Tik Manager 5" shelf, both
  generated from ``menu.ITEMS`` (``menu.write_files()`` regenerates them).

From a Houdini Python shell::

    import sys; sys.path.append("/path/to/tik-manager5/bridge")
    from tik_bridge import houdini_setup; houdini_setup.install_package()

then restart Houdini.

Python 3.9 syntax. Nothing here imports ``hou`` at module level.
"""

from __future__ import annotations

import json
import os
from typing import Optional

from tik_bridge.maya_setup import _engine_arg, bridge_dir

__all__ = [
    "PACKAGE_NAME",
    "HOUDINI_DIR",
    "package_data",
    "package_json_text",
    "install_package",
    "uninstall_package",
    "user_packages_dir",
]

PACKAGE_NAME = "tik_bridge"
HERE = os.path.dirname(os.path.abspath(__file__))
#: The folder the package adds to ``HOUDINI_PATH`` (menu XML and shelf).
HOUDINI_DIR = os.path.join(HERE, "houdini")


def _posix(path: str) -> str:
    return str(path).replace("\\", "/")


def package_data(
    bridge_path: str, engine_path: Optional[str] = None, houdini_dir: str = HOUDINI_DIR
) -> dict:
    """The Houdini package as a dict."""
    python_paths = [_posix(bridge_path)]
    if engine_path:
        python_paths.append(_posix(engine_path))
    return {
        "enable": True,
        "load_package_once": True,
        "env": [{"PYTHONPATH": {"value": python_paths, "method": "append"}}],
        "path": _posix(houdini_dir),
    }


def package_json_text(bridge_path: str, engine_path: Optional[str] = None) -> str:
    return json.dumps(package_data(bridge_path, engine_path), indent=4) + "\n"


def user_packages_dir() -> str:
    """``$HOUDINI_USER_PREF_DIR/packages``, asking Houdini when it is running."""
    pref = os.environ.get("HOUDINI_USER_PREF_DIR")
    if not pref:
        try:
            import hou
        except ImportError:
            hou = None
        pref = hou.getenv("HOUDINI_USER_PREF_DIR") if hou is not None else None
    if not pref:
        raise RuntimeError(
            "HOUDINI_USER_PREF_DIR is not set; pass the packages folder to install_package()"
        )
    return os.path.join(pref, "packages")


def install_package(
    packages_dir: Optional[str] = None,
    bridge_path: Optional[str] = None,
    engine_path: Optional[str] = None,
) -> str:
    """Write ``tik_bridge.json`` into ``packages_dir``; return its path. Read on next start.

    ``bridge_path`` defaults to this bridge, ``engine_path`` to the engine beside it
    (``""`` for none).
    """
    packages_dir = packages_dir or user_packages_dir()
    if not os.path.isdir(packages_dir):
        os.makedirs(packages_dir)
    path = os.path.join(packages_dir, PACKAGE_NAME + ".json")
    with open(path, "w") as handle:
        handle.write(package_json_text(bridge_path or bridge_dir(), _engine_arg(engine_path)))
    return path


def uninstall_package(packages_dir: str) -> Optional[str]:
    """Remove ``tik_bridge.json`` from ``packages_dir``; return its path, or None if absent."""
    path = os.path.join(packages_dir, PACKAGE_NAME + ".json")
    if not os.path.isfile(path):
        return None
    os.remove(path)
    return path
