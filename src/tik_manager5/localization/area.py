"""The Local Cache Folder and each project's area in it (decision 0014, item 3).

TM4 kept localized files under ``<cache>/<project folder name>/``, so two projects called
"Show" shared one cache and one purge. Here each project's area is
``<Local Cache Folder>/<project name>-<last 12 hex of the project id>/``: the id's random
tail keeps two same-named projects apart and Windows paths short. The area mirrors the
project-relative paths of origin, and holds a ``.tik-local.json`` marker naming the
project, so a path inside it maps back to its project wherever the folder moves.

The folder itself is checked when it is set: it must be writable, have free space, and not
be inside a project, the studio folder or a folder a sync tool (Dropbox, Google Drive,
OneDrive, Syncthing) copies around, since local work exists to keep files out of those.
Every problem is a sentence.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tik_manager5.core.machine import host_name

__all__ = [
    "LOCAL_FILES_ENV",
    "MARKER_NAME",
    "STATE_DIR",
    "LocalArea",
    "area_name",
    "areas",
    "check_cache_folder",
    "default_cache_folder",
    "find_area_root",
    "machine_id",
]

#: Another Local Cache Folder when the user has not set one (tests, deployments).
LOCAL_FILES_ENV = "TIK_LOCAL_FILES"
#: The marker at each area's root.
MARKER_NAME = ".tik-local.json"
#: This machine's own bookkeeping inside the Local Cache Folder (the local files DB).
STATE_DIR = ".tik-local"
MARKER_SCHEMA = 1

#: Folder names sync tools keep in step between machines.
_SYNC_FOLDERS = ("dropbox", "google drive", "googledrive", "onedrive", "icloud", "box sync")
_SAFE = re.compile(r"[^A-Za-z0-9_.-]+")
#: Free space below this is refused when the folder is set.
MIN_FREE_BYTES = 1 << 30


def default_cache_folder() -> Path:
    """``TIK_LOCAL_FILES``, else beside the index caches: ``%LOCALAPPDATA%\\Tik\\files``,
    ``~/Library/Caches/Tik/files`` or ``$XDG_CACHE_HOME/tik/files``."""
    override = os.environ.get(LOCAL_FILES_ENV)
    if override:
        return Path(override)
    from tik_manager5.cache.location import CACHE_ENV, default_cache_dir

    if os.environ.get(CACHE_ENV):
        return Path(os.environ[CACHE_ENV]) / "files"
    return default_cache_dir().parent / "files"


def area_name(project_name: str, project_id: str) -> str:
    """``<name>-<last 12 hex of the id>``: never the folder name alone (TM4's collision)."""
    tail = project_id.replace("-", "")[-12:].lower()
    name = _SAFE.sub("_", project_name or "project").strip("._")[:40] or "project"
    return f"{name}-{tail}"


def machine_id(folder: str | os.PathLike[str]) -> str:
    """This machine's id, kept in the Local Cache Folder: it survives a hostname change, so
    a renamed machine still knows its own files."""
    state = Path(folder) / STATE_DIR
    path = state / "machine.json"
    try:
        found = json.loads(path.read_text(encoding="utf-8")).get("machine_id")
        if isinstance(found, str) and found:
            return found
    except (OSError, ValueError, AttributeError):
        pass
    value = uuid.uuid4().hex
    try:
        state.mkdir(parents=True, exist_ok=True)
        tmp = state / f".machine.{secrets.token_hex(4)}.tmp"
        tmp.write_text(json.dumps({"machine_id": value, "host": host_name()}))
        os.replace(tmp, path)
    except OSError:
        pass
    return value


@dataclass(frozen=True)
class LocalArea:
    """One project's area in a Local Cache Folder."""

    folder: Path
    project_id: str
    project_name: str = ""

    @property
    def root(self) -> Path:
        return self.folder / area_name(self.project_name, self.project_id)

    @property
    def marker(self) -> Path:
        return self.root / MARKER_NAME

    @property
    def staging(self) -> Path:
        """Where staged publishes are extracted before they are sent (decision 0014, 6)."""
        return self.root / ".staging"

    def path(self, rel_path: str) -> Path:
        """The local copy of a project-relative POSIX path."""
        return self.root.joinpath(*rel_path.split("/"))

    def rel_path(self, path: str | os.PathLike[str]) -> str:
        """The project-relative path of a file inside the area; ``ValueError`` outside."""
        absolute = Path(os.path.abspath(path))
        return absolute.relative_to(Path(os.path.abspath(self.root))).as_posix()

    def exists(self) -> bool:
        return self.root.is_dir()

    def read_marker(self) -> dict[str, Any] | None:
        try:
            data = json.loads(self.marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def ensure(self, origin_root: str | os.PathLike[str] | None = None, host: str = "") -> Path:
        """Create the area and its marker on first use; record this machine's origin root."""
        self.root.mkdir(parents=True, exist_ok=True)
        data = self.read_marker() or {}
        roots = dict(data.get("origin_roots") or {})
        host = host or host_name()
        changed = data.get("project_id") != self.project_id
        if origin_root is not None and roots.get(host) != str(origin_root):
            roots[host] = str(origin_root)
            changed = True
        if changed or not self.marker.is_file():
            data.update(
                {
                    "schema_version": MARKER_SCHEMA,
                    "project_id": self.project_id,
                    "project_name": self.project_name,
                    "origin_roots": roots,
                    "machine_id": machine_id(self.folder),
                }
            )
            tmp = self.root / f".tik-local.{secrets.token_hex(4)}.tmp"
            tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self.marker)
        return self.root


def areas(folder: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """Every area in a Local Cache Folder, from its markers (projects not open too):
    ``{root, project_id, project_name, origin_roots}``."""
    out = []
    base = Path(folder)
    try:
        children = sorted(p for p in base.iterdir() if p.is_dir())
    except OSError:
        return []
    for child in children:
        try:
            data = json.loads((child / MARKER_NAME).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("project_id"), str):
            out.append(
                {
                    "root": str(child),
                    "project_id": data["project_id"],
                    "project_name": str(data.get("project_name") or ""),
                    "origin_roots": dict(data.get("origin_roots") or {}),
                }
            )
    return out


def find_area_root(path: str | os.PathLike[str]) -> tuple[Path, dict[str, Any]] | None:
    """The area a path is inside (its root and marker), or None: how a scene opened from
    the Local Cache Folder is mapped back to its project."""
    current = Path(os.path.abspath(path))
    for candidate in (current, *current.parents):
        marker = candidate / MARKER_NAME
        if marker.is_file():
            try:
                data = json.loads(marker.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
            return (candidate, data) if isinstance(data, dict) else None
    return None


def _holds_project(folder: Path) -> bool:
    """Whether ``folder`` is a project: its ``.tik`` holds a store, not only ``run``."""
    meta = folder / ".tik"
    try:
        return any((meta / name).is_dir() for name in ("records", "events", "claims", "pointers"))
    except OSError:
        return False


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
    except ValueError:
        return False
    return True


def check_cache_folder(
    folder: str | os.PathLike[str],
    *,
    project_roots: Iterable[str | os.PathLike[str]] = (),
    studio_folder: str | os.PathLike[str] | None = None,
    min_free: int = MIN_FREE_BYTES,
) -> list[str]:
    """What is wrong with ``folder`` as a Local Cache Folder, as sentences ([] when fine).
    It is created when missing, and a probe file is written and removed."""
    problems: list[str] = []
    path = Path(os.path.abspath(os.path.expanduser(os.fspath(folder))))
    for root in project_roots:
        root_path = Path(os.path.abspath(root))
        if _inside(path, root_path) or _inside(root_path, path):
            problems.append(
                f"{path} is inside the project folder {root_path}. Pick a folder on this "
                "machine's own disk."
            )
    if studio_folder and _inside(path, Path(os.path.abspath(studio_folder))):
        problems.append(f"{path} is inside the studio folder. Pick a folder on this machine.")
    if any(_holds_project(p) for p in (path, *path.parents)):
        problems.append(f"{path} is inside a Tik Manager project. Pick another folder.")
    lowered = [part.lower() for part in path.parts]
    for part in lowered:
        if any(part == name or part.startswith(name + " ") for name in _SYNC_FOLDERS):
            problems.append(
                f"{path} is inside a {part.title()} folder, which a sync tool copies to "
                "other machines. Pick a folder that stays on this machine."
            )
            break
    if any((p / ".stfolder").exists() for p in (path, *path.parents)):
        problems.append(f"{path} is inside a Syncthing folder. Pick one that stays here.")
    if problems:
        return problems  # never create a folder in a place it must not be
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".tik-probe-{secrets.token_hex(4)}"
        probe.write_bytes(b"tik")
        probe.unlink()
    except OSError as exc:
        problems.append(f"{path} cannot be written to: {exc.strerror or exc}.")
        return problems
    try:
        free = shutil.disk_usage(path).free
    except OSError:
        free = None
    if free is not None and free < min_free:
        problems.append(f"{path} has only {free / (1 << 30):.1f} GB free; local work needs room.")
    return problems


def free_space(folder: str | os.PathLike[str]) -> int | None:
    """Free bytes on the folder's disk (its nearest existing parent), or None."""
    path = Path(os.path.abspath(folder))
    for candidate in (path, *path.parents):
        if candidate.exists():
            try:
                return shutil.disk_usage(candidate).free
            except OSError:
                return None
    return None
