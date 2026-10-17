"""``support.*`` sidecar methods (TM5-162): diagnostics and the opt-in update check.

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is
imported. ``support.check_updates`` and ``support.download_update`` make no network call
unless the ``updates.check`` setting is on (see ``tik_manager5.support.updates``).
"""

from __future__ import annotations

import os
import tempfile
from typing import Any

from tik_manager5 import __version__
from tik_manager5.engine.settings import studio_folder
from tik_manager5.sidecar.api import Param, SidecarApi, method
from tik_manager5.sidecar.settings import OPTIONAL_HANDLE, _resolved, _settings_get
from tik_manager5.support import diagnostics, updates


def _section(api: SidecarApi, p: dict[str, Any], name: str) -> dict[str, Any]:
    resolved = _settings_get(api, {"handle": p.get("handle")})
    return {i["key"]: i["value"] for i in resolved.get("items", []) if i["section"] == name}


def _context(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    principal = api.principal
    out: dict[str, Any] = {
        "host": api.host,
        "principal": getattr(principal, "id", str(principal)),
    }
    folder = studio_folder()
    out["studio_folder"] = str(folder) if folder else ""
    if p.get("handle"):
        project = api.project(p["handle"])
        root = str(project.project_root)
        with project.lock:
            records = project.engine.index.records("project")
        record = records[0] if records else None
        out["project"] = {
            "id": record.id if record else None,
            "label": str(record.body.get("name", "")) if record else "",
            "root": root,
        }
        out["project_root"] = str(root)
    return out


@method(
    "support.diagnostics",
    "What a support report needs from this process: engine and Python versions, OS, the "
    "principal, the project and studio folder, and this process's log file, level, "
    "session and last 40 log lines.",
    (OPTIONAL_HANDLE,),
    result="Diagnostics",
)
def _diagnostics(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    return diagnostics.collect(**_context(api, p))


@method(
    "support.bundle",
    "Write a diagnostics zip at path: support.diagnostics plus the hub's own facts "
    "(extra), every Tik log file of this machine, the settings with secrets redacted and "
    "a tik verify summary of the open project. Nothing is sent anywhere.",
    (
        OPTIONAL_HANDLE,
        Param("path", "string", description="Where to write the .zip."),
        Param("extra", "object", required=False, default=None, nullable=True),
        Param("verify", "boolean", required=False, default=True),
    ),
    result="{path, files}",
)
def _bundle(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    context = _context(api, p)
    diag = diagnostics.collect(**context)
    diag.update(p.get("extra") or {})
    verify = None
    if p.get("verify", True):
        verify = diagnostics.verify_summary(context.get("project_root"))
    settings = _resolved(api, {"handle": p.get("handle")})
    return diagnostics.write_bundle(p["path"], diag, settings=settings, verify=verify)


@method(
    "support.check_updates",
    "Whether a newer Tik Manager is offered, by the updates settings (channel, feed, "
    "pinned version). Makes no network call unless updates.check is on: then status is "
    '"off". Never fails on a network problem: status "offline".',
    (OPTIONAL_HANDLE,),
    result="{status, current, message, release, approved}",
)
def _check_updates(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    config = _section(api, p, "updates")
    out = updates.check(config, __version__)
    out["channel"] = str(config.get("channel") or "stable")
    return out


@method(
    "support.download_update",
    "Download a release's installer (from support.check_updates) and keep it only when "
    "its SHA-256 matches the feed's. Refused when updates.check is off.",
    (
        OPTIONAL_HANDLE,
        Param("release", "object", description="The release support.check_updates offered."),
        Param("folder", "string", required=False, nullable=True, default=None),
    ),
    result="{path, sha256}",
)
def _download_update(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    config = _section(api, p, "updates")
    folder = p.get("folder") or os.path.join(tempfile.gettempdir(), "tik-updates")
    try:
        path = updates.download(config, p["release"], folder)
    except updates.UpdateError as exc:
        raise ValueError(str(exc)) from None
    return {"path": str(path), "sha256": updates.sha256_of(path)}
