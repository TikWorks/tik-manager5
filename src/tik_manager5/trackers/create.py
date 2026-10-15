"""A new project made from a tracker project (TM4's "create project from" Kitsu or ShotGrid).

TM4 made a management-driven project in one step: pick a tracker project, and the project
folder is named after it, linked and synced. TM5 does the same in three plain steps that
the hub's New Project and ``tik tracker new-project`` share:

1. :func:`find_project` picks the tracker project by id or name;
2. the caller makes the project the usual way (``project.create`` / ``tik init``), in
   ``<projects folder>/<tracker project name>``;
3. :func:`start_from_tracker` links it and runs the first sync, which also defines a
   category for every task type the tracker uses that nothing defines yet.
"""

from __future__ import annotations

from tik_manager5.core import metadata as md
from tik_manager5.core.errors import TikError
from tik_manager5.trackers import link_project, pick_status, require_link
from tik_manager5.trackers.links import project_record
from tik_manager5.trackers.port import TrackerNotFound, TrackerPort, TrackerProject
from tik_manager5.trackers.sync import Sync, SyncResult, set_metadata

__all__ = ["find_project", "start_from_tracker"]


def find_project(port: TrackerPort, wanted: str) -> TrackerProject:
    """The tracker project whose id or name is ``wanted`` (a name in any case when only
    one matches). ``TrackerNotFound`` names the projects there are."""
    wanted = wanted.strip()
    projects = port.projects()
    found = [p for p in projects if wanted in (p.id, p.name)]
    if not found:
        found = [p for p in projects if p.name.casefold() == wanted.casefold()]
    if len(found) == 1:
        return found[0]
    names = ", ".join(p.name for p in projects) or "none"
    what = "several projects match" if found else "no project matches"
    raise TrackerNotFound(f"{port.label}: {what} {wanted!r} (projects: {names})")


def start_from_tracker(
    engine,
    port: TrackerPort,
    project: TrackerProject,
    *,
    push_on_publish: bool = True,
    publish_status: str = "",
    drives_structure: bool = False,
    dry_run: bool = False,
) -> SyncResult:
    """Link a new project to ``project`` and run its first sync (``dry_run``: plan only).
    The link is written either way, so a later ``tik tracker sync`` finds it.
    ``drives_structure``: the tracker owns the structure (TM4's management-driven
    project; TM5-145)."""
    status_name = pick_status(port, publish_status)
    link_project(
        engine,
        port.name,
        port.url,
        project.id,
        project.name,
        push_on_publish=push_on_publish,
        publish_status=status_name,
        drives_structure=drives_structure,
    )
    _start_metadata(engine, project)
    link = require_link(engine, port.name)
    sync = Sync(engine, port, link)
    plan = sync.plan()
    return SyncResult(plan, dry_run=True) if dry_run else sync.apply(plan)


def _start_metadata(engine, project: TrackerProject) -> None:
    """The tracker project's fps and resolution on the new project, unless it (or its
    template) already sets them (TM4 copied Kitsu's project fps and resolution)."""
    record = project_record(engine.index)
    if record is None:
        return
    for key, value in project.metadata.items():
        if engine.index.value(record.id, md.field_for(key)) is None:
            try:
                set_metadata(engine, record.id, key, value)
            except (TikError, ValueError):
                continue  # a value TM5 cannot read: the project starts without it
