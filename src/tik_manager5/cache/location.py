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

__all__ = ["CACHE_ENV", "cache_file", "default_cache_dir"]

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
    with the same folder name on different shares never share a cache.
    """
    root = os.path.normcase(os.path.abspath(os.fspath(project_root)))
    digest = hashlib.sha256(f"{root}\n{actor}".encode()).hexdigest()[:16]
    name = _SAFE.sub("_", Path(root).name)[:40] or "project"
    return Path(cache_dir) / f"{name}-{digest}.sqlite"
