"""Read-only publish packages (TM5-125; TM4's ``write_protect``, done for every file).

After a publish version's files are hashed, every file of its package (each element, every
file of a folder element, the manifest and the thumbnail) loses its write bits. On Windows
``os.chmod`` without ``S_IWRITE`` sets the read-only attribute, so the same call protects
there. Folders keep theirs: a purge and the next publish still work.

Unprotecting gives back only the owner's write bit, never TM4's world-writable ``0o777``.
This stops mistakes (a DCC saving over a published file, a script's stray write); a person
who owns the files can still change them on purpose. Only a gateway or server that is the
sole writer of publish folders protects against that (docs/source/studio_guide/security_model.md).

Standard library only.
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
from pathlib import Path
from typing import Union

__all__ = ["WRITE_BITS", "protect", "protect_tree", "remove_tree", "unprotect", "writable_files"]

#: Every write bit: user, group and other.
WRITE_BITS = stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH

_PathLike = Union[str, "os.PathLike[str]"]


def _entries(root: Path) -> list[tuple[Path, os.DirEntry | None]]:
    """Every regular file under ``root`` (or ``root`` itself), sorted, with its scandir
    entry: the entry already knows the file type and caches its stat, so a package on a
    share costs one stat per file rather than three. Symlinks are skipped and never
    followed."""
    if root.is_symlink():
        return []
    if root.is_file():
        return [(root, None)]
    if not root.is_dir():
        return []
    found: list[tuple[Path, os.DirEntry | None]] = []
    folders = [str(root)]
    while folders:
        try:
            with os.scandir(folders.pop()) as it:
                for entry in it:
                    if entry.is_dir(follow_symlinks=False):
                        folders.append(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        found.append((Path(entry.path), entry))
        except OSError:
            continue  # an unreadable folder, as rglob skips it
    return sorted(found, key=lambda pair: pair[0])


def _mode(path: Path, entry: os.DirEntry | None) -> int:
    # Not a symlink (``_entries`` skips them), so lstat is stat. On Windows the entry's
    # attributes come from the folder listing, and NTFS updates a hard link's listing only
    # when the change went through that link: a read-only attribute cleared through the
    # LIVE link still reads read-only here, so the package stayed writable. Ask the file.
    if entry is None or os.name == "nt":
        return path.stat().st_mode
    return entry.stat(follow_symlinks=False).st_mode


def _protect_mode(target: Path, mode: int) -> bool:
    if not mode & WRITE_BITS:
        return False
    os.chmod(target, stat.S_IMODE(mode) & ~WRITE_BITS)
    return True


def protect(path: _PathLike) -> bool:
    """Make one file read-only; True when it changed it."""
    target = Path(path)
    return _protect_mode(target, target.stat().st_mode)


def unprotect(path: _PathLike) -> None:
    """Give one file back its owner's write bit (only that one)."""
    target = Path(path)
    os.chmod(target, stat.S_IMODE(target.stat().st_mode) | stat.S_IWUSR)


def protect_tree(root: _PathLike) -> list[str]:
    """Make every file under ``root`` (or ``root`` itself) read-only. Returns the problems;
    never raises, since a share that refuses chmod must not fail a publish."""
    problems: list[str] = []
    for path, entry in _entries(Path(root)):
        try:
            _protect_mode(path, _mode(path, entry))
        except OSError as exc:
            problems.append(f"{path}: {exc}")
    return problems


def writable_files(root: _PathLike) -> list[Path]:
    """The files under ``root`` someone can still write (any write bit set)."""
    out = []
    for path, entry in _entries(Path(root)):
        try:
            if _mode(path, entry) & WRITE_BITS:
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
