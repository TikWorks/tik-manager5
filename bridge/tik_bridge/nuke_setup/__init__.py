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

``write_site_folder()`` writes the same two files, whole, into a folder of their own: a
studio puts that folder on ``NUKE_PATH`` (per Nuke version, so each one can be pinned to
a Tik Manager build) instead of touching anybody's ``~/.nuke``.

Python 3.9 syntax. Nothing here imports ``nuke``.
"""

from __future__ import annotations

import os
from typing import List, Optional, Tuple

from tik_bridge.maya_setup import _engine_arg, bridge_dir

__all__ = [
    "START_MARKER",
    "END_MARKER",
    "init_block",
    "menu_block",
    "inject_block",
    "remove_block",
    "install",
    "uninstall",
    "write_site_folder",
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


def _read_lines(path: str) -> List[str]:
    # UTF-8, as Python reads source files; surrogateescape keeps the bytes of a file in
    # another encoding as they were instead of failing on them (or mangling them).
    with open(path, encoding="utf-8", errors="surrogateescape", newline="") as handle:
        return handle.read().splitlines()


def _line_ending(path: str) -> str:
    """The line ending the artist's file already uses (``\r\n`` or ``\n``), so an
    install or uninstall rewrites no line of theirs; ``\n`` for a new file."""
    if not os.path.isfile(path):
        return "\n"
    with open(path, "rb") as handle:
        head = handle.read(65536)
    return "\r\n" if b"\r\n" in head else "\n"


def _write_lines(path: str, lines: List[str]) -> None:
    eol = _line_ending(path)
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as handle:
        handle.write(eol.join(lines) + eol)


def inject_block(path: str, block: List[str]) -> str:
    """Put ``block`` into the file at ``path``, replacing a previous one (TM4's Injector)."""
    lines: List[str] = []
    if os.path.isfile(path):
        lines = _read_lines(path)
    try:
        start = lines.index(START_MARKER)
        end = lines.index(END_MARKER, start)
        lines[start : end + 1] = block
    except ValueError:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend(block)
    _write_lines(path, lines)
    return path


def remove_block(path: str) -> bool:
    """Take the Tik Manager 5 block out of the file at ``path``; True when there was one.

    A file left empty (only the block was in it) is removed.
    """
    if not os.path.isfile(path):
        return False
    lines = _read_lines(path)
    try:
        start = lines.index(START_MARKER)
        end = lines.index(END_MARKER, start)
    except ValueError:
        return False
    del lines[start : end + 1]
    if start and start <= len(lines) and not lines[start - 1].strip():
        del lines[start - 1]  # the blank separator inject_block added
    if any(line.strip() for line in lines):
        _write_lines(path, lines)
    else:
        os.remove(path)
    return True


def install(
    nuke_dir: Optional[str] = None,
    bridge_path: Optional[str] = None,
    engine_path: Optional[str] = None,
) -> Tuple[str, str]:
    """Write the blocks into ``nuke_dir`` (default ``~/.nuke``); return (init.py, menu.py).

    ``bridge_path`` defaults to this bridge, ``engine_path`` to the engine beside it
    (``""`` for none).
    """
    nuke_dir = nuke_dir or os.path.join(os.path.expanduser("~"), ".nuke")
    if not os.path.isdir(nuke_dir):
        os.makedirs(nuke_dir)
    init_path = inject_block(
        os.path.join(nuke_dir, "init.py"),
        init_block(bridge_path or bridge_dir(), _engine_arg(engine_path)),
    )
    menu_path = inject_block(os.path.join(nuke_dir, "menu.py"), menu_block())
    return init_path, menu_path


def uninstall(nuke_dir: Optional[str] = None) -> List[str]:
    """Remove the blocks from ``nuke_dir``'s ``init.py`` and ``menu.py``; return files changed."""
    nuke_dir = nuke_dir or os.path.join(os.path.expanduser("~"), ".nuke")
    changed = []
    for name in ("init.py", "menu.py"):
        path = os.path.join(nuke_dir, name)
        if remove_block(path):
            changed.append(path)
    return changed


def write_site_folder(
    folder: str, bridge_path: Optional[str] = None, engine_path: Optional[str] = None
) -> Tuple[str, str]:
    """Write ``init.py`` and ``menu.py`` into ``folder``, for ``NUKE_PATH``; return them."""
    if not os.path.isdir(folder):
        os.makedirs(folder)
    blocks = (
        ("init.py", init_block(bridge_path or bridge_dir(), _engine_arg(engine_path))),
        ("menu.py", menu_block()),
    )
    written = []
    for name, block in blocks:
        path = os.path.join(folder, name)
        _write_lines(path, block)
        written.append(path)
    return written[0], written[1]
