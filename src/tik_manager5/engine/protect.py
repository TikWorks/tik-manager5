"""Read-only publish packages (TM5-125; TM4's ``write_protect``, done for every file).

After a publish version's files are hashed, every file of its package (each element, every
file of a folder element, the manifest and the thumbnail) loses its write bits. On Windows
``os.chmod`` without ``S_IWRITE`` sets the read-only attribute, so the same call protects
there. Folders keep theirs: a purge and the next publish still work.

Unprotecting gives back only the owner's write bit, never TM4's world-writable ``0o777``.
This stops mistakes (a DCC saving over a published file, a script's stray write); a person
who owns the files can still change them on purpose. Only a gateway or server that is the
sole writer of publish folders protects against that (docs/installing.md).

Standard library only.
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Union

__all__ = ["WRITE_BITS", "protect", "protect_tree", "remove_tree", "unprotect", "writable_files"]

#: Every write bit: user, group and other.
WRITE_BITS = stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH

_PathLike = Union[str, "os.PathLike[str]"]


def _files(root: Path) -> Iterable[Path]:
    if root.is_symlink():
        return
    if root.is_file():
        yield root
        return
    if not root.is_dir():
        return
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            yield path


def protect(path: _PathLike) -> bool:
    """Make one file read-only; True when it changed it."""
    target = Path(path)
    mode = target.stat().st_mode
    if not mode & WRITE_BITS:
        return False
    os.chmod(target, stat.S_IMODE(mode) & ~WRITE_BITS)
    return True


def unprotect(path: _PathLike) -> None:
    """Give one file back its owner's write bit (only that one)."""
    target = Path(path)
    os.chmod(target, stat.S_IMODE(target.stat().st_mode) | stat.S_IWUSR)


def protect_tree(root: _PathLike) -> list[str]:
    """Make every file under ``root`` (or ``root`` itself) read-only. Returns the problems;
    never raises, since a share that refuses chmod must not fail a publish."""
    problems: list[str] = []
    for path in _files(Path(root)):
        try:
            protect(path)
        except OSError as exc:
            problems.append(f"{path}: {exc}")
    return problems


def writable_files(root: _PathLike) -> list[Path]:
    """The files under ``root`` someone can still write (any write bit set)."""
    out = []
    for path in _files(Path(root)):
        try:
            if path.stat().st_mode & WRITE_BITS:
                out.append(path)
        except OSError:
            continue
    return out


def _retry_writable(function, path, _exc_info) -> None:
    # Windows refuses to delete a read-only file; give it the write bit and try once more.
    try:
        os.chmod(path, stat.S_IMODE(os.lstat(path).st_mode) | stat.S_IWUSR)
    except OSError:
        pass
    function(path)


def remove_tree(path: _PathLike) -> None:
    """``shutil.rmtree`` that also removes read-only files (protected packages)."""
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_retry_writable)
    else:
        shutil.rmtree(path, onerror=_retry_writable)
