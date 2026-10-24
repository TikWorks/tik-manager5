"""``tracker.*`` sidecar methods: link a project to a production tracker, sync, push.

Registered into ``tik_manager5.sidecar.api.REGISTRY`` when ``tik_manager5.sidecar.api`` is
imported. The network calls to the tracker run outside the project's lock; only reading and
writing records holds it. Logins go to the user's tracker config file
(``tik_manager5.trackers.credentials``), never into the project.
"""

from __future__ import annotations

import base64
import threading
from typing import Any

from tik_manager5.sidecar.api import HANDLE, Param, SidecarApi, _engine, method, record_dict
from tik_manager5.trackers import (
    TRACKERS,
    entity_url,
    link_project,
    linked_tracker,
    open_tracker,
    pick_status,
    require_link,
    sign_in,
    sign_out,
    status,
    tracker_info,
    unlink_project,
)
from tik_manager5.trackers.auto import auto_sync, last_sync
from tik_manager5.trackers.credentials import (
    Credentials,
    config_path,
    load_credentials,
    secret_store_note,
)
from tik_manager5.trackers.findings import REASONS, hide, restore
from tik_manager5.trackers.port import TrackerUnavailable
from tik_manager5.trackers.push import push_pending, push_publish_version
from tik_manager5.trackers.sync import Sync

TRACKER = Param(
    "tracker",
    "string",
    required=False,
    default="kitsu",
    enum=tuple(TRACKERS),
    description="Which tracker: " + ", ".join(TRACKERS),
)
URL = Param("url", "string", description="The tracker's address, e.g. https://kitsu.example.com")


def _credentials(tracker: str, url: str) -> dict[str, Any]:
    found = load_credentials(tracker, url).describe()
    found["config_path"] = str(config_path())
    found["secret_store"] = secret_store_note()
    return found


@method(
    "tracker.status",
    "The trackers TM5 can link to, and this project's links: server, tracker project, "
    "publish settings, the login this machine would use (never the secret), how many "
    "subprojects, tasks and categories are linked and how many publish posts wait.",
    (HANDLE,),
    result="TrackerStatus",
)
def _tracker_status(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return status(engine)


@method(
    "tracker.credentials",
    "Whether this machine has a login for a tracker server, and where it comes from "
    "(environment or the user's trackers.json). Never returns the password or token.",
    (TRACKER, URL),
    result="TrackerCredentials",
)
def _tracker_credentials(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    tracker_info(p["tracker"])
    return _credentials(p["tracker"], p["url"])


@method(
    "tracker.login",
    "Sign in to a tracker server and, with remember, keep the session it opens (Kitsu's "
    "tokens, Flow's refresh token) or the API key in the OS secret store, never the "
    "password (TM5-146). Fails with TrackerAuthError when refused.",
    (
        TRACKER,
        URL,
        Param("login", "string", required=False, default="", description="Email or login."),
        Param("password", "string", required=False, default=""),
        Param("token", "string", required=False, default="", description="An API token."),
        Param("remember", "boolean", required=False, default=True),
        Param(
            "handle",
            "string",
            required=False,
            nullable=True,
            default=None,
            description="An open project: the login is noted on your principal record there "
            "as your verified tracker account.",
        ),
    ),
    result="{user: TrackerUser, credentials: TrackerCredentials}",
)
def _tracker_login(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    name, url = p["tracker"], p["url"]
    creds = Credentials(p["login"], p["password"], p["token"], source="typed in")
    if not creds.usable:
        from tik_manager5.sidecar.errors import InvalidParams

        raise InvalidParams("give a login and password, or a token")
    user, _port = sign_in(name, url, creds, remember=p["remember"])
    if p["handle"]:
        from tik_manager5.trackers.people import remember_login

        project, engine = _engine(api, p)
        with project.lock:
            remember_login(engine, name, user)
    return {"user": user.to_dict(), "credentials": _credentials(name, url)}


@method(
    "tracker.logout",
    "Sign out of a tracker server on this machine: forget the session or key (from the "
    "OS secret store too). Environment logins are not touched.",
    (TRACKER, URL),
    result="{forgotten: boolean, credentials: TrackerCredentials}",
)
def _tracker_logout(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    forgotten = sign_out(p["tracker"], p["url"])
    return {"forgotten": forgotten, "credentials": _credentials(p["tracker"], p["url"])}


@method(
    "tracker.web_login",
    "Start a browser sign-in (Flow: SSO and Autodesk Identity sites): returns the page "
    "the person approves the sign-in at, in their own browser, and the request to poll "
    "with tracker.web_login_poll.",
    (TRACKER, URL),
    result="{url: string, request_id: string, browser_url: string}",
)
def _tracker_web_login(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.trackers.port import TrackerError

    if p["tracker"] != "flow":
        raise TrackerError(f"{tracker_info(p['tracker']).label} has no browser sign-in here")
    from tik_manager5.trackers.flow import web_login_start

    return web_login_start(p["url"]).to_dict()


@method(
    "tracker.web_login_poll",
    "Whether the person approved a browser sign-in: {state: pending} until then; once "
    "approved the session is kept (remember) and the result is as tracker.login's.",
    (
        TRACKER,
        URL,
        Param("request_id", "string", description="From tracker.web_login."),
        Param("remember", "boolean", required=False, default=True),
    ),
    result="{state: 'pending'} | {state: 'signed_in', user: TrackerUser, "
    "credentials: TrackerCredentials}",
)
def _tracker_web_login_poll(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.trackers.flow import web_login_poll

    creds = web_login_poll(p["url"], p["request_id"])
    if creds is None:
        return {"state": "pending"}
    user, _port = sign_in(p["tracker"], p["url"], creds, remember=p["remember"])
    return {
        "state": "signed_in",
        "user": user.to_dict(),
        "credentials": _credentials(p["tracker"], p["url"]),
    }


@method(
    "tracker.entity_url",
    "Where a subproject, task, category, publish version or the project lives on each "
    "linked tracker (Open in Kitsu, Flow, ftrack), built from the links: no sign-in.",
    (HANDLE, Param("record_id", "string")),
    result="{urls: {tracker: string, label: string, url: string}[]}",
)
def _tracker_entity_url(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        return {"urls": entity_url(engine, p["record_id"])}


@method(
    "tracker.projects",
    "The projects this machine's login sees on a tracker server, to pick one to link.",
    (TRACKER, URL),
    result="{user: TrackerUser, projects: TrackerProject[]}",
)
def _tracker_projects(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    port = open_tracker(p["tracker"], p["url"], reuse=True)
    user = port.connect()
    found = port.projects()
    with _LISTED_LOCK:
        _LISTED[(p["tracker"], port.url)] = (port, {x.id: x for x in found})
    return {"user": user.to_dict(), "projects": [x.to_dict() for x in found]}


#: (tracker, url) -> the port and the projects tracker.projects last listed, so
#: tracker.thumbnail fetches a picture without listing again.
_LISTED: dict[tuple[str, str], tuple[Any, dict[str, Any]]] = {}
_LISTED_LOCK = threading.Lock()


@method(
    "tracker.thumbnail",
    "A tracker project's picture for the project browser, as base64 (null when it has "
    "none or it cannot be fetched: a missing picture is never an error). Uses the "
    "projects tracker.projects listed last.",
    (TRACKER, URL, Param("project_id", "string", description="The tracker project's id.")),
    result="{data: string | null}",
)
def _tracker_thumbnail(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    from tik_manager5.trackers.credentials import normalize_url

    with _LISTED_LOCK:
        listed = _LISTED.get((p["tracker"], normalize_url(p["url"])))
    project = listed[1].get(p["project_id"]) if listed else None
    thumbnail = getattr(listed[0], "thumbnail", None) if listed else None
    raw = thumbnail(project) if project is not None and thumbnail is not None else None
    return {"data": base64.b64encode(raw).decode("ascii") if raw else None}


@method(
    "tracker.link",
    "Link this project to a tracker project: a tracker.<name> annotation on the project "
    "with the server, project and publish settings (no credentials). The tracker project "
    "is looked up first, so a wrong id fails here.",
    (
        HANDLE,
        TRACKER,
        URL,
        Param("project_id", "string", description="The tracker project's id."),
        Param("push_on_publish", "boolean", required=False, default=True),
        Param(
            "publish_status",
            "string",
            required=False,
            default="",
            description="Status a publish moves the tracker task to; empty keeps it.",
        ),
        Param(
            "drives_structure",
            "boolean",
            required=False,
            default=False,
            description="The tracker owns the structure: subprojects, tasks and linked "
            "categories change there and arrive by sync; changing them here is refused.",
        ),
    ),
    result="{link: ProjectLink, record: Record}",
)
def _tracker_link(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    port = open_tracker(p["tracker"], p["url"])
    found = port.project(p["project_id"])
    status_name = pick_status(port, p["publish_status"])
    with project.lock:
        record = link_project(
            engine,
            p["tracker"],
            port.url,
            found.id,
            found.name,
            push_on_publish=p["push_on_publish"],
            publish_status=status_name,
            drives_structure=p["drives_structure"],
        )
        link = require_link(engine, p["tracker"])
    return {"link": link.to_dict(), "record": record_dict(record)}


@method(
    "tracker.unlink",
    "Unlink this project from a tracker (a null tracker.<name> annotation). Linked "
    "subprojects, tasks and categories keep their links, so linking again finds them.",
    (HANDLE, TRACKER),
    result="Record (the annotation)",
)
def _tracker_unlink(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any] | None:
    project, engine = _engine(api, p)
    with project.lock:
        return record_dict(unlink_project(engine, p["tracker"]))


@method(
    "tracker.statuses",
    "Task status names an artist may set on the linked tracker (for the publish status).",
    (HANDLE, TRACKER),
    result="{statuses: string[]}",
)
def _tracker_statuses(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        link = require_link(engine, p["tracker"])
    try:
        return {"statuses": open_tracker(link.tracker, link.url, reuse=True).statuses()}
    except TrackerUnavailable:
        # Offline: the statuses the last sync saw, so a publish can still pick one.
        last = last_sync(engine.store, link.tracker)
        cached = [str(s) for s in (last.extra.get("statuses") or [])] if last else []
        if not cached:
            raise
        return {"statuses": cached, "offline": True}


@method(
    "tracker.auto_sync",
    "The hub's automatic sync, on opening a project and on a schedule: asks the tracker "
    "whether anything changed since the last sync (its own event cursor) and syncs only "
    "then, on one machine at a time. Returns a state (not_linked, login, offline, busy, "
    "up_to_date, synced, failed) with what was written and the findings to review; never "
    "fails for the tracker's sake.",
    (
        HANDLE,
        Param("tracker", "string", required=False, nullable=True, default=None),
        Param("force", "boolean", required=False, default=False),
    ),
    result="AutoSyncStatus",
)
def _tracker_auto_sync(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    return auto_sync(engine, p["tracker"], force=p["force"], lock=project.lock).to_dict()


@method(
    "tracker.resolve_finding",
    "Act on a sync finding: hide (a record cancelled or deleted on the tracker: deleted "
    "here, reversibly, and stamped as hidden by sync) or restore (show it again).",
    (
        HANDLE,
        Param("tracker", "string", required=False, nullable=True, default=None),
        Param("record_id", "string"),
        Param("action", "string", enum=("hide", "restore")),
        Param("reason", "string", required=False, default="missing", enum=REASONS),
    ),
    result="{done: string}",
)
def _tracker_resolve_finding(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        name = linked_tracker(engine, p["tracker"])
        if p["action"] == "hide":
            hide(engine, name, p["record_id"], p["reason"])
        else:
            restore(engine, name, p["record_id"])
    return {"done": p["action"]}


@method(
    "tracker.sync",
    "Pull the linked tracker project into subprojects, tasks and categories (TM4's layout). "
    "With dry_run (the default) nothing is written: the result lists what would be created, "
    "linked or updated, and what was noticed and left alone (gone from the tracker, "
    "cancelled, deleted here...). Without it the changes are written and the result says "
    "what was applied and what failed. Nothing is ever deleted.",
    (HANDLE, TRACKER, Param("dry_run", "boolean", required=False, default=True)),
    result="SyncResult",
)
def _tracker_sync(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        link = require_link(engine, p["tracker"])
    port = open_tracker(link.tracker, link.url)
    snapshot = port.pull(link.project_id)
    sync = Sync(engine, port, link)
    people = None
    if not p["dry_run"]:
        with project.lock:
            emails = sync.people_emails()
        people = sync.lookup_people(emails)
    with project.lock:
        plan = sync.plan(snapshot)
        if p["dry_run"]:
            out = plan.to_dict()
            out.update(dry_run=True, applied=0, failed=[])
            return out
        return sync.apply(plan, people).to_dict()


@method(
    "tracker.push",
    "Post publish versions to their categories' tracker tasks: one (publish_version_id) or "
    "every pending one (null). A posted publish version is not posted again. Tracker "
    "failures come back as state pending, not as errors.",
    (
        HANDLE,
        TRACKER,
        Param("publish_version_id", "id", required=False, nullable=True),
        Param("dry_run", "boolean", required=False, default=False),
    ),
    result="{outcomes: PushOutcome[]}",
)
def _tracker_push(api: SidecarApi, p: dict[str, Any]) -> dict[str, Any]:
    project, engine = _engine(api, p)
    with project.lock:
        if p["publish_version_id"] is None:
            outcomes = push_pending(engine, p["tracker"], dry_run=p["dry_run"])
        else:
            outcomes = [
                push_publish_version(
                    engine, p["publish_version_id"], p["tracker"], dry_run=p["dry_run"]
                )
            ]
    return {"outcomes": [o.to_dict() for o in outcomes]}
