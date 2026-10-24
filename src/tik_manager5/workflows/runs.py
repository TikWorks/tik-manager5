"""Run directories: what each step of a workflow run did, so the next run can resume.

A run directory belongs to one machine and one thing being published (the
bridge keys it by work version id). It is local state, never project data::

    <runs root>/<key>/run.json            the run manifest: workflow, DCC, Python,
                                          platform, context, scene hash, attempt
    <runs root>/<key>/steps/<step>.json   one step's last outcome: its inputs hash,
                                          state, message, and the elements it wrote
                                          (role, path, sha256, size)

Element files stay where the extractor wrote them (the publish version folder,
which a failed publish leaves in place). A later run that finds the same inputs
hash, and the files still matching their hashes, copies them into its own
output folder instead of running the extractor again.

The runs root is ``TIK_RUNS_DIR`` when set, else the user's cache folder:
``%LOCALAPPDATA%\\Tik\\runs``, ``~/Library/Caches/Tik/runs`` or
``$XDG_CACHE_HOME/tik/runs``.

Python 3.9 syntax: the DCC bridge imports this package.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from tik_manager5.core.files import bundle_files

__all__ = ["RUNS_ENV", "RunDir", "default_runs_root", "hash_path"]

RUNS_ENV = "TIK_RUNS_DIR"
_CHUNK = 1024 * 1024
_SAFE = re.compile(r"[^A-Za-z0-9_.-]")


def default_runs_root() -> Path:
    override = os.environ.get(RUNS_ENV)
    if override:
        return Path(override)
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "Tik" / "runs"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "Tik" / "runs"
    xdg = os.environ.get("XDG_CACHE_HOME")
    return (Path(xdg) if xdg else Path.home() / ".cache") / "tik" / "runs"


def hash_path(path: Path) -> tuple[str, int]:
    """``(sha256 hex, size)`` of a file, or of a folder's files (relative path and
    content, sorted), read in 1 MiB chunks."""
    path = Path(path)
    if path.is_dir():
        digest = hashlib.sha256()
        size = 0
        for child in bundle_files(path):
            sha, n = _hash_file(child)
            digest.update(child.relative_to(path).as_posix().encode("utf-8") + b"\0")
            digest.update(sha.encode("ascii") + b"\n")
            size += n
        return digest.hexdigest(), size
    return _hash_file(path)


def _hash_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(_CHUNK)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


class RunDir:
    """One run directory. Every write replaces a whole file atomically."""

    def __init__(self, path: Path | str):
        self.path = Path(path)

    @classmethod
    def for_key(cls, key: str, root: Path | str | None = None) -> RunDir:
        base = Path(root) if root is not None else default_runs_root()
        return cls(base / (_SAFE.sub("_", key) or "run"))

    # -- manifest ------------------------------------------------------------------

    @property
    def manifest_path(self) -> Path:
        return self.path / "run.json"

    def read_manifest(self) -> dict[str, Any] | None:
        return _read(self.manifest_path)

    def begin(self, manifest: dict[str, Any]) -> dict[str, Any]:
        """Write the manifest of a new attempt (``attempt`` counts up from 1)."""
        previous = self.read_manifest() or {}
        attempt = previous.get("attempt", 0)
        manifest = dict(manifest, attempt=(attempt if isinstance(attempt, int) else 0) + 1)
        _write(self.manifest_path, manifest)
        return manifest

    # -- steps -----------------------------------------------------------------------

    def step_path(self, step_id: str) -> Path:
        return self.path / "steps" / ("{}.json".format(_SAFE.sub("_", step_id)))

    def read_step(self, step_id: str) -> dict[str, Any] | None:
        data = _read(self.step_path(step_id))
        if data is None or data.get("step") != step_id:
            return None
        return data

    def write_step(self, step_id: str, data: dict[str, Any]) -> None:
        _write(self.step_path(step_id), dict(data, step=step_id))

    def remove(self) -> None:
        """Delete the run directory (after a publish was committed). Never raises."""
        shutil.rmtree(str(self.path), ignore_errors=True)

    def steps(self) -> dict[str, dict[str, Any]]:
        out = {}
        folder = self.path / "steps"
        if folder.is_dir():
            for path in sorted(folder.glob("*.json")):
                data = _read(path)
                if data is not None and isinstance(data.get("step"), str):
                    out[data["step"]] = data
        return out


def _read(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False, default=str) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
