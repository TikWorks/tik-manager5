"""Where a machine keeps its local caches: one SQLite file per project and actor.

``%LOCALAPPDATA%\\Tik\\cache`` on Windows, ``~/Library/Caches/Tik/cache`` on macOS,
``$XDG_CACHE_HOME/tik/cache`` (default ``~/.cache/tik/cache``) elsewhere; ``TIK_CACHE_DIR``
overrides it. Always local disk: the point is to stop re-reading every record from a share.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
from pathlib import Path

from tik_manager5.core import sqlite as sqlite3

__all__ = ["CACHE_ENV", "cache_file", "default_cache_dir", "remove_stale_caches"]

CACHE_ENV = "TIK_CACHE_DIR"
_SAFE = re.compile(r"[^A-Za-z0-9_.-]")


def default_cache_dir() -> Path:
    override = os.environ.get(CACHE_ENV)
    if override:
        return Path(override)
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "Tik" / "cache"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "Tik" / "cache"
    xdg = os.environ.get("XDG_CACHE_HOME")
    return (Path(xdg) if xdg else Path.home() / ".cache") / "tik" / "cache"


def cache_file(
    cache_dir: str | os.PathLike[str], project_root: str | os.PathLike[str], actor: str
) -> Path:
    """The cache file for ``actor`` on the project at ``project_root``.

    Named by the project folder's name and a hash of its absolute path, so two projects
    with the same folder name on different shares never share a cache, and by the cache
    schema version, so a hub and a DCC running different engine versions never share a
    file: each would otherwise delete and rebuild the file the other still has open.
    """
    from tik_manager5.cache.local import CACHE_SCHEMA_VERSION

    root = os.path.normcase(os.path.abspath(os.fspath(project_root)))
    digest = hashlib.sha256(f"{root}\n{actor}".encode()).hexdigest()[:16]
    name = _SAFE.sub("_", Path(root).name)[:40] or "project"
    return Path(cache_dir) / f"{name}-{digest}-v{CACHE_SCHEMA_VERSION}.sqlite"


def remove_stale_caches(path: str | os.PathLike[str]) -> None:
    """Best effort: delete the files :func:`cache_file` named for older cache schemas.

    ``path`` is a current :func:`cache_file` path. Its unversioned predecessor and every
    file with a lower version go, with their -wal, -shm and -journal files, so a version
    bump does not leave a full index of the project behind on every workstation. Files of
    newer versions stay: a newer engine on this machine (the hub after an update) still
    uses them. A file another process still has open is kept and removed on a later run.
    """
    path = Path(path)
    match = re.fullmatch(r"(.+)-v(\d+)\.sqlite", path.name)
    if match is None:
        return
    prefix, current = match.group(1), int(match.group(2))
    stale = re.compile(re.escape(prefix) + r"(?:-v(\d+))?\.sqlite")
    try:
        candidates = list(path.parent.glob(f"{prefix}*.sqlite"))
    except OSError:
        return
    for old in candidates:
        found = stale.fullmatch(old.name)
        if found is None or (found.group(1) is not None and int(found.group(1)) >= current):
            continue
        if not _closed(old):
            continue
        for suffix in ("", "-wal", "-shm", "-journal"):
            try:
                Path(str(old) + suffix).unlink(missing_ok=True)
            except OSError:
                # Windows refuses while another process holds it; a later run removes it.
                pass


def _closed(path: Path) -> bool:
    """Whether no process has the WAL-mode SQLite file at ``path`` open.

    An open WAL database keeps its -shm file. The last connection to close deletes it, so a
    short probe clears one left by a crash and a -shm that survives the probe means the file
    is in use (an older engine in a DCC, say), and deleting it would pull the file from under
    that process's next connection.
    """
    shm = Path(str(path) + "-shm")
    if not shm.exists():
        return True
    try:
        conn = sqlite3.connect(str(path), timeout=0.0)
        try:
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        pass
    return not shm.exists()
