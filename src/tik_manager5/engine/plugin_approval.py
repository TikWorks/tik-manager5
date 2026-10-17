"""Which studio and project plugin files may run (TM5-125).

TM4 imported every ``.py`` in the commons folder, so anyone who could write there could run
code on every artist's machine. Here, outside access mode open, a studio or project plugin
file is imported only when the studio approved its sha256 (``plugin_approval`` studio
settings: ``{sha256: {file, scope}}``). Approving needs ``manage_integrations``; a changed
file needs approving again, and the old approval says which file it was.

``tik studio approve-plugins``, the sidecar's ``studio.plugins`` and ``studio.approve_plugins``
and the hub's Settings > Studio > Plugin approval all use these.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from tik_manager5.engine.settings import Studio
from tik_manager5.plugins.folders import plugin_files, plugin_folders

__all__ = ["SECTION", "approve", "plugin_status", "revoke"]

SECTION = "plugin_approval"


def _sha256(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def plugin_status(
    studio: Studio, project_root: str | os.PathLike[str] | None = None
) -> dict[str, Any]:
    """Every studio (and the project's) plugin file with its hash and whether it may run:
    ``{required, files: [{scope, file, path, sha256, approved, changed}], approved}``.
    ``changed``: an earlier version of the same file was approved."""
    approvals = studio.values(SECTION)
    by_file: dict[tuple[str, str], str] = {}
    for sha, entry in approvals.items():
        if isinstance(entry, dict):
            by_file[(str(entry.get("scope", "")), str(entry.get("file", "")))] = sha
    folders = plugin_folders(project_root, studio=studio.folder, extra=[])
    files = []
    for folder, path in plugin_files(f for f in folders if f.scope in ("studio", "project")):
        try:
            sha = _sha256(path)
        except OSError:
            continue
        rel = path.relative_to(folder.path).as_posix()
        approved = sha in approvals
        files.append(
            {
                "scope": folder.scope,
                "file": rel,
                "path": str(path),
                "sha256": sha,
                "approved": approved,
                "changed": not approved and (folder.scope, rel) in by_file,
            }
        )
    return {
        "required": studio.record() is not None and studio.mode() != "open",
        "files": files,
        "approved": [{"sha256": sha, **dict(entry)} for sha, entry in sorted(approvals.items())],
    }


def approve(studio: Studio, files: list[dict[str, Any]]) -> list[str]:
    """Approve each ``{sha256, file, scope}``; returns the hashes approved. Needs
    ``manage_integrations`` (the studio refuses otherwise)."""
    done = []
    for entry in files:
        sha = str(entry["sha256"])
        studio.set(
            SECTION, sha, {"file": str(entry.get("file", "")), "scope": str(entry.get("scope", ""))}
        )
        done.append(sha)
    return done


def revoke(studio: Studio, sha256: str) -> None:
    """Take an approval back (the file stops loading on the next publish)."""
    studio.set(SECTION, sha256, None)
