"""ftrack over its JSON API with ``urllib``: no ftrack_api, no requests.

ftrack has one route, ``POST <server>/api``, taking a JSON list of operations and answering
a list of results. Every request carries the ``ftrack-user`` and ``ftrack-api-key`` headers
(an API key from the user's ftrack settings, or a studio's API key with any user name).
This adapter sends only these operations:

================================================  ===========================================
operation                                         used for
================================================  ===========================================
``query  User where username is <login>``         log in (who am I)
``query  Project``                                projects to link (``full_name``, ``status``)
``query  Episode / Sequence / Shot``              subprojects (episodes, sequences) and tasks
                                                  (shots), ``custom_attributes`` for frames
``query  AssetBuild`` (``type.name``)             tasks under a subproject per asset type
``query  Task`` (``type.name``, ``status.name``)  categories, named after the task type
``query  Status``                                 status names for the publish status
``query  AssetType`` / ``Asset``                  where a publish's version goes
``create Asset``, ``create AssetVersion``,        the publish: an asset named after the work
``create Note``, ``update Task (status_id)``      under the task's parent, a version on the
                                                  task with the comment, a note on the task,
                                                  and the task's status; one batch
``query  User where email is <email>``            who published, to post as them
``create FileComponent``, ``get_upload_metadata`` the thumbnail and preview movie: a
then PUT to the URL it gives, ``create             component on the version, uploaded to the
ComponentLocation``, ``update AssetVersion``      ftrack server location; the thumbnail
                                                  becomes the version's ``thumbnail_id``
================================================  ===========================================

Queries page with ``offset``/``limit`` and the result's ``metadata.next.offset``. Ids are
ftrack's own UUIDs. ftrack reports failures as an ``exception`` object (``content`` is
the message), with or without an HTTP error status.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from typing import Any

from tik_manager5 import __version__
from tik_manager5.trackers.credentials import Credentials, normalize_url
from tik_manager5.trackers.port import (
    MOVIE_SUFFIXES,
    PostedComment,
    TrackerAuthError,
    TrackerEntity,
    TrackerError,
    TrackerNotFound,
    TrackerProject,
    TrackerSnapshot,
    TrackerTask,
    TrackerUnavailable,
    TrackerUser,
    fetch_image,
    iso_date,
    read_media,
)

__all__ = ["FtrackTracker", "METADATA_PAIRING", "CANCELED_STATUSES"]

#: ftrack's default shot and sequence custom attributes -> TM4's metadata keys.
METADATA_PAIRING = {"fstart": "start_frame", "fend": "end_frame", "fps": "fps"}

#: Status names that mean "not made any more" (TM4 and Kitsu: cancelled).
CANCELED_STATUSES = {"omitted", "omit", "cancelled", "canceled"}

#: ftrack's built-in server location (``ftrack.server``), where uploads go.
SERVER_LOCATION = "3a372bde-05bc-11e4-8908-20c9d081909b"

#: The asset type a publish's version goes under when the server has it.
PUBLISH_ASSET_TYPE = "upload"

DEFAULT_TIMEOUT = 15.0
PAGE_SIZE = 500

Opener = Callable[..., Any]


class FtrackTracker:
    name = "ftrack"
    label = "ftrack"

    def __init__(
        self,
        url: str,
        credentials: Credentials,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        opener: Opener | None = None,
        page_size: int = PAGE_SIZE,
    ):
        if not url or "://" not in url:
            raise TrackerError(
                f"{url!r} is not an ftrack address; use e.g. https://mystudio.ftrackapp.com"
            )
        self.url = normalize_url(url)
        self.api = self.url + "/api"
        self.credentials = credentials
        self.timeout = timeout
        self.page_size = page_size
        self._open = opener or urllib.request.urlopen
        self._user: TrackerUser | None = None

    # Transport ------------------------------------------------------------------------
    def _key(self) -> tuple[str, str]:
        creds = self.credentials
        key = creds.token or creds.password  # an API key typed where a password goes
        if not creds.login or not key:
            raise TrackerAuthError(
                f"No ftrack login for {self.url}. Log in from the hub (Project Settings > "
                "Production tracker) with your ftrack user name and API key, run "
                "`tik tracker login --tracker ftrack`, or set TIK_FTRACK_API_USER and "
                "TIK_FTRACK_API_KEY."
            )
        return creds.login, key

    def _call(self, operations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        user, key = self._key()
        data = json.dumps(operations).encode("utf-8")
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": f"tik-manager5/{__version__}",
            "ftrack-user": user,
            "ftrack-api-key": key,
        }
        request = urllib.request.Request(self.api, data=data, headers=headers, method="POST")
        status = 200
        try:
            with self._open(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            status = exc.code
            try:
                raw = exc.read()
            except (OSError, http.client.HTTPException):  # a body cut off mid-read
                raw = b""
            if exc.code >= 500:
                raise TrackerUnavailable(
                    f"ftrack at {self.url} failed "
                    f"({exc.code}: {_exception_text(raw) or 'HTTP error'}); try again later"
                ) from None
            if exc.code == 404 and not _exception_text(raw):
                raise TrackerError(
                    f"{self.url} has no ftrack API; is it an ftrack address?"
                ) from None
        except (OSError, http.client.HTTPException) as exc:
            reason = getattr(exc, "reason", exc)
            raise TrackerUnavailable(
                f"Could not reach ftrack at {self.url}: {reason}. Check the address and that "
                "the server is up."
            ) from None
        try:
            answer = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise TrackerError(
                f"{self.url} did not answer like an ftrack server (not JSON). Is it the right "
                "address?"
            ) from None
        if isinstance(answer, dict) and "exception" in answer:
            exception = str(answer.get("exception") or "")
            content = str(answer.get("content") or exception)
            if status in (401, 403) or _is_auth(exception, content):
                raise TrackerAuthError(
                    f"ftrack at {self.url} refused the API key for {user}: wrong user name or "
                    f"API key? ({content})"
                )
            raise TrackerError(f"ftrack refused: {content}")
        if status in (401, 403):
            raise TrackerAuthError(f"ftrack at {self.url} refused the API key for {user}")
        if status >= 400:
            raise TrackerError(f"ftrack refused the request (HTTP {status})")
        if not isinstance(answer, list) or len(answer) != len(operations):
            raise TrackerError(f"{self.url} did not answer like an ftrack server")
        return [item if isinstance(item, dict) else {} for item in answer]

    def _query(self, expression: str) -> list[dict[str, Any]]:
        """Every row of a query, page by page."""
        out: list[dict[str, Any]] = []
        offset: int | None = 0
        while offset is not None:
            (result,) = self._call(
                [
                    {
                        "action": "query",
                        "expression": f"{expression} offset {offset} limit {self.page_size}",
                    }
                ]
            )
            rows = result.get("data")
            if not isinstance(rows, list):
                raise TrackerError("ftrack answered a query with something that is not a list")
            out.extend(r for r in rows if isinstance(r, dict) and r.get("id"))
            following = (result.get("metadata") or {}).get("next") or {}
            nxt = following.get("offset") if isinstance(following, dict) else None
            offset = int(nxt) if isinstance(nxt, int) and nxt > offset else None
        return out

    # The port ---------------------------------------------------------------------------
    def connect(self) -> TrackerUser:
        if self._user is None:
            login, _key = self._key()
            found = self._query(
                "select id, username, first_name, last_name, email from User "
                f"where username is {_quote(login)}"
            )
            if not found:
                raise TrackerAuthError(f"ftrack at {self.url} has no user {login!r}")
            item = found[0]
            name = " ".join(str(item.get(k) or "") for k in ("first_name", "last_name")).strip()
            self._user = TrackerUser(
                str(item["id"]),
                name or str(item.get("username") or login),
                str(item.get("username") or login),
            )
        return self._user

    def session(self) -> dict[str, str]:
        """What to remember: the API key (whose user is the login), never a password."""
        return {"token": self.credentials.token} if self.credentials.token else {}

    def entity_url(
        self, project_id: str, entity: str, entity_id: str, parent_entity: str = ""
    ) -> str:
        """The entity in ftrack's web app, built from its link (TM5-146)."""
        base = f"{self.url}/#itemId=projects&entityType=show&entityId={project_id}"
        if entity in ("root", "project", "asset_type", "") or not entity_id:
            return base
        kind = "assetversion" if entity == "version" else "task"
        return f"{base}&slideEntityType={kind}&slideEntityId={entity_id}"

    def projects(self) -> list[TrackerProject]:
        found = [
            _project(p)
            for p in self._query(
                "select id, name, full_name, status, start_date, end_date, thumbnail_id "
                "from Project"
            )
        ]
        return sorted(found, key=lambda p: (p.name.casefold(), p.id))

    def thumbnail(self, project: TrackerProject) -> bytes | None:
        """The project's thumbnail component, fetched with the API key."""
        if not project.thumbnail_url:
            return None
        try:
            user, key = self._key()
        except TrackerError:
            return None
        headers = {"ftrack-user": user, "ftrack-api-key": key, "User-Agent": "tik-manager5"}
        url = f"{self.url}/{project.thumbnail_url}"
        return fetch_image(self._open, url, headers, self.timeout)

    def project(self, project_id: str) -> TrackerProject:
        found = self._query(
            f"select id, name, full_name, status from Project where id is {_quote(project_id)}"
        )
        if not found:
            raise TrackerNotFound(f"ftrack has no project {project_id}")
        return _project(found[0])

    def pull(self, project_id: str) -> TrackerSnapshot:
        project = self.project(project_id)
        where = f"where project_id is {_quote(project.id)}"
        common = "id, name, parent_id, status.name"
        entities: list[TrackerEntity] = []
        builds = self._query(f"select {common}, type.id, type.name from AssetBuild {where}")
        types: dict[str, str] = {}
        for build in builds:
            kind = build.get("type") or {}
            if kind.get("id"):
                types[str(kind["id"])] = str(kind.get("name") or "")
        for type_id, type_name in types.items():
            entities.append(TrackerEntity(type_id, "asset_type", type_name))
        for build in builds:
            kind = build.get("type") or {}
            entities.append(_entity(build, "asset", kind.get("id")))
        for episode in self._query(f"select {common} from Episode {where}"):
            entities.append(_entity(episode, "episode", None))
        for sequence in self._query(f"select {common}, custom_attributes from Sequence {where}"):
            entities.append(_entity(sequence, "sequence", sequence.get("parent_id")))
        for shot in self._query(f"select {common}, custom_attributes from Shot {where}"):
            entities.append(_entity(shot, "shot", shot.get("parent_id")))
        tasks = []
        for task in self._query(
            f"select id, name, parent_id, type.name, type.sort, status.name from Task {where}"
        ):
            kind = task.get("type") or {}
            name = str(kind.get("name") or task.get("name") or "").strip()
            if not task.get("parent_id") or not name:
                continue
            tasks.append(
                TrackerTask(
                    str(task["id"]),
                    str(task["parent_id"]),
                    name,
                    str((task.get("status") or {}).get("name") or ""),
                    _int(kind.get("sort")),
                )
            )
        tasks.sort(key=lambda t: (t.entity_id, t.order, t.name.casefold(), t.id))
        return TrackerSnapshot(project, tuple(entities), tuple(tasks))

    def _statuses(self) -> list[dict[str, Any]]:
        found = self._query("select id, name, sort from Status")
        return sorted(found, key=lambda s: (_int(s.get("sort")), str(s.get("name") or "")))

    def statuses(self) -> list[str]:
        return [str(s["name"]) for s in self._statuses() if s.get("name")]

    def resolve_status(self, text: str) -> str | None:
        wanted = text.strip().casefold()
        return next((s for s in self.statuses() if s.casefold() == wanted), None)

    def post_publish(
        self,
        task_id: str,
        text: str,
        status: str | None = None,
        *,
        work: str = "",
        version: int | None = None,
        author_email: str = "",
    ) -> PostedComment:
        """An AssetVersion on the task (under an asset named after the work, beside the
        task) with the comment, a Note on the task, and the task's status when given."""
        found = self._query(
            "select id, name, parent_id, status_id, status.name from Task "
            f"where id is {_quote(task_id)}"
        )
        if not found:
            raise TrackerNotFound(f"ftrack has no task {task_id}")
        task = found[0]
        user = self.connect()
        author = self._user_id(author_email) or user.id
        status_id = ""
        status_name = str((task.get("status") or {}).get("name") or "")
        if status:
            wanted = status.strip().casefold()
            match = next(
                (s for s in self._statuses() if str(s.get("name") or "").casefold() == wanted),
                None,
            )
            if match is None:
                raise TrackerError(f"ftrack has no status {status!r}")
            status_id, status_name = str(match["id"]), str(match["name"])
        context = str(task.get("parent_id") or "")
        asset_name = work or str(task.get("name") or "publish")
        operations: list[dict[str, Any]] = []
        assets = self._query(
            f"select id from Asset where name is {_quote(asset_name)} "
            f"and context_id is {_quote(context)}"
        )
        if assets:
            asset_id = str(assets[0]["id"])
        else:
            asset_id = str(uuid.uuid4())
            operations.append(
                {
                    "action": "create",
                    "entity_type": "Asset",
                    "entity_data": {
                        "id": asset_id,
                        "name": asset_name,
                        "context_id": context,
                        "type_id": self._asset_type(),
                    },
                }
            )
        version_id, note_id = str(uuid.uuid4()), str(uuid.uuid4())
        operations.append(
            {
                "action": "create",
                "entity_type": "AssetVersion",
                "entity_data": {
                    "id": version_id,
                    "asset_id": asset_id,
                    "task_id": str(task["id"]),
                    "comment": text,
                    "user_id": author,
                },
            }
        )
        operations.append(
            {
                "action": "create",
                "entity_type": "Note",
                "entity_data": {
                    "id": note_id,
                    "content": text,
                    "parent_id": str(task["id"]),
                    "parent_type": "Task",
                    "user_id": author,
                },
            }
        )
        if status_id:
            operations.append(
                {
                    "action": "update",
                    "entity_type": "Task",
                    "entity_key": [str(task["id"])],
                    "entity_data": {"status_id": status_id},
                }
            )
        results = self._call(operations)
        created = {
            str((r.get("data") or {}).get("__entity_type__") or ""): r.get("data") or {}
            for r in results
        }
        note = created.get("Note") or {}
        made = created.get("AssetVersion") or {}
        return PostedComment(
            str(note.get("id") or note_id),
            task_id,
            status_name,
            str(made.get("id") or version_id),
        )

    def person_id(self, email: str) -> str:
        """The ftrack user with this email, or ""."""
        return self._user_id(email)

    def _user_id(self, email: str) -> str:
        """The ftrack user with this email, or ""."""
        if not email.strip():
            return ""
        found = self._query(f"select id from User where email is {_quote(email.strip())}")
        return str(found[0]["id"]) if found else ""

    def attach_media(
        self,
        posted: PostedComment,
        *,
        thumbnail=None,
        movie=None,
        revision: int | None = None,
    ) -> list[str]:
        """The thumbnail and movie as components of the version, in the ftrack server
        location; the thumbnail becomes the version's thumbnail."""
        if not posted.version_id:
            return []
        done = []
        picture = read_media(thumbnail)
        if picture is not None:
            component = self._upload(posted.version_id, "thumbnail", *picture)
            self._call(
                [
                    {
                        "action": "update",
                        "entity_type": "AssetVersion",
                        "entity_key": [posted.version_id],
                        "entity_data": {"thumbnail_id": component},
                    }
                ]
            )
            done.append("thumbnail")
        clip = read_media(movie)
        if clip is not None and clip[0].lower().endswith(MOVIE_SUFFIXES):
            name = "ftrackreview-mp4" if clip[0].lower().endswith(".mp4") else "movie"
            self._upload(posted.version_id, name, *clip)
            done.append("movie")
        return done

    def _upload(self, version_id: str, name: str, filename: str, data: bytes) -> str:
        """A FileComponent on the version, its bytes PUT where ftrack says, and its place
        in the server location. Returns the component's id."""
        component = str(uuid.uuid4())
        suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        _made, where = self._call(
            [
                {
                    "action": "create",
                    "entity_type": "FileComponent",
                    "entity_data": {
                        "id": component,
                        "name": name,
                        "file_type": suffix,
                        "size": len(data),
                        "version_id": version_id,
                    },
                },
                {
                    "action": "get_upload_metadata",
                    "component_id": component,
                    "file_name": filename,
                    "file_size": len(data),
                },
            ]
        )
        url = where.get("url")
        if not isinstance(url, str) or not url:
            raise TrackerError(f"ftrack did not say where to upload {filename}")
        headers = {str(k): str(v) for k, v in (where.get("headers") or {}).items()}
        request = urllib.request.Request(url, data=data, headers=headers, method="PUT")
        try:
            with self._open(request, timeout=max(self.timeout, 300.0)) as response:
                response.read()
        except urllib.error.HTTPError as exc:
            raise TrackerError(f"ftrack's storage refused {filename} (HTTP {exc.code})") from None
        except (OSError, http.client.HTTPException) as exc:
            reason = getattr(exc, "reason", exc)
            raise TrackerUnavailable(f"Could not upload {filename} to ftrack: {reason}") from None
        self._call(
            [
                {
                    "action": "create",
                    "entity_type": "ComponentLocation",
                    "entity_data": {
                        "id": str(uuid.uuid4()),
                        "component_id": component,
                        "location_id": SERVER_LOCATION,
                        "resource_identifier": component,
                    },
                }
            ]
        )
        return component

    def _asset_type(self) -> str:
        found = self._query("select id, short, name from AssetType")
        if not found:
            raise TrackerError("ftrack has no asset types to file a published version under")
        upload = next(
            (t for t in found if str(t.get("short") or "").casefold() == PUBLISH_ASSET_TYPE), None
        )
        return str((upload or found[0])["id"])


def _quote(value: str) -> str:
    """A string literal for an ftrack query expression."""
    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def _is_auth(exception: str, content: str) -> bool:
    text = f"{exception} {content}".casefold()
    return any(w in text for w in ("credential", "api key", "authentication", "not authorized"))


def _exception_text(raw: bytes) -> str:
    try:
        body = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return ""
    if isinstance(body, dict):
        return str(body.get("content") or body.get("message") or body.get("exception") or "")
    return ""


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _project(item: dict[str, Any]) -> TrackerProject:
    state = str(item.get("status") or "")
    shown = {"active": "Open", "hidden": "Closed"}.get(state.casefold(), state.capitalize())
    thumbnail = str(item.get("thumbnail_id") or "")
    return TrackerProject(
        str(item["id"]),
        str(item.get("full_name") or item.get("name") or "").strip(),
        shown,
        iso_date(_date_value(item.get("start_date"))),
        iso_date(_date_value(item.get("end_date"))),
        f"component/thumbnail?id={thumbnail}&size=300" if thumbnail else "",
    )


def _date_value(value: Any) -> Any:
    """ftrack sends dates as ``{"__type__": "datetime", "value": "..."}``."""
    return value.get("value") if isinstance(value, dict) else value


def _metadata(attributes: Any) -> dict[str, Any]:
    """ftrack's custom attributes (a list of ``{key, value}``, or a mapping) as TM4's keys."""
    pairs: dict[str, Any] = {}
    if isinstance(attributes, dict):
        pairs = dict(attributes)
    elif isinstance(attributes, list):
        for item in attributes:
            if isinstance(item, dict) and item.get("key"):
                pairs[str(item["key"])] = item.get("value")
    out = {}
    for key, tm4_key in METADATA_PAIRING.items():
        value = pairs.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        if isinstance(value, float) and value.is_integer() and tm4_key != "fps":
            value = int(value)
        out[tm4_key] = value
    return out


def _entity(item: dict[str, Any], entity: str, parent_id: Any) -> TrackerEntity:
    status = str((item.get("status") or {}).get("name") or "")
    return TrackerEntity(
        str(item["id"]),
        entity,
        str(item.get("name") or "").strip(),
        str(parent_id) if parent_id else None,
        status.casefold() in CANCELED_STATUSES,
        _metadata(item.get("custom_attributes")),
    )
