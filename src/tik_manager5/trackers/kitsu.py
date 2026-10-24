"""Kitsu (CGWire) over its REST API with ``urllib``: no gazu, no requests.

TM4 drives Kitsu through gazu (``management/kitsu/main.py``). The engine stays dependency
free, so this adapter calls the same routes gazu calls:

==========================================  ================================================
route                                       used for
==========================================  ================================================
``POST /api/auth/login``                    log in with login (email) and password
``GET  /api/auth/refresh-token``            a new access token from the refresh token
``GET  /api/auth/authenticated``            check a token, who am I
``GET  /api/data/projects``                 projects to link (with ``/data/project-status``)
``GET  /api/data/projects/<id>``            the linked project
``GET  /api/data/projects/<id>/asset-types``  asset types (TM4: subprojects under Assets)
``GET  /api/data/projects/<id>/assets``     assets (TM4: tasks)
``GET  /api/data/projects/<id>/episodes``   episodes (subprojects under Shots)
``GET  /api/data/projects/<id>/sequences``  sequences (subprojects)
``GET  /api/data/projects/<id>/shots``      shots (tasks)
``GET  /api/data/projects/<id>/task-types`` task types (category names)
``GET  /api/data/tasks?project_id=<id>``    tasks (categories)
``GET  /api/data/task-status``              status names and ids
``GET  /api/data/tasks/<id>``               a task's current status
``POST /api/actions/tasks/<id>/comment``    the publish comment (and status change)
``GET  /api/data/persons``                  who published (by email), to post as them
``POST .../comments/<id>/add-preview``      a preview revision on the publish comment
``POST /api/pictures/preview-files/<id>``   its movie or picture (multipart upload)
``PUT  /api/actions/preview-files/<id>/set-main-preview``  the entity's thumbnail
==========================================  ================================================

Every request sends ``Authorization: Bearer <token>``. A signed-in session (TM5-146) keeps
the access and refresh tokens, never the password (``session()``); an expired access token
is renewed once with the refresh token, and ``on_session`` hears the new one so it is
remembered. A login with a password is renewed once the same way.
"""

from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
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
    multipart,
    read_media,
)

__all__ = ["KitsuTracker", "METADATA_PAIRING"]

#: Kitsu's entity ``data`` keys -> TM4's metadata keys (TM4's ``metadata_pairing``).
METADATA_PAIRING = {"frame_in": "start_frame", "frame_out": "end_frame", "fps": "fps"}

DEFAULT_TIMEOUT = 15.0

#: How old (seconds) the kept persons list may be before an unknown email reads it again.
PERSONS_FRESH = 60.0

Opener = Callable[..., Any]


class _Refused(TrackerError):
    """Kitsu answered a request with a 4xx other than 401/403/404."""


class KitsuTracker:
    name = "kitsu"
    label = "Kitsu"

    def __init__(
        self,
        url: str,
        credentials: Credentials,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        opener: Opener | None = None,
    ):
        if not url or "://" not in url:
            raise TrackerError(
                f"{url!r} is not a Kitsu address; use e.g. https://kitsu.example.com"
            )
        self.url = normalize_url(url)
        self.api = self.url + "/api"
        self.credentials = credentials
        self.timeout = timeout
        self._open = opener or urllib.request.urlopen
        self._token = credentials.token or ""
        self._refresh = credentials.refresh_token or ""
        #: Called with ``session()`` whenever the tokens change (sign-in, renewal).
        self.on_session: Callable[[dict[str, str]], None] | None = None
        self._user: TrackerUser | None = None
        #: A remembered session was checked with the server once (``connect``); later
        #: requests still find out if it ends.
        self._verified = False
        self._status_rows: list[dict[str, Any]] | None = None
        self._status_names: dict[str, str] | None = None
        self._persons: dict[str, str] | None = None
        self._persons_at = 0.0

    # Transport ------------------------------------------------------------------------
    def _request(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        query: dict[str, str] | None = None,
        auth: bool = True,
        retry: bool = True,
        upload: tuple[bytes, str] | None = None,
        timeout: float | None = None,
        bearer: str | None = None,
    ) -> Any:
        """``upload`` is a prepared ``(body, content type)``, sent instead of ``body``;
        ``bearer`` a token sent instead of the session's (the refresh token)."""
        url = f"{self.api}/{path.lstrip('/')}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Accept": "application/json", "User-Agent": f"tik-manager5/{__version__}"}
        if upload is not None:
            data = upload[0]
            headers["Content-Type"] = upload[1]
        elif data is not None:
            headers["Content-Type"] = "application/json"
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        elif auth:
            if not self._token:
                self._login()
            headers["Authorization"] = f"Bearer {self._token}"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._open(request, timeout=timeout or self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = _error_text(exc)
            if exc.code in (401, 422) and auth and not bearer:
                if retry and (self._refresh or self.credentials.password):
                    # An expired access token: renew it once (refresh token, else login).
                    self._token = ""
                    if self._refresh:
                        self._renew_or_log_in()
                    return self._request(
                        method,
                        path,
                        body,
                        query=query,
                        retry=False,
                        upload=upload,
                        timeout=timeout,
                    )
                raise TrackerAuthError(
                    f"Kitsu at {self.url} refused the login ({detail}). Log in again."
                ) from None
            if exc.code in (401, 403):
                raise TrackerAuthError(f"Kitsu at {self.url} refused: {detail}") from None
            if exc.code == 404:
                raise TrackerNotFound(f"Kitsu has no {path} ({detail})") from None
            if exc.code >= 500:
                raise TrackerUnavailable(
                    f"Kitsu at {self.url} failed ({exc.code}: {detail}); try again later"
                ) from None
            raise _Refused(f"Kitsu refused {method} {path} ({exc.code}: {detail})") from None
        except (OSError, http.client.HTTPException) as exc:
            reason = getattr(exc, "reason", exc)
            raise TrackerUnavailable(
                f"Could not reach Kitsu at {self.url}: {reason}. Check the address and that "
                "the server is up."
            ) from None
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            raise TrackerError(
                f"{self.url} did not answer like a Kitsu server (not JSON). Is it the right "
                "address?"
            ) from None

    def _renew(self) -> None:
        """A new access token from the refresh token (Kitsu's ``auth/refresh-token``)."""
        try:
            answer = self._request("GET", "auth/refresh-token", bearer=self._refresh)
        except (TrackerAuthError, TrackerNotFound, _Refused):
            answer = None
        if not isinstance(answer, dict) or not answer.get("access_token"):
            self._refresh = ""
            raise TrackerAuthError(
                f"Your Kitsu session at {self.url} has ended. Sign in again (hub: Project "
                "Settings > Production tracker, or `tik tracker login`)."
            )
        self._token = str(answer["access_token"])
        if answer.get("refresh_token"):
            self._refresh = str(answer["refresh_token"])
        self._session_changed()

    def _renew_or_log_in(self) -> None:
        """Renew with the refresh token; when the session has ended and a password was
        typed in (or set in the environment), the next request logs in with it."""
        try:
            self._renew()
        except TrackerAuthError:
            if not self.credentials.password:
                raise

    def session(self) -> dict[str, str]:
        """What to remember instead of a password: the access and refresh tokens."""
        out = {"token": self._token, "refresh_token": self._refresh}
        return {k: v for k, v in out.items() if v}

    def _session_changed(self) -> None:
        if self.on_session is not None:
            self.on_session(self.session())

    def _login(self) -> None:
        creds = self.credentials
        if self._refresh and not self._token:
            self._renew_or_log_in()
            if self._token:
                return
        if creds.token:
            self._token = creds.token
            return
        if not creds.usable:
            raise TrackerAuthError(
                f"No Kitsu login for {self.url}. Log in from the hub (Project Settings > "
                "Production tracker), run `tik tracker login`, or set TIK_KITSU_LOGIN and "
                "TIK_KITSU_PASSWORD (or TIK_KITSU_TOKEN)."
            )
        try:
            answer = self._request(
                "POST",
                "auth/login",
                {"email": creds.login, "password": creds.password},
                auth=False,
            )
        except TrackerNotFound:
            raise TrackerError(
                f"{self.url} has no Kitsu login page; is it a Kitsu address?"
            ) from None
        except (TrackerAuthError, _Refused):
            raise TrackerAuthError(
                f"Kitsu at {self.url} refused the login for {creds.login}: wrong login or password?"
            ) from None
        if not isinstance(answer, dict) or not answer.get("access_token"):
            raise TrackerAuthError(
                f"Kitsu at {self.url} refused the login for {creds.login}: wrong login or password?"
            )
        self._token = str(answer["access_token"])
        self._refresh = str(answer.get("refresh_token") or "")
        user = answer.get("user")
        if isinstance(user, dict):
            self._user = _user(user)
        self._session_changed()

    def _get_list(self, path: str, **query: str) -> list[dict[str, Any]]:
        found = self._request("GET", path, query=query or None)
        if not isinstance(found, list):
            raise TrackerError(f"Kitsu answered {path} with something that is not a list")
        return [item for item in found if isinstance(item, dict)]

    # The port ---------------------------------------------------------------------------
    def connect(self) -> TrackerUser:
        resumed = bool(self.credentials.token or self.credentials.refresh_token)
        if not self._token or (self.credentials.token and self._token == self.credentials.token):
            self._login()
        if self._user is None or (resumed and not self._verified):
            answer = self._request("GET", "auth/authenticated")
            user = answer.get("user") if isinstance(answer, dict) else None
            if not isinstance(answer, dict) or not answer.get("authenticated") or not user:
                raise TrackerAuthError(f"Kitsu at {self.url} did not accept the token")
            self._user = _user(user)
            self._verified = True
        return self._user

    def entity_url(
        self, project_id: str, entity: str, entity_id: str, parent_entity: str = ""
    ) -> str:
        """The entity's page in Kitsu, built from its link (TM5-146): no sign-in, no call.
        A task opens under its asset's or shot's list (``parent_entity``)."""
        base = f"{self.url}/productions/{project_id}"
        if entity in ("root", "project", "") or not entity_id:
            return base
        if entity == "task":
            side = "shots" if parent_entity in ("shot", "sequence", "episode") else "assets"
            return f"{base}/{side}/tasks/{entity_id}"
        if entity == "asset_type":
            return f"{base}/assets"
        plural = {"asset": "assets", "shot": "shots", "sequence": "sequences"}
        return f"{base}/{plural.get(entity, entity + 's')}/{entity_id}"

    def projects(self) -> list[TrackerProject]:
        statuses = {
            s.get("id"): str(s.get("name") or "") for s in self._get_list("data/project-status")
        }
        found = [
            _project(p, statuses.get(p.get("project_status_id"), ""))
            for p in self._get_list("data/projects")
            if p.get("id")
        ]
        return sorted(found, key=lambda p: (p.name.casefold(), p.id))

    def change_cursor(self, project_id: str) -> str | None:
        """Where the project's event log stands (its newest event), to tell whether a sync
        has anything to pull. None when this Kitsu does not say."""
        try:
            events = self._request(
                "GET", "data/events/last", query={"project_id": project_id, "limit": "1"}
            )
        except (TrackerNotFound, _Refused):
            return None
        if not isinstance(events, list) or not events or not isinstance(events[0], dict):
            return ""  # no event yet: an empty cursor still compares
        newest = events[0]
        return f"{newest.get('created_at') or ''}/{newest.get('id') or ''}"

    def thumbnail(self, project: TrackerProject) -> bytes | None:
        """The project's picture (its Kitsu avatar), or None."""
        if not project.thumbnail_url:
            return None
        if not self._token:
            try:
                self._login()
            except TrackerError:
                return None
        headers = {"Authorization": f"Bearer {self._token}", "User-Agent": "tik-manager5"}
        url = f"{self.api}/{project.thumbnail_url}"
        return fetch_image(self._open, url, headers, self.timeout)

    def project(self, project_id: str) -> TrackerProject:
        found = self._request("GET", f"data/projects/{_part(project_id)}")
        if not isinstance(found, dict) or not found.get("id"):
            raise TrackerNotFound(f"Kitsu has no project {project_id}")
        return _project(found, "")

    def pull(self, project_id: str) -> TrackerSnapshot:
        project = self.project(project_id)
        pid = _part(project.id)
        entities: list[TrackerEntity] = []
        types = self._get_list(f"data/projects/{pid}/asset-types")
        for asset_type in types:
            entities.append(TrackerEntity(str(asset_type["id"]), "asset_type", _name(asset_type)))
        for asset in self._get_list(f"data/projects/{pid}/assets"):
            entities.append(_entity(asset, "asset", asset.get("entity_type_id")))
        for episode in self._get_list(f"data/projects/{pid}/episodes"):
            entities.append(_entity(episode, "episode", None))
        for sequence in self._get_list(f"data/projects/{pid}/sequences"):
            entities.append(_entity(sequence, "sequence", sequence.get("parent_id")))
        for shot in self._get_list(f"data/projects/{pid}/shots"):
            entities.append(_entity(shot, "shot", shot.get("parent_id")))
        task_types = {
            t.get("id"): t for t in self._get_list(f"data/projects/{pid}/task-types") if t.get("id")
        }
        statuses = self._statuses_by_id()
        tasks = []
        for task in self._get_list("data/tasks", project_id=project.id):
            task_type = task_types.get(task.get("task_type_id")) or {}
            name = str(
                task_type.get("name") or task.get("task_type_name") or task.get("name") or ""
            )
            if not task.get("id") or not task.get("entity_id") or not name:
                continue
            tasks.append(
                TrackerTask(
                    str(task["id"]),
                    str(task["entity_id"]),
                    name,
                    statuses.get(task.get("task_status_id"), ""),
                    _int(task_type.get("priority")),
                )
            )
        tasks.sort(key=lambda t: (t.entity_id, t.order, t.name.casefold(), t.id))
        return TrackerSnapshot(project, tuple(entities), tuple(tasks))

    def _task_statuses(self, refresh: bool = False) -> list[dict[str, Any]]:
        """``data/task-status``, read once per adapter (and again on ``refresh``)."""
        if refresh or self._status_rows is None:
            self._status_rows = self._get_list("data/task-status")
            self._status_names = None
        return self._status_rows

    def _find_status(self, wanted: str, key: str, artist: bool) -> str | None:
        """``key`` of the status whose name or short name is ``wanted``. A miss on the
        statuses read earlier reads them again, in case Kitsu has a new one."""
        cached = self._status_rows is not None
        for refresh in (False, True) if cached else (False,):
            for status in self._task_statuses(refresh):
                names = {
                    str(status.get("name") or "").casefold(),
                    str(status.get("short_name") or "").casefold(),
                }
                if wanted not in names or not status.get(key):
                    continue
                if not artist or status.get("is_artist_allowed", True):
                    return str(status[key])
        return None

    def _statuses_by_id(self) -> dict[str, str]:
        rows = self._task_statuses()
        if self._status_names is None:
            self._status_names = {
                str(s["id"]): str(s.get("name") or s.get("short_name") or "")
                for s in rows
                if s.get("id")
            }
        return self._status_names

    def statuses(self) -> list[str]:
        """Status names an artist may set, as TM4's Kitsu publish dialog offers them.
        Always read afresh (a reused adapter lives for minutes, TM5-146)."""
        found = self._task_statuses(refresh=True)
        return [
            str(s.get("name")) for s in found if s.get("name") and s.get("is_artist_allowed", True)
        ]

    def resolve_status(self, text: str) -> str | None:
        """The name of the artist status whose name or short name is ``text``."""
        return self._find_status(text.strip().casefold(), "name", artist=True)

    def _status_id(self, name: str) -> str:
        found = self._find_status(name.strip().casefold(), "id", artist=False)
        if found is None:
            raise TrackerError(f"Kitsu has no task status {name!r}")
        return found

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
        """A comment on the task (Kitsu has no version to make for it): ``work`` and
        ``version`` are already in ``text``. Posted as the Kitsu person with
        ``author_email`` when there is one (Kitsu lets a manager or a bot comment for
        someone), else as the logged-in user."""
        task = self._request("GET", f"data/tasks/{_part(task_id)}")
        if not isinstance(task, dict) or not task.get("id"):
            raise TrackerNotFound(f"Kitsu has no task {task_id}")
        status_id = self._status_id(status) if status else str(task.get("task_status_id") or "")
        values = {"task_status_id": status_id, "comment": text}
        person_id = self.person_id(author_email)
        me = self.connect()
        if person_id and person_id != me.id:
            values["person_id"] = person_id
        comment = self._request("POST", f"actions/tasks/{_part(task_id)}/comment", values)
        if not isinstance(comment, dict) or not comment.get("id"):
            raise TrackerError("Kitsu did not return the new comment")
        status_name = self._statuses_by_id().get(status_id, status or "")
        return PostedComment(str(comment["id"]), task_id, status_name)

    def person_id(self, email: str) -> str:
        """The Kitsu person with this email, or "". ``data/persons`` is read once and
        kept; an email not in it reads it again when it is ``PERSONS_FRESH`` seconds old."""
        wanted = email.strip().casefold()
        if not wanted:
            return ""
        try:
            persons = self._persons_by_email()
            if wanted not in persons and time.monotonic() - self._persons_at >= PERSONS_FRESH:
                persons = self._persons_by_email(refresh=True)
        except (TrackerNotFound, _Refused):
            return ""
        return persons.get(wanted, "")

    def _persons_by_email(self, refresh: bool = False) -> dict[str, str]:
        if self._persons is None or refresh:
            found: dict[str, str] = {}
            for person in self._get_list("data/persons"):
                key = str(person.get("email") or "").strip().casefold()
                if key and person.get("id"):
                    found.setdefault(key, str(person["id"]))
            self._persons, self._persons_at = found, time.monotonic()
        return self._persons

    def attach_media(
        self,
        posted: PostedComment,
        *,
        thumbnail=None,
        movie=None,
        revision: int | None = None,
    ) -> list[str]:
        """A preview revision on the publish comment: the movie when there is one, else the
        thumbnail. It becomes the entity's main preview (Kitsu's thumbnail)."""
        media = read_media(movie)
        kind = "movie"
        if media is None or not media[0].lower().endswith(MOVIE_SUFFIXES):
            media, kind = read_media(thumbnail), "thumbnail"
        if media is None:
            return []
        body: dict[str, Any] = {}
        if isinstance(revision, int):
            body["revision"] = revision
        preview = self._request(
            "POST",
            f"actions/tasks/{_part(posted.task_id)}/comments/{_part(posted.id)}/add-preview",
            body,
        )
        if not isinstance(preview, dict) or not preview.get("id"):
            raise TrackerError("Kitsu did not return the new preview")
        preview_id = _part(str(preview["id"]))
        self._request(
            "POST",
            f"pictures/preview-files/{preview_id}",
            upload=multipart("file", *media),
            timeout=max(self.timeout, 300.0),
        )
        self._request("PUT", f"actions/preview-files/{preview_id}/set-main-preview", {})
        return [kind] if kind == "thumbnail" else ["movie", "thumbnail"]


def _error_text(exc: urllib.error.HTTPError) -> str:
    try:
        body = json.loads(exc.read().decode("utf-8"))
    except (ValueError, OSError, UnicodeDecodeError, http.client.HTTPException):
        body = None
    if isinstance(body, dict):
        message = body.get("message") or body.get("error")
        if isinstance(message, str) and message:
            return message
    return f"HTTP {exc.code}"


def _part(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")


def _name(item: dict[str, Any]) -> str:
    return str(item.get("name") or "").strip()


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _user(item: dict[str, Any]) -> TrackerUser:
    name = (
        item.get("full_name")
        or " ".join(str(item.get(k) or "") for k in ("first_name", "last_name")).strip()
    )
    return TrackerUser(
        str(item.get("id") or ""),
        str(name or item.get("email") or ""),
        str(item.get("email") or ""),
    )


def _metadata(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    out = {}
    for key, tm4_key in METADATA_PAIRING.items():
        value = data.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        out[tm4_key] = value
    return out


def _entity(item: dict[str, Any], entity: str, parent_id: Any) -> TrackerEntity:
    return TrackerEntity(
        str(item["id"]),
        entity,
        _name(item),
        str(parent_id) if parent_id else None,
        bool(item.get("canceled")),
        _metadata(item.get("data")),
    )


def _project(item: dict[str, Any], status: str) -> TrackerProject:
    """A Kitsu project: its dates, and its avatar as the thumbnail when it has one."""
    pid = str(item["id"])
    return TrackerProject(
        pid,
        str(item.get("name") or ""),
        status,
        iso_date(item.get("start_date")),
        iso_date(item.get("end_date")),
        f"pictures/thumbnails/projects/{_part(pid)}.png" if item.get("has_avatar") else "",
        {k: str(item[k]) for k in ("fps", "resolution") if item.get(k) not in (None, "")},
    )
