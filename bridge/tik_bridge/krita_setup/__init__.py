"""Krita setup, ported from TM4's ``dcc/krita/setup``.

TM4 had the artist copy a ``.desktop`` file and a folder into ``pykrita``, edit a
placeholder path inside it by hand and tick the plugin in Settings > Configure Krita >
Python Plugin Manager. ``install()`` (run by ``tik dcc install krita``) does all of it:

- ``pykrita/tik_manager5_menu.desktop`` and ``pykrita/tik_manager5_menu/__init__.py``,
  which puts the bridge (and the engine) on ``sys.path`` and registers
  ``tik_bridge.krita_setup.extension``;
- ``enable_tik_manager5_menu=true`` in the ``[python]`` section of ``kritarc``, so the plugin
  is on at the next start without a visit to the Plugin Manager.

Python 3.9 syntax. Nothing here imports ``krita``.
"""

from __future__ import annotations

import os
import shutil
from typing import List, Optional

from tik_bridge.maya_setup import _engine_arg, bridge_dir, remove_written

__all__ = [
    "DESKTOP_FILE",
    "PLUGIN_NAME",
    "desktop_text",
    "enable",
    "install",
    "package_text",
]

#: Not ``tik_manager5``: Krita imports the plugin by this name, and that name is the
#: engine's package.
PLUGIN_NAME = "tik_manager5_menu"
#: What installs before 5.0.0a3 wrote; :func:`install` removes it.
OLD_PLUGIN_NAME = "tik_manager5"
DESKTOP_FILE = PLUGIN_NAME + ".desktop"
ENABLE_KEY = "enable_" + PLUGIN_NAME
OLD_ENABLE_KEY = "enable_" + OLD_PLUGIN_NAME
MARKER = '"""Tik Manager 5 for Krita: written by tik dcc install."""'


def desktop_text() -> str:
    return "\n".join(
        [
            "[Desktop Entry]",
            "Type=Service",
            "ServiceTypes=Krita/PythonPlugin",
            "X-KDE-Library=%s" % PLUGIN_NAME,
            "X-Python-2-Compatible=false",
            "Name=Tik Manager 5",
            "Comment=Tik Manager 5: save, version and publish Krita documents",
            "",
        ]
    )


def package_text(bridge_path: str, engine_path: Optional[str] = None) -> str:
    """The plugin package's ``__init__.py``: paths, then the extension."""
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
            "    from tik_bridge.krita_setup import extension",
            "",
            "    extension.register()",
            "except Exception as _tik_error:  # never break Krita's start",
            "    print('Tik Manager 5 could not start: %s' % _tik_error)",
            "",
        ]
    )


def enable(kritarc: str) -> None:
    """Set ``enable_tik_manager5_menu=true`` under ``[python]`` in ``kritarc``, leaving every
    other line but the old plugin's as it was."""
    try:
        with open(kritarc, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except FileNotFoundError:
        lines = []
    ours = (ENABLE_KEY + "=", OLD_ENABLE_KEY + "=")
    lines = [line for line in lines if not line.strip().startswith(ours)]
    if "[python]" in (line.strip() for line in lines):
        index = [line.strip() for line in lines].index("[python]")
        lines.insert(index + 1, ENABLE_KEY + "=true")
    else:
        if lines and lines[-1].strip():
            lines.append("")
        lines += ["[python]", ENABLE_KEY + "=true"]
    parent = os.path.dirname(kritarc)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    with open(kritarc, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def _remove_old(pykrita_dir: str) -> None:
    """Remove the plugin an install before 5.0.0a3 wrote."""
    package = os.path.join(pykrita_dir, OLD_PLUGIN_NAME)
    if remove_written(os.path.join(package, "__init__.py"), MARKER):
        shutil.rmtree(package)
        desktop = os.path.join(pykrita_dir, OLD_PLUGIN_NAME + ".desktop")
        if os.path.isfile(desktop):
            os.remove(desktop)


def install(
    pykrita_dir: str,
    bridge_path: Optional[str] = None,
    engine_path: Optional[str] = None,
    kritarc: Optional[str] = None,
) -> List[str]:
    """Write the plugin into ``pykrita_dir`` and enable it in ``kritarc``; return the
    paths written."""
    package = os.path.join(pykrita_dir, PLUGIN_NAME)
    os.makedirs(package, exist_ok=True)
    desktop = os.path.join(pykrita_dir, DESKTOP_FILE)
    with open(desktop, "w", encoding="utf-8") as handle:
        handle.write(desktop_text())
    init = os.path.join(package, "__init__.py")
    with open(init, "w", encoding="utf-8") as handle:
        handle.write(package_text(bridge_path or bridge_dir(), _engine_arg(engine_path)))
    _remove_old(pykrita_dir)
    written = [desktop, init]
    if kritarc:
        enable(kritarc)
        written.append(kritarc)
    return written
