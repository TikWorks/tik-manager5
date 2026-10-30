"""Affinity (new in TM5, TM5-98): Photo, Designer and Publisher 2, and Affinity 3.

Affinity runs no Python, has no scripting interface and takes no plugins, so nothing of
Tik Manager can run inside it, and no panel can talk to it the way Photoshop's does
(decision 0015). The route chosen is the safest one that works: **file-based work,
driven from Tik Manager's own Python**. This handler runs in the Affinity host
(``tik_bridge.affinity_setup.host``), the hub attaches to it as to any DCC, and Affinity
is only ever handed a file to open.

A work version is never edited in place (TM4's standalone works were, so a saved version
could change after the fact). Opening one checks out a **working copy** into Tik
Manager's Affinity folder and opens that in Affinity; the artist saves there as usual
(Ctrl+S). New Version and Publish copy the working copy in as the next work version, and
the working copy stays open. So:

- :meth:`current_scene` is the work version the working copy came from (or was last
  saved as), which is what the session needs to find the work;
- :meth:`is_modified` is true when the working copy differs from that work version
  (sha256), so the hub asks before loading over it and a publish versions it first;
- the Source extract is a copy of the work version itself.

The state (which work version, which working copy, its hash) is kept in ``state.json``
in that folder, so it survives the host stopping.

What it cannot do: thumbnails, exports (Image, PDF) and ingest need Affinity to act, and
it has nothing to act through.

Python 3.9 syntax.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import time
from typing import Any, Dict, List, Optional

from tik_bridge.handlers.base import DccHandler

__all__ = [
    "DOCUMENT_EXTENSIONS",
    "FOLDER_ENV",
    "AffinityHandler",
    "default_folder",
    "load_state",
    "working_copy_for",
]

#: Affinity 3's documents first, then Photo, Designer and Publisher 2's.
DOCUMENT_EXTENSIONS = [".af", ".afphoto", ".afdesign", ".afpub"]
#: Overrides Tik Manager's Affinity folder (tests, studios with roaming profiles).
FOLDER_ENV = "TIK_AFFINITY_DIR"
STATE_FILE = "state.json"
_VERSION_SUFFIX = re.compile(r"_v\d{3,}$")
#: A file written this close to when it was hashed may change again without its size or
#: mtime changing (coarse timestamps: FAT keeps two seconds), so its hash is not reused.
_RACY_NS = 2 * 10**9
#: path -> (size, mtime_ns, inode, sha256, hashed at): the last hash of each file.
_HASHES: Dict[str, Any] = {}


def default_folder() -> str:
    """Tik Manager's Affinity folder: ``%LOCALAPPDATA%\\Tik\\affinity``,
    ``~/Library/Application Support/Tik/affinity``, ``~/.local/share/tik/affinity``."""
    override = os.environ.get(FOLDER_ENV)
    if override:
        return override
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/AppData/Local")
        return os.path.join(base, "Tik", "affinity")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/Tik/affinity")
    return os.path.expanduser("~/.local/share/tik/affinity")


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _hash_unless_unchanged(path: str) -> str:
    """:func:`_sha256` of ``path``, reusing the last one while the file's size, mtime and
    inode are those it was hashed at (documents run to a gigabyte, and the hub asks
    :meth:`AffinityHandler.is_modified` on every refresh)."""
    stat = os.stat(path)
    key = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
    known = _HASHES.get(path)
    if known and known[:3] == key and stat.st_mtime_ns < known[4] - _RACY_NS:
        return known[3]
    hashed_at = time.time_ns()
    digest = _sha256(path)
    _HASHES[path] = key + (digest, hashed_at)
    return digest


def working_copy_for(work_version: str, folder: Optional[str] = None) -> str:
    """Where the working copy of ``work_version`` goes: one folder per work (so two works
    of the same name never share one), named after the work without its version."""
    work_folder = os.path.normcase(os.path.abspath(os.path.dirname(work_version)))
    key = hashlib.sha1(work_folder.encode("utf-8")).hexdigest()[:10]
    stem, ext = os.path.splitext(os.path.basename(work_version))
    return os.path.join(
        folder or default_folder(), "working", key, _VERSION_SUFFIX.sub("", stem) + ext
    )


def load_state(folder: Optional[str] = None) -> Dict[str, Any]:
    """``{"scene", "working", "sha256"}``: what is checked out; empty when nothing is."""
    path = os.path.join(folder or default_folder(), STATE_FILE)
    try:
        with open(path, encoding="utf-8") as handle:
            found = json.load(handle)
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _save_state(state: Dict[str, Any]) -> None:
    folder = default_folder()
    os.makedirs(folder, exist_ok=True)
    temp = os.path.join(folder, STATE_FILE + ".tmp")
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=1, sort_keys=True)
    os.replace(temp, os.path.join(folder, STATE_FILE))


def open_in_affinity(path: str) -> None:
    """Hand ``path`` to the application its extension opens with (the Affinity app that
    saved it)."""
    from tik_bridge.handlers.standalone import open_with_default_app

    open_with_default_app(path)


class AffinityHandler(DccHandler):
    """The Affinity document checked out from a work version."""

    name = "affinity"
    #: What it does (TM5-155; tests/bridge/test_capabilities.py keeps it true): nothing
    #: beyond saving and opening, which need no Affinity.
    CAPABILITIES: frozenset = frozenset()
    #: False keeps :meth:`open` from starting Affinity (tests, headless).
    launch = True

    @property  # type: ignore[override]
    def formats(self) -> List[str]:
        """The working copy's extension first, so a new work version keeps its kind."""
        working = load_state().get("working") or ""
        ext = os.path.splitext(working)[1].lower()
        return ([ext] if ext in DOCUMENT_EXTENSIONS else []) + [
            e for e in DOCUMENT_EXTENSIONS if e != ext
        ]

    # -- what is checked out ----------------------------------------------------------------

    def current_scene(self) -> Optional[str]:
        scene = load_state().get("scene")
        return os.path.normpath(scene) if scene and os.path.isfile(scene) else None

    def working_copy(self) -> Optional[str]:
        working = load_state().get("working")
        return working if working and os.path.isfile(working) else None

    def is_modified(self) -> bool:
        """The working copy was saved in Affinity after it was checked out or versioned."""
        state = load_state()
        working = state.get("working")
        if not (working and os.path.isfile(working)):
            return False
        return _hash_unless_unchanged(working) != state.get("sha256")

    def open(self, path, force: bool = True) -> None:
        """Check ``path`` out as a working copy and open that in Affinity. Without
        ``force`` a working copy with changes that are not a work version stops it."""
        source = os.path.abspath(os.fspath(path))
        if not os.path.isfile(source):
            raise RuntimeError("There is no Affinity document at %s" % source)
        if not force and self.is_modified():
            raise RuntimeError(
                "The Affinity working copy has changes that are not a work version yet."
            )
        working = working_copy_for(source)
        os.makedirs(os.path.dirname(working), exist_ok=True)
        shutil.copyfile(source, working)
        _save_state(
            {"scene": source, "working": working, "sha256": _hash_unless_unchanged(working)}
        )
        if self.launch:
            open_in_affinity(working)

    def _save_as(self, abs_path: str) -> str:
        working = self.working_copy()
        if working is None:
            raise RuntimeError(
                "No Affinity document is checked out. Open a work version from Tik Manager "
                "first, or bring a document made in Affinity in with New Work from File."
            )
        shutil.copyfile(working, abs_path)
        _save_state(
            {"scene": abs_path, "working": working, "sha256": _hash_unless_unchanged(working)}
        )
        return abs_path

    def _save(self, abs_path: str) -> None:
        raise RuntimeError("A saved Affinity work version is never written over: use New Version.")

    def save_copy(self, abs_path: str) -> str:
        """The Source extract: the work version's document, copied as it was saved."""
        scene = self.current_scene()
        if scene is None:
            raise RuntimeError("No Affinity work version is checked out.")
        shutil.copyfile(scene, abs_path)
        return abs_path
