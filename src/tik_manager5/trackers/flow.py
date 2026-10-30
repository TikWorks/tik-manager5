"""Flow Production Tracking (formerly ShotGrid) over its REST API with ``urllib``: no
shotgun_api3, no requests.

TM4 drives ShotGrid through shotgun_api3 (``management/shotgrid/main.py``). The engine stays
dependency free, so this adapter calls the REST API (``<site>/api/v1``) for the same reads
and writes:

=====================================================  =======================================
route                                                  used for
=====================================================  =======================================
``POST /api/v1/auth/access_token``                     an OAuth token: ``client_credentials``
                                                       (script name + key, TM4's "Script"
                                                       login) or ``password`` (TM4's "User")
``POST /api/v1/entity/human_users/_search``            who logged in (password logins)
``POST /api/v1/entity/projects/_search``               projects to link (no templates)
``GET  /api/v1/entity/projects/<id>``                  the linked project
``POST /api/v1/entity/episodes/_search``               episodes, when the site has them
``POST /api/v1/entity/sequences/_search``              sequences (``episode``)
``POST /api/v1/entity/shots/_search``                  shots (``sg_sequence``, cut in/out)
``POST /api/v1/entity/assets/_search``                 assets (``sg_asset_type``)
``POST /api/v1/entity/steps/_search``                  pipeline steps' order
``POST /api/v1/entity/tasks/_search``                  tasks (``content``, ``step``, ``entity``)
``GET  /api/v1/schema/tasks/fields/sg_status_list``    task statuses (codes and names)
``GET  /api/v1/entity/tasks/<id>``                     the task a publish posts to
``POST /api/v1/entity/versions``                       the publish: a Version on the task
``POST /api/v1/entity/notes``                          the publish comment, on the task
``PUT  /api/v1/entity/tasks/<id>``                     the task's new ``sg_status_list``
``POST /api/v1/entity/human_users/_search`` (email)    who published, to post as them
``GET  .../versions/<id>/<field>/_upload``             where to upload the thumbnail
                                                       (``image``) or movie
                                                       (``sg_uploaded_movie``); then PUT the
                                                       file there and POST the completion
=====================================================  =======================================

Searches send array filters (``application/vnd+shotgun.api3_array+json``) and page with
``page.number``/``page.size``. Flow ids are numbers unique per entity type, so this adapter
names everything ``<Type>:<id>`` (``Shot:1234``, ``Task:5678``; asset types, which are a
list field, ``AssetType:<name>``). A project keeps its bare number. A token that expires
mid-session is renewed once.
"""

from __future__ import annotations

import http.client
import json
import mimetypes
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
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

__all__ = [
    "FlowTracker",
    "METADATA_PAIRING",
    "CANCELED_STATUSES",
    "WebLogin",
    "web_login_poll",
    "web_login_start",
]

#: Flow's shot fields -> TM4's metadata keys (TM4's ``metadata_pairing`` for frames).
METADATA_PAIRING = {"sg_cut_in": "start_frame", "sg_cut_out": "end_frame"}

#: ``sg_status_list`` codes that mean "not made any more" (Flow's default: omit).
CANCELED_STATUSES = {"omt"}

ARRAY_FILTERS = "application/vnd+shotgun.api3_array+json"
DEFAULT_TIMEOUT = 15.0
PAGE_SIZE = 500

Opener = Callable[..., Any]


class _Refused(TrackerError):
    """Flow answered a request with a 4xx other than 401/403/404."""


class FlowTracker:
    name = "flow"
    label = "Flow"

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
                f"{url!r} is not a Flow Production Tracking address; use e.g. "
                "https://mystudio.shotgrid.autodesk.com"
            )
        self.url = normalize_url(url)
        self.api = self.url + "/api/v1"
        self.credentials = credentials
        self.timeout = timeout
        self.page_size = page_size
        self._open = opener or urllib.request.urlopen
        self._token = ""
        self._refresh = credentials.refresh_token or ""
        #: Called with ``session()`` whenever the refresh token changes (TM5-146).
        self.on_session: Callable[[dict[str, str]], None] | None = None
        self._user: TrackerUser | None = None
        self._status_names: dict[str, str] | None = None

    # Transport ------------------------------------------------------------------------
    def _send(
        self,
        method: str,
        url: str,
        data: bytes | None,
        headers: dict[str, str],
        timeout: float | None = None,
        expect_json: bool = True,
    ) -> tuple[int, Any]:
        headers = {
            "Accept": "application/json",
            "User-Agent": f"tik-manager5/{__version__}",
            **headers,
        }
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._open(request, timeout=timeout or self.timeout) as response:
                status, raw = getattr(response, "status", 200), response.read()
        except urllib.error.HTTPError as exc:
            status = exc.code
            try:
                raw = exc.read()
            except (OSError, http.client.HTTPException):  # a body cut off mid-read
                raw = b""
        except (OSError, http.client.HTTPException) as exc:
            reason = getattr(exc, "reason", exc)
            raise TrackerUnavailable(
                f"Could not reach Flow at {self.url}: {reason}. Check the address and that "
                "the site is up."
            ) from None
        if status >= 500:
            raise TrackerUnavailable(
                f"Flow at {self.url} failed ({status}: {_error_text(raw) or 'HTTP error'}); "
                "try again later"
            )
        if not raw:
            return status, None
        if not expect_json and status < 400:
            return status, None  # a storage service's answer (S3 says nothing useful)
        try:
            return status, json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise TrackerError(
                f"{self.url} did not answer like a Flow Production Tracking site (not JSON). "
                "Is it the right address?"
            ) from None

    def _request(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        query: dict[str, str] | None = None,
        content_type: str = "application/json",
        retry: bool = True,
    ) -> Any:
        if not self._token:
            self._login()
        url = f"{self.api}/{path.lstrip('/')}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Authorization": f"Bearer {self._token}"}
        if data is not None:
            headers["Content-Type"] = content_type
        status, answer = self._send(method, url, data, headers)
        if status < 400:
            return answer
        detail = _error_text(answer)
        if status == 401:
            if retry:
                self._token = ""  # an expired token: log in again once
                return self._request(
                    method, path, body, query=query, content_type=content_type, retry=False
                )
            raise TrackerAuthError(
                f"Flow at {self.url} refused the login ({detail}). Log in again."
            )
        if status == 403:
            raise TrackerAuthError(f"Flow at {self.url} refused: {detail}")
        if status == 404:
            raise TrackerNotFound(f"Flow has no {path} ({detail})")
        raise _Refused(f"Flow refused {method} {path} ({status}: {detail})")

    def session(self) -> dict[str, str]:
        """What to remember instead of a password: the refresh token of a person's
        sign-in, or a script's key (whose name is the login)."""
        if self._refresh:
            return {"refresh_token": self._refresh}
        if self.credentials.token:
            return {"token": self.credentials.token}
        return {}

    def _grants(self) -> list[tuple[dict[str, str], str]]:
        """The ways to get an access token, best first, each with what a refusal means."""
        creds = self.credentials
        out: list[tuple[dict[str, str], str]] = []
        if self._refresh:
            # A remembered sign-in (TM5-146): the refresh token, never the password.
            out.append(
                (
                    {"grant_type": "refresh_token", "refresh_token": self._refresh},
                    "your session: it has ended. Sign in again",
                )
            )
        if creds.session_token:
            # A browser sign-in (SSO, Autodesk Identity): the session the site approved.
            out.append(
                (
                    {"grant_type": "session_token", "session_token": creds.session_token},
                    "the browser sign-in: approve it again",
                )
            )
        if creds.token and creds.login:
            out.append(
                (
                    {
                        "grant_type": "client_credentials",
                        "client_id": creds.login,
                        "client_secret": creds.token,
                    },
                    f"the script {creds.login!r}: wrong script name or key?",
                )
            )
        elif creds.login and creds.password:
            out.append(
                (
                    {"grant_type": "password", "username": creds.login, "password": creds.password},
                    f"{creds.login}: wrong login or password?",
                )
            )
        return out

    def _login(self) -> None:
        creds = self.credentials
        grants = self._grants()
        if not grants:
            needs = (
                "a script key needs its script name (TIK_FLOW_SCRIPT_NAME). " if creds.token else ""
            )
            raise TrackerAuthError(
                f"No Flow login for {self.url}; {needs}Log in from the hub (Project Settings > "
                "Production tracker) with a script name and key, run `tik tracker login "
                "--tracker flow`, or set TIK_FLOW_SCRIPT_NAME and TIK_FLOW_SCRIPT_KEY (or "
                "TIK_FLOW_LOGIN and TIK_FLOW_PASSWORD)."
            )
        for number, (form, what) in enumerate(grants):
            status, answer = self._send(
                "POST",
                f"{self.api}/auth/access_token",
                urllib.parse.urlencode(form).encode("utf-8"),
                {"Content-Type": "application/x-www-form-urlencoded"},
            )
            if status == 404:
                raise TrackerError(
                    f"{self.url} has no Flow Production Tracking API; is it a Flow site address?"
                )
            if status < 400 and isinstance(answer, dict) and answer.get("access_token"):
                break
            if form["grant_type"] == "refresh_token":
                self._refresh = ""  # ended: the next way given (a typed password) may work
            if number == len(grants) - 1:
                raise TrackerAuthError(f"Flow at {self.url} refused the login for {what}")
        self._token = str(answer["access_token"])
        if form["grant_type"] != "client_credentials" and answer.get("refresh_token"):
            if answer["refresh_token"] != self._refresh:
                self._refresh = str(answer["refresh_token"])
                if self.on_session is not None:
                    self.on_session(self.session())

    def _search(
        self, collection: str, filters: list[Any], fields: list[str]
    ) -> list[dict[str, Any]]:
        """Every matching record, page by page, flattened (see ``_flat``)."""
        out: list[dict[str, Any]] = []
        number = 1
        while True:
            answer = self._request(
                "POST",
                f"entity/{collection}/_search",
                {
                    "filters": filters,
                    "fields": fields,
                    "page": {"number": number, "size": self.page_size},
                },
                content_type=ARRAY_FILTERS,
            )
            rows = answer.get("data") if isinstance(answer, dict) else None
            if not isinstance(rows, list):
                raise TrackerError(f"Flow answered a {collection} search with no data list")
            out.extend(_flat(r) for r in rows if isinstance(r, dict) and r.get("id") is not None)
            if len(rows) < self.page_size:
                return out
            number += 1

    # The port ---------------------------------------------------------------------------
    def connect(self) -> TrackerUser:
        if self._user is not None and self._token:
            return self._user
        if not self._token:
            self._login()
        creds = self.credentials
        if creds.token and not (self._refresh or creds.session_token):
            self._user = TrackerUser(creds.login, f"script {creds.login}", creds.login)
        else:
            found = self._search(
                "human_users", [["login", "is", creds.login]], ["name", "login", "email"]
            )
            item = found[0] if found else {}
            self._user = TrackerUser(
                f"HumanUser:{item['id']}" if item else "",
                str(item.get("name") or creds.login),
                str(item.get("login") or creds.login),
            )
        return self._user

    def entity_url(
        self, project_id: str, entity: str, entity_id: str, parent_entity: str = ""
    ) -> str:
        """The entity's page on the site, built from its link (TM5-146)."""
        return entity_url(self.url, project_id, entity, entity_id)

    def projects(self) -> list[TrackerProject]:
        base = ["name", "sg_status", "archived", "image"]
        try:  # sites without project dates refuse them: ask again without
            items = self._search(
                "projects", [["is_template", "is", False]], [*base, "start_date", "end_date"]
            )
        except _Refused:
            items = self._search("projects", [["is_template", "is", False]], base)
        found = [_project(p) for p in items]
        return sorted(found, key=lambda p: (p.name.casefold(), p.id))

    def change_cursor(self, project_id: str) -> str | None:
        """The id of the project's newest EventLogEntry (ids only grow), to tell whether a
        sync has anything to pull. None when the site does not answer it."""
        number = _number(project_id, "Project")
        if number is None:
            return None
        try:
            answer = self._request(
                "POST",
                "entity/event_log_entries/_search",
                {
                    "filters": [["project", "is", {"type": "Project", "id": number}]],
                    "fields": ["id"],
                    "sort": "-id",
                    "page": {"number": 1, "size": 1},
                },
                content_type=ARRAY_FILTERS,
            )
        except (TrackerNotFound, _Refused):
            return None
        rows = answer.get("data") if isinstance(answer, dict) else None
        if not isinstance(rows, list):
            return None
        return str(rows[0].get("id")) if rows and isinstance(rows[0], dict) else ""

    def thumbnail(self, project: TrackerProject) -> bytes | None:
        """The project's thumbnail, from the signed URL Flow gave with the project."""
        if not project.thumbnail_url:
            return None
        headers = {"User-Agent": f"tik-manager5/{__version__}"}
        return fetch_image(self._open, project.thumbnail_url, headers, self.timeout)

    def project(self, project_id: str) -> TrackerProject:
        number = _number(project_id, "Project")
        if number is None:
            raise TrackerNotFound(f"Flow has no project {project_id}")
        answer = self._request("GET", f"entity/projects/{number}", query={"fields": "name"})
        data = answer.get("data") if isinstance(answer, dict) else None
        if not isinstance(data, dict) or data.get("id") is None:
            raise TrackerNotFound(f"Flow has no project {project_id}")
        flat = _flat(data)
        return TrackerProject(str(flat["id"]), str(flat.get("name") or ""))

    def pull(self, project_id: str) -> TrackerSnapshot:
        project = self.project(project_id)
        mine = [["project", "is", {"type": "Project", "id": int(project.id)}]]
        entities: list[TrackerEntity] = []
        try:
            episodes = self._search("episodes", mine, ["code", "sg_status_list"])
        except (TrackerNotFound, _Refused):
            episodes = None  # this site has no Episode entity
        for episode in episodes or []:
            entities.append(_entity(episode, "episode", None))
        sequence_fields = ["code", "sg_status_list"] + (["episode"] if episodes is not None else [])
        for sequence in self._search("sequences", mine, sequence_fields):
            entities.append(_entity(sequence, "sequence", _ref(sequence.get("episode"))))
        for shot in self._search(
            "shots", mine, ["code", "sg_sequence", "sg_status_list", *METADATA_PAIRING]
        ):
            entities.append(_entity(shot, "shot", _ref(shot.get("sg_sequence"))))
        assets = self._search("assets", mine, ["code", "sg_asset_type", "sg_status_list"])
        types = sorted({str(a.get("sg_asset_type") or "").strip() for a in assets} - {""})
        for asset_type in types:
            entities.append(TrackerEntity(f"AssetType:{asset_type}", "asset_type", asset_type))
        for asset in assets:
            asset_type = str(asset.get("sg_asset_type") or "").strip()
            entities.append(
                _entity(asset, "asset", f"AssetType:{asset_type}" if asset_type else None)
            )
        order = {
            f"Step:{s['id']}": _int(s.get("list_order"))
            for s in self._search("steps", [], ["code", "list_order"])
        }
        statuses = self._statuses()
        tasks = []
        for task in self._search("tasks", mine, ["content", "step", "entity", "sg_status_list"]):
            step = task.get("step") if isinstance(task.get("step"), dict) else {}
            owner = _ref(task.get("entity"))
            name = str((step or {}).get("name") or task.get("content") or "").strip()
            if not owner or not name:
                continue
            code = str(task.get("sg_status_list") or "")
            tasks.append(
                TrackerTask(
                    f"Task:{task['id']}",
                    owner,
                    name,
                    statuses.get(code, code),
                    order.get(_ref(step) or "", 0),
                )
            )
        tasks.sort(key=lambda t: (t.entity_id, t.order, t.name.casefold(), t.id))
        return TrackerSnapshot(project, tuple(entities), tuple(tasks))

    def _statuses(self) -> dict[str, str]:
        """Task status code -> its name (``ip`` -> ``In Progress``), in the site's order."""
        if self._status_names is None:
            answer = self._request("GET", "schema/tasks/fields/sg_status_list")
            data = answer.get("data") if isinstance(answer, dict) else {}
            properties = (data or {}).get("properties") or {}
            codes = ((properties.get("valid_values") or {}).get("value")) or []
            names = ((properties.get("display_values") or {}).get("value")) or {}
            self._status_names = {str(code): str(names.get(code) or code) for code in codes if code}
        return self._status_names

    def statuses(self) -> list[str]:
        return list(self._statuses().values())

    def resolve_status(self, text: str) -> str | None:
        """The name of the status whose code or name is ``text`` (``rev``, ``pending review``)."""
        wanted = text.strip().casefold()
        for code, name in self._statuses().items():
            if wanted in (code.casefold(), name.casefold()):
                return name
        return None

    def _status_code(self, text: str) -> str:
        wanted = text.strip().casefold()
        for code, name in self._statuses().items():
            if wanted in (code.casefold(), name.casefold()):
                return code
        raise TrackerError(f"Flow has no task status {text!r}")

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
        """A Version on the task's entity (``description`` the comment, ``sg_status_list``
        the status when given), a Note on the task linked to both, and the task's status
        (TM4's ``publish_version``)."""
        number = _number(task_id, "Task")
        if number is None:
            raise TrackerNotFound(f"Flow has no task {task_id}")
        answer = self._request(
            "GET",
            f"entity/tasks/{number}",
            query={"fields": "content,entity,project,sg_status_list"},
        )
        data = answer.get("data") if isinstance(answer, dict) else None
        if not isinstance(data, dict):
            raise TrackerNotFound(f"Flow has no task {task_id}")
        task = _flat(data)
        user = self.connect()
        code = self._status_code(status) if status else ""
        task_link = {"type": "Task", "id": number}
        project = _link(task.get("project"))
        entity = _link(task.get("entity"))
        name = work or str(task.get("content") or "publish")
        values: dict[str, Any] = {
            "project": project,
            "code": f"{name}_v{version:03d}" if isinstance(version, int) else name,
            "description": text,
            "sg_task": task_link,
        }
        if entity:
            values["entity"] = entity
        if code:
            values["sg_status_list"] = code
        author = self._human_user(author_email)
        if author is None and user.id.startswith("HumanUser:"):
            author = {"type": "HumanUser", "id": _number(user.id, "HumanUser")}
        if author is not None:
            values["user"] = author
        made = _flat((self._request("POST", "entity/versions", values) or {}).get("data") or {})
        if made.get("id") is None:
            raise TrackerError("Flow did not return the new version")
        version_link = {"type": "Version", "id": made["id"]}
        note = _flat(
            (
                self._request(
                    "POST",
                    "entity/notes",
                    {
                        "project": project,
                        "subject": text.splitlines()[0] if text else name,
                        "content": text,
                        "note_links": [link for link in (entity, version_link) if link],
                        "tasks": [task_link],
                        **({"user": author} if author is not None else {}),
                    },
                )
                or {}
            ).get("data")
            or {}
        )
        if note.get("id") is None:
            raise TrackerError("Flow did not return the new note")
        if code:
            self._request("PUT", f"entity/tasks/{number}", {"sg_status_list": code})
        shown = self._statuses().get(code or str(task.get("sg_status_list") or ""), "")
        return PostedComment(f"Note:{note['id']}", task_id, shown, f"Version:{made['id']}")

    def person_id(self, email: str) -> str:
        """The Flow HumanUser with this email (``HumanUser:<id>``), or ""."""
        found = self._human_user(email)
        return f"HumanUser:{found['id']}" if found else ""

    def _human_user(self, email: str) -> dict[str, Any] | None:
        """The Flow HumanUser with this email, as a link; None when there is none."""
        if not email.strip():
            return None
        try:
            found = self._search("human_users", [["email", "is", email.strip()]], ["email"])
        except (TrackerNotFound, _Refused):
            return None
        return {"type": "HumanUser", "id": found[0]["id"]} if found else None

    def attach_media(
        self,
        posted: PostedComment,
        *,
        thumbnail=None,
        movie=None,
        revision: int | None = None,
    ) -> list[str]:
        """The thumbnail as the Version's ``image`` and the movie as its
        ``sg_uploaded_movie`` (what Flow's review player plays)."""
        number = _number(posted.version_id, "Version") if posted.version_id else None
        if number is None:
            return []
        done = []
        picture = read_media(thumbnail)
        if picture is not None:
            self._upload(number, "image", *picture)
            done.append("thumbnail")
        clip = read_media(movie)
        if clip is not None and clip[0].lower().endswith(MOVIE_SUFFIXES):
            self._upload(number, "sg_uploaded_movie", *clip)
            done.append("movie")
        return done

    def _upload(self, version: int, field: str, filename: str, data: bytes) -> None:
        """Flow's three-step upload: ask where, PUT the bytes there, say it is done."""
        answer = self._request(
            "GET",
            f"entity/versions/{version}/{field}/_upload",
            query={"filename": filename},
        )
        info = answer.get("data") if isinstance(answer, dict) else None
        links = answer.get("links") if isinstance(answer, dict) else None
        if not isinstance(info, dict) or not isinstance(links, dict) or not links.get("upload"):
            raise TrackerError(f"Flow did not say where to upload {filename}")
        target = str(links["upload"])
        if target.startswith("/"):
            target = self.url + target
        headers = {"Content-Type": mimetypes.guess_type(filename)[0] or "application/octet-stream"}
        if target.startswith(self.url):
            headers["Authorization"] = f"Bearer {self._token}"
        status, put = self._send(
            "PUT", target, data, headers, timeout=max(self.timeout, 300.0), expect_json=False
        )
        if status >= 400:
            raise _Refused(f"Flow refused the upload of {filename} ({status}: {_error_text(put)})")
        complete = str(links.get("complete_upload") or "")
        if complete:
            path = complete.split("/api/v1/", 1)[-1]
            self._request("POST", path, {"upload_info": info, "upload_data": {}})


def _error_text(answer: Any) -> str:
    if isinstance(answer, bytes):
        try:
            answer = json.loads(answer.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return ""
    if isinstance(answer, dict):
        errors = answer.get("errors")
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            first = errors[0]
            return str(first.get("detail") or first.get("title") or "")
        return str(answer.get("message") or answer.get("error") or "")
    return ""


def _flat(record: dict[str, Any]) -> dict[str, Any]:
    """A REST record as one mapping: ``id``, ``type``, its attributes, and each
    relationship's ``data`` (a link ``{type, id, name}`` or a list of them)."""
    out: dict[str, Any] = {"id": record.get("id"), "type": record.get("type")}
    attributes = record.get("attributes")
    if isinstance(attributes, dict):
        out.update(attributes)
    relationships = record.get("relationships")
    if isinstance(relationships, dict):
        for name, value in relationships.items():
            out[name] = value.get("data") if isinstance(value, dict) else None
    return out


def _ref(link: Any) -> str | None:
    """``Type:id`` for an entity link, else None."""
    if isinstance(link, dict) and link.get("type") and link.get("id") is not None:
        return f"{link['type']}:{link['id']}"
    return None


def _link(link: Any) -> dict[str, Any] | None:
    if isinstance(link, dict) and link.get("type") and link.get("id") is not None:
        return {"type": link["type"], "id": link["id"]}
    return None


def _number(value: str, kind: str) -> int | None:
    """The number in ``Kind:123`` or ``123``."""
    text = str(value).strip()
    prefix = f"{kind}:"
    if text.startswith(prefix):
        text = text[len(prefix) :]
    return int(text) if text.isdigit() else None


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _project(item: dict[str, Any]) -> TrackerProject:
    """A Flow project. ``image`` is a signed URL to its thumbnail (no login needed)."""
    status = "Closed" if item.get("archived") else str(item.get("sg_status") or "")
    image = item.get("image")
    return TrackerProject(
        str(item["id"]),
        str(item.get("name") or "").strip(),
        status,
        iso_date(item.get("start_date")),
        iso_date(item.get("end_date")),
        image if isinstance(image, str) and image.startswith("http") else "",
    )


def _metadata(item: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for key, tm4_key in METADATA_PAIRING.items():
        value = item.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        out[tm4_key] = value
    return out


def _entity(item: dict[str, Any], entity: str, parent_id: str | None) -> TrackerEntity:
    return TrackerEntity(
        f"{item['type']}:{item['id']}",
        entity,
        str(item.get("code") or "").strip(),
        parent_id,
        str(item.get("sg_status_list") or "") in CANCELED_STATUSES,
        _metadata(item),
    )


# Browser sign-in (TM5-146) --------------------------------------------------------------
@dataclass(frozen=True)
class WebLogin:
    """A browser sign-in waiting for the person: open ``browser_url``, then poll."""

    url: str
    request_id: str
    browser_url: str

    def to_dict(self) -> dict[str, str]:
        return {"url": self.url, "request_id": self.request_id, "browser_url": self.browser_url}


def _web_call(url: str, method: str, path: str, body: Any, opener: Opener | None, timeout: float):
    request = urllib.request.Request(
        f"{normalize_url(url)}/{path.lstrip('/')}",
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": f"tik-manager5/{__version__}",
        },
        method=method,
    )
    try:
        with (opener or urllib.request.urlopen)(request, timeout=timeout) as response:
            status, raw = getattr(response, "status", 200), response.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, b""
    except (OSError, http.client.HTTPException) as exc:
        raise TrackerUnavailable(
            f"Could not reach Flow at {url}: {getattr(exc, 'reason', exc)}"
        ) from None
    try:
        return status, json.loads(raw.decode("utf-8")) if raw else None
    except (ValueError, UnicodeDecodeError):
        return status, None


def web_login_start(
    url: str,
    *,
    app: str = "Tik Manager",
    machine: str = "",
    opener: Opener | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> WebLogin:
    """Ask the site for an app session (the approval flow Flow's own desktop apps use, so
    SSO and Autodesk Identity sites work with no embedded browser): the person approves
    it at ``browser_url`` in their own browser, then :func:`web_login_poll` gets the
    session."""
    import socket

    status, answer = _web_call(
        url,
        "POST",
        "internal_api/app_session_request",
        {"appName": app, "machineId": machine or socket.gethostname()},
        opener,
        timeout,
    )
    if status == 404:
        raise TrackerError(
            f"{url} does not offer browser sign-in; sign in with a login and password or a "
            "script key"
        )
    request_id = answer.get("sessionRequestId") if isinstance(answer, dict) else None
    if status >= 400 or not request_id:
        raise TrackerAuthError(f"Flow at {url} refused to start a browser sign-in")
    browser = str(answer.get("url") or f"{normalize_url(url)}/app_session_request/{request_id}")
    return WebLogin(normalize_url(url), str(request_id), browser)


def web_login_poll(
    url: str, request_id: str, *, opener: Opener | None = None, timeout: float = DEFAULT_TIMEOUT
) -> Credentials | None:
    """None while the person has not answered; the session's credentials once approved.
    Raises ``TrackerAuthError`` when it was refused or has expired."""
    status, answer = _web_call(
        url, "PUT", f"internal_api/app_session_request/{request_id}", None, opener, timeout
    )
    if status == 404:
        raise TrackerAuthError("The browser sign-in was refused or has expired; start again.")
    if status >= 400 or not isinstance(answer, dict):
        raise TrackerAuthError(f"Flow at {url} did not answer the browser sign-in")
    if not answer.get("approved"):
        return None
    token = str(answer.get("sessionToken") or "")
    if not token:
        raise TrackerAuthError("Flow approved the sign-in but sent no session")
    return Credentials(
        login=str(answer.get("userLogin") or ""),
        session_token=token,
        source="browser sign-in",
    )


def entity_url(site: str, project_id: str, entity: str, entity_id: str) -> str:
    """The Flow page of an entity, from its link alone (no sign-in): ``Shot:1234`` opens
    ``<site>/detail/Shot/1234``; a project its overview."""
    site = normalize_url(site)
    if entity == "project" or not entity_id:
        return f"{site}/page/project_overview?project_id={project_id}"
    kind, _, number = str(entity_id).partition(":")
    if kind == "AssetType" or not number:
        return f"{site}/page/project_overview?project_id={project_id}"
    return f"{site}/detail/{kind}/{number}"
