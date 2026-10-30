"""File listing helpers that keep stat calls down on network shares (Python 3.9)."""

from __future__ import annotations

import os
from pathlib import Path

__all__ = ["bundle_files"]


def bundle_files(root: Path) -> list[Path]:
    """The files under ``root``, sorted as paths: what
    ``sorted(p for p in root.rglob("*") if p.is_file())`` gives, without a stat per
    file. Symlinked folders are not entered and unreadable folders are skipped, as
    ``rglob`` does; a symlink to a file counts as a file."""
    found: list[Path] = []
    pending = [str(root)]
    while pending:
        try:
            scan = os.scandir(pending.pop())
        except PermissionError:
            continue
        with scan:
            for entry in scan:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(entry.path)
                    elif entry.is_file():
                        found.append(Path(entry.path))
                except OSError:
                    continue
    return sorted(found)
