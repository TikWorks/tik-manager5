"""3ds Max setup, ported from TM4's ``dcc/max/setup``.

TM4 had the artist edit ``tik4_path.ms`` by hand, copy it and four icon files into 3ds
Max's folders, run ``setup_3dsmax.ms`` and then drag the macros onto a toolbar.
``install()`` (run by ``tik dcc install``) does all of it:

- ``scripts/startup/tik_manager5.ms`` runs ``scripts/tik_manager5_startup.py`` on every
  start (a ``.py`` beside the startup folder, so 3ds Max never runs it twice);
- that puts the bridge (and the engine) on ``sys.path`` and calls
  ``tik_bridge.max_setup.startup.run()``, which defines the macros from ``menu.ACTIONS``,
  adds the "Tik Manager" menu through 3ds Max's menu API (no ``.cuix`` editing) and
  registers the scene callbacks.

From 3ds Max's Python console::

    import sys; sys.path.append("C:/path/to/tik-manager5/bridge")
    from tik_bridge import max_setup; max_setup.install(max_setup.user_scripts_dir())

then restart 3ds Max.

Python 3.9 syntax. Nothing here imports ``pymxs`` at module level.
"""

from __future__ import annotations

import os
from typing import List, Optional, Tuple

from tik_bridge.maya_setup import _engine_arg, bridge_dir

__all__ = [
    "LAUNCHER_FILE",
    "STARTUP_FILE",
    "install",
    "launcher_text",
    "startup_text",
    "uninstall",
    "user_scripts_dir",
]

#: The MAXScript in ``scripts/startup`` that 3ds Max runs on every start.
STARTUP_FILE = "tik_manager5.ms"
#: The Python it runs, one folder up (in ``scripts``).
LAUNCHER_FILE = "tik_manager5_startup.py"
MARKER = "-- Tik Manager 5: written by tik dcc install"


def launcher_text(bridge_path: str, engine_path: Optional[str] = None) -> str:
    """The Python the startup script runs: paths, then ``startup.run()``."""
    paths = [bridge_path] + ([engine_path] if engine_path else [])
    listed = ", ".join(repr(str(p).replace("\\", "/")) for p in paths)
    return "\n".join(
        [
            '"""Tik Manager 5 for 3ds Max: written by tik dcc install."""',
            "import sys",
            "",
            "for _tik_path in (%s,):" % listed,
            "    if _tik_path not in sys.path:",
            "        sys.path.append(_tik_path)",
            "try:",
            "    from tik_bridge.max_setup import startup",
            "",
            "    startup.run()",
            "except Exception as _tik_error:  # never break 3ds Max's start",
            "    print('Tik Manager 5 could not start: %s' % _tik_error)",
            "",
        ]
    )


def startup_text(launcher_path: str) -> str:
    """The MAXScript that runs ``launcher_path`` (a verbatim string: no escaping)."""
    return "\n".join([MARKER, 'python.ExecuteFile @"%s"' % launcher_path, ""])


def user_scripts_dir() -> str:
    """This 3ds Max's user ``scripts`` folder, asked from 3ds Max (it must be running)."""
    from pymxs import runtime as rt

    return str(rt.pathConfig.getDir(rt.Name("userScripts")))


def install(
    scripts_dir: str, bridge_path: Optional[str] = None, engine_path: Optional[str] = None
) -> Tuple[str, str]:
    """Write the launcher into ``scripts_dir`` and the startup script into its ``startup``
    folder; return both paths. ``bridge_path`` defaults to this bridge, ``engine_path`` to
    the engine beside it (``""`` for none)."""
    startup_dir = os.path.join(scripts_dir, "startup")
    if not os.path.isdir(startup_dir):
        os.makedirs(startup_dir)
    launcher = os.path.join(scripts_dir, LAUNCHER_FILE)
    with open(launcher, "w") as handle:
        handle.write(launcher_text(bridge_path or bridge_dir(), _engine_arg(engine_path)))
    startup = os.path.join(startup_dir, STARTUP_FILE)
    with open(startup, "w") as handle:
        handle.write(startup_text(launcher))
    return launcher, startup


def uninstall(scripts_dir: str) -> List[str]:
    """Remove what :func:`install` wrote; return the files removed."""
    removed = []
    for path in (
        os.path.join(scripts_dir, "startup", STARTUP_FILE),
        os.path.join(scripts_dir, LAUNCHER_FILE),
    ):
        if os.path.isfile(path):
            os.remove(path)
            removed.append(path)
    return removed
