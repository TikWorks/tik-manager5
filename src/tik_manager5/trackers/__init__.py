"""Production trackers: link a TM5 project to Kitsu, ftrack or Flow Production Tracking.

TM4 users keep their Kitsu and ShotGrid sync in TM5 through this package
(docs/decisions/0005-production-trackers.md, 0008-ftrack-and-flow.md):

- ``port``: the ``TrackerPort`` every adapter implements (connect, projects, pull, statuses,
  post a publish), in tracker-neutral shapes.
- ``kitsu``: Kitsu over its REST API with ``urllib`` (no gazu).
- ``ftrack``: ftrack over its JSON API with ``urllib`` (no ftrack_api).
- ``flow``: Flow Production Tracking (formerly ShotGrid) over its REST API with ``urllib``
  (no shotgun_api3).
- ``credentials``: logins from the environment or the user's ``trackers.json``; never stored
  in a project.
- ``links``: the ``tracker.<name>`` link annotations on the project and on the records sync
  made.
- ``sync``: pull a tracker project into subprojects, tasks and categories, TM4's layout,
  with a dry run.
- ``push``: comment on the tracker task when a publish version is made.

Adding a tracker means one adapter class and one entry in ``TRACKERS``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from tik_manager5.core.annotations import tracker_field
from tik_manager5.trackers.credentials import (
    Credentials,
    forget_credentials,
    load_credentials,
    normalize_url,
    save_credentials,
)
from tik_manager5.trackers.flow import FlowTracker
from tik_manager5.trackers.ftrack import FtrackTracker
from tik_manager5.trackers.kitsu import KitsuTracker
from tik_manager5.trackers.links import ProjectLink, project_link, project_record, record_links
from tik_manager5.trackers.port import (
    TrackerAuthError,
    TrackerError,
    TrackerNotFound,
    TrackerNotLinked,
    TrackerPort,
    TrackerUnavailable,
    TrackerUser,
)
from tik_manager5.trackers.sessions import SESSIONS

__all__ = [
    "TRACKERS",
    "TrackerInfo",
    "TrackerError",
    "TrackerAuthError",
    "TrackerUnavailable",
    "TrackerNotFound",
    "TrackerNotLinked",
    "TrackerPort",
    "ProjectLink",
    "tracker_info",
    "open_tracker",
    "sign_in",
    "sign_out",
    "entity_url",
    "SESSIONS",
    "link_project",
    "unlink_project",
    "require_link",
    "linked_tracker",
    "pick_status",
    "status",
]


class TrackerInfo:
    """A tracker TM5 can talk to: its key, its name for people, and its adapter."""

    def __init__(self, name: str, label: str, factory: Callable[..., TrackerPort]):
        self.name = name
        self.label = label
        self.factory = factory

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "label": self.label}


#: Trackers by link key (the ``tracker.<name>`` annotation). SyncSketch slots in here.
TRACKERS: dict[str, TrackerInfo] = {
    "kitsu": TrackerInfo("kitsu", "Kitsu", KitsuTracker),
    "ftrack": TrackerInfo("ftrack", "ftrack", FtrackTracker),
    "flow": TrackerInfo("flow", "Flow", FlowTracker),
}


def tracker_info(name: str) -> TrackerInfo:
    try:
        return TRACKERS[name]
    except KeyError:
        known = ", ".join(sorted(TRACKERS))
        raise TrackerError(f"unknown tracker {name!r}; TM5 knows {known}") from None


def open_tracker(
    name: str,
    url: str,
    credentials: Credentials | None = None,
    *,
    timeout: float | None = None,
    reuse: bool = False,
) -> TrackerPort:
    """An adapter for ``url``, logged in with ``credentials`` or the machine's own login
    (``tik_manager5.trackers.credentials``).

    With the machine's own login, a renewed session is remembered again (TM5-146), and a
    password left in trackers.json from before is replaced by the session it opens.
    ``reuse`` hands back the adapter an earlier call opened for the same server and login
    (``SESSIONS``), so a sidecar signs in once, not on every call."""
    info = tracker_info(name)
    loaded = credentials is None
    creds = credentials if credentials is not None else load_credentials(name, url)
    key = (name, normalize_url(url), creds.login, creds.kind)
    if reuse and timeout is None:
        cached = SESSIONS.get(key)
        if cached is not None:
            return cached
    options: dict[str, Any] = {}
    if timeout is not None:
        options["timeout"] = timeout
    port = info.factory(url, creds, **options)
    if loaded and not creds.source.startswith("environment") and creds.usable:
        _remember_renewals(port, name, url, creds.login)
        if not creds.store and creds.token and not creds.password:
            # A key left in plain trackers.json by an older version: into the secret store.
            save_credentials(name, url, login=creds.login, token=creds.token)
    if reuse and timeout is None:
        port = SESSIONS.put(key, port)
    return port


def _remember_renewals(port: Any, name: str, url: str, login: str) -> None:
    if not hasattr(port, "on_session"):
        return

    def remember(session: dict[str, str]) -> None:
        if session:
            save_credentials(name, url, login=login, **session)

    port.on_session = remember


def sign_in(
    name: str, url: str, credentials: Credentials, *, remember: bool = True
) -> tuple[TrackerUser, TrackerPort]:
    """Sign in with what a person typed (a password, a key) or a browser sign-in, and
    with ``remember`` keep the session it opened, never the password (TM5-146)."""
    port = open_tracker(name, url, credentials)
    user = port.connect()
    SESSIONS.drop(name, url)
    if remember:
        session = port.session() if hasattr(port, "session") else {}
        if not session and credentials.token:
            session = {"token": credentials.token}
        if session:
            login = credentials.login or user.login
            save_credentials(name, url, login=login, **session)
            _remember_renewals(port, name, url, login)
    return user, port


def sign_out(name: str, url: str) -> bool:
    """Forget this machine's session for ``url`` (and the secret store's copy)."""
    tracker_info(name)
    SESSIONS.drop(name, url)
    return forget_credentials(name, url)


def entity_url(engine, record_id: str, name: str | None = None) -> list[dict[str, str]]:
    """``[{tracker, label, url}]``: where a subproject, task, category or publish version
    lives on each tracker the project is linked to, built from the links alone (no
    sign-in, no call to the tracker). A publish version opens the version its publish
    made (Flow, ftrack), else its category's task."""
    from tik_manager5.trackers.links import record_link

    record = engine.index.get(record_id)
    out = []
    for tracker in [name] if name else list(TRACKERS):
        link = project_link(engine.index, tracker)
        if link is None:
            continue
        port = open_tracker(tracker, link.url, Credentials())
        target = _url_target(engine, record, tracker, record_link)
        if target is None:
            continue
        entity, entity_id, parent = target
        out.append(
            {
                "tracker": tracker,
                "label": TRACKERS[tracker].label,
                "url": port.entity_url(link.project_id, entity, entity_id, parent),
            }
        )
    return out


def _url_target(engine, record, tracker: str, record_link) -> tuple[str, str, str] | None:
    """(entity, id, parent entity) of what a record opens on ``tracker``."""
    index = engine.index
    if record.kind == "project":
        return ("project", "", "")
    if record.kind == "publish_version":
        marker = index.value(record.id, tracker_field(tracker))
        if isinstance(marker, dict) and marker.get("version_id"):
            kind = "Version" if tracker == "flow" else "AssetVersion"
            version_id = str(marker["version_id"])
            if tracker == "flow" and ":" not in version_id:
                version_id = f"{kind}:{version_id}"
            return ("version", version_id, "")
    # The logical parents (a record moved with Engine.move follows its new parent), as
    # sync and publish_target do.
    chain = [record, *index.ancestors(record.id)]
    for position, current in enumerate(chain):
        link = record_link(index, current, tracker)
        if link is not None and link.entity != "root":
            parent = ""
            if link.entity == "task" and position + 1 < len(chain):
                above = record_link(index, chain[position + 1], tracker)
                parent = above.entity if above is not None else ""
            return (link.entity, link.id, parent)
    return None


def pick_status(port: TrackerPort, text: str) -> str:
    """The tracker's own spelling of a status a person typed ("wfa", "waiting for
    approval"), among those an artist may set; empty text stays empty."""
    text = (text or "").strip()
    if not text:
        return ""
    resolve = getattr(port, "resolve_status", None)
    found = resolve(text) if resolve is not None else None
    if found is None:
        found = next((s for s in port.statuses() if s.casefold() == text.casefold()), None)
    if found is None:
        raise TrackerError(
            f"{port.label} has no status {text!r} an artist may set; pick one of "
            + ", ".join(port.statuses())
        )
    return found


def linked_tracker(engine, name: str | None = None) -> str:
    """``name`` when given, else the tracker the project is linked to (Kitsu when it is
    linked to none, or to several and none was named)."""
    if name:
        tracker_info(name)
        return name
    linked = [t for t in TRACKERS if project_link(engine.index, t) is not None]
    return linked[0] if len(linked) == 1 else "kitsu"


def require_link(engine, name: str = "kitsu") -> ProjectLink:
    link = project_link(engine.index, name)
    if link is None:
        label = tracker_info(name).label
        raise TrackerNotLinked(
            f"This project is not linked to {label}. Link it first (hub: Project Settings > "
            f"Production tracker, or `tik tracker link`)."
        )
    return link


def link_project(
    engine,
    name: str,
    url: str,
    project_id: str,
    project_name: str = "",
    *,
    push_on_publish: bool = True,
    publish_status: str = "",
    drives_structure: bool = False,
):
    """Write the project's link annotation. Returns the annotation record.
    ``drives_structure`` makes the tracker own the structure (TM5-145)."""
    tracker_info(name)
    project = project_record(engine.index)
    if project is None:
        raise TrackerError("this folder holds no project")
    link = ProjectLink(
        name, url, project_id, project_name, push_on_publish, publish_status, drives_structure
    )
    return engine.annotate(project.id, tracker_field(name), link.to_value())


def unlink_project(engine, name: str = "kitsu"):
    """Drop the project's link (a null annotation). Links on subprojects, tasks and
    categories stay, so linking again finds them."""
    require_link(engine, name)
    project = project_record(engine.index)
    return engine.annotate(project.id, tracker_field(name), None)


def status(engine) -> dict[str, Any]:
    """Which trackers the project is linked to, the login this machine would use, how many
    records are linked and how many publish pushes wait."""
    from tik_manager5.trackers.push import pending_publish_versions

    engine.refresh()
    links = []
    for name, info in TRACKERS.items():
        link = project_link(engine.index, name)
        if link is None:
            continue
        counts = {"subproject": 0, "task": 0, "category": 0}
        for linked in record_links(engine.index, name):
            if linked.entity != "root" and not engine.index.is_deleted(linked.record.id):
                counts[linked.record.kind] = counts.get(linked.record.kind, 0) + 1
        links.append(
            {
                **link.to_dict(),
                "label": info.label,
                "credentials": load_credentials(name, link.url).describe(),
                "linked": counts,
                "pending_pushes": len(pending_publish_versions(engine, name)),
            }
        )
    return {"trackers": [t.to_dict() for t in TRACKERS.values()], "links": links}
