"""What the gateway does for a seat, without HTTP: sessions, the view, files, saving work
versions and submitting publishes. Every operation authorizes the seat's principal with
``authorize()`` and the project's ``SeatPolicy`` before it touches the store.

One ``ProjectHost`` per served project holds one index of the project (shared by every
seat, kept current from the event logs) and the gateway's own engine, which writes only
what the gateway itself vouches for (a submission's ``quarantined`` state). Seats write
through their own engines, as ``<seat id>@<gateway host>``, so every record says who made it.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import socket
import threading
import time
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

from tik_gateway import tokens
from tik_gateway.db import GatewayDb, ProjectRow, UploadRow
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.ids import is_id, new_id
from tik_manager5.core.records import Record
from tik_manager5.engine import AllowAllPolicy, Engine, Principal, actor_for, authorize
from tik_manager5.engine.auth import live_assignments
from tik_manager5.engine.index import ProjectIndex
from tik_manager5.engine.seats import SeatPolicy, SeatView
from tik_manager5.inbox import SubmittedFile, list_submissions, submit
from tik_manager5.store.fs import FileStore

__all__ = [
    "SERVICE_PRINCIPAL",
    "GatewayError",
    "Session",
    "ProjectHost",
    "GatewayService",
    "Settings",
]

LOG = logging.getLogger(__name__)

SERVICE_PRINCIPAL = Principal("tik-gateway", "Tik gateway", "service")
_CHUNK = 1024 * 1024
#: How many scene digests the gateway remembers (keyed by path and stat).
_SHA_CACHE_SIZE = 4096
_NAME = re.compile(r'^[^<>:"/\\|?*\x00-\x1f]{1,200}$')


class GatewayError(Exception):
    """A request the gateway refuses: HTTP ``status`` and a stable ``code``."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        seat_id: str | None = None,
        project_id: str | None = None,
    ):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        #: Who the request was from, when known although it was refused (for the audit).
        self.seat_id = seat_id
        self.project_id = project_id


@dataclass(frozen=True)
class Settings:
    #: How long an access token lives (seconds). Short: revocation is checked anyway.
    access_lifetime: float = 15 * 60
    #: How long a session's refresh token lives: the length of a job, at most.
    refresh_lifetime: float = 30 * 24 * 3600
    #: The biggest file a seat may upload.
    max_upload: int = 4 * 1024**3
    #: Staged uploads nothing named are removed after this long.
    upload_lifetime: float = 24 * 3600


@dataclass
class Session:
    """An authenticated request's seat. ``audit`` collects what the request did."""

    seat_id: str
    project_id: str
    session_id: str
    principal: Principal
    assignments: tuple[str, ...] = ()
    audit: dict[str, Any] = field(default_factory=dict)


class _UploadedScene:
    """A ``SceneHandler`` whose save copies an uploaded file: the scene a seat sent."""

    formats: tuple[str, ...]

    def __init__(self, dcc: str, source: Path, extension: str, dcc_version: str, inputs):
        self.name = dcc
        self.formats = (extension,)
        self._source = source
        self._version = dcc_version
        self._inputs = list(inputs)

    def version(self) -> str:
        return self._version

    def save_as(self, path) -> str:
        shutil.copyfile(self._source, path)
        return str(path)

    def save(self, path=None) -> None:
        raise PermissionDenied("a seat saves new work versions only")

    def thumbnail(self, path, width, height):
        return None

    def read_input_stamps(self) -> list[str]:
        return list(self._inputs)


class ProjectHost:
    """One served project: its index, its policy and the engines that write to it."""

    def __init__(self, row: ProjectRow):
        self.row = row
        self.root = Path(row.root)
        self.metadata_root = Path(row.metadata_root)
        if not self.metadata_root.is_dir():
            raise GatewayError(500, "internal", f"{self.metadata_root} is not reachable")
        self.host = f"gateway-{socket.gethostname()}"
        self.lock = threading.RLock()
        store = FileStore(self.metadata_root, actor_for(SERVICE_PRINCIPAL, self.host))
        self.index = ProjectIndex(store)
        self.policy = SeatPolicy(self.index)
        self.service = Engine(
            store, self.root, SERVICE_PRINCIPAL, AllowAllPolicy(), index=self.index, host=self.host
        )
        self._engines: dict[str, Engine] = {}

    def engine(self, principal: Principal) -> Engine:
        engine = self._engines.get(principal.id)
        if engine is None or engine.principal != principal:
            store = FileStore(self.metadata_root, actor_for(principal, self.host))
            engine = Engine(
                store, self.root, principal, self.policy, index=self.index, host=self.host
            )
            self._engines[principal.id] = engine
        return engine

    def view(self, principal: Principal) -> SeatView:
        return self.policy.view(principal.id)

    def path_of(self, record: Record) -> str:
        """``Shots/SH010/anim`` style path of a record below the project."""
        labels = [self.index.label(r.id) for r in self.index.ancestors(record.id)]
        labels = [*reversed(labels[:-1]), self.index.label(record.id)]
        return "/".join(labels)


class GatewayService:
    def __init__(self, db: GatewayDb, data_dir: str | os.PathLike[str], settings=None):
        self.db = db
        self.data_dir = Path(data_dir)
        self.uploads_dir = self.data_dir / "uploads"
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.settings = settings or Settings()
        self._hosts: dict[str, ProjectHost] = {}
        self._lock = threading.Lock()
        #: One lock per project while its host is built, so a slow first load (or an
        #: unreachable share) holds up that project only. Failed builds are not cached.
        self._building: dict[str, threading.Lock] = {}
        #: Scene digests by absolute path, with the stat they were taken at: a pull
        #: re-reads a scene only when it changed. Its own lock, never ``host.lock``.
        self._shas: OrderedDict[str, tuple[tuple[int, int, int, int], str]] = OrderedDict()
        self._shas_lock = threading.Lock()

    def host(self, project_id: str) -> ProjectHost:
        with self._lock:
            host = self._hosts.get(project_id)
            if host is not None:
                return host
            building = self._building.setdefault(project_id, threading.Lock())
        # Loading a project reads its whole index from the share (or waits on a dead
        # one): only this project's requests wait for it, never the other projects'.
        with building:
            with self._lock:
                host = self._hosts.get(project_id)
            if host is not None:
                return host
            row = self.db.project(project_id)
            if row is None:
                raise GatewayError(401, "unauthorized", "this gateway does not serve that")
            host = ProjectHost(row)
            with self._lock:
                self._hosts[project_id] = host
            return host

    def sweep_uploads(self) -> int:
        """Remove staged uploads nothing named in time. Returns how many."""
        stale = self.db.stale_uploads(self.settings.upload_lifetime)
        for row in stale:
            Path(row.path).unlink(missing_ok=True)
            self.db.drop_upload(row.upload_id)
        return len(stale)

    # Sessions -------------------------------------------------------------------------
    def _principal(self, seat_id: str) -> tuple[Principal, str]:
        seat = self.db.seat(seat_id)
        if seat is None:
            raise GatewayError(401, "unauthorized", "the gateway does not know this seat")
        if seat.revoked:
            raise GatewayError(401, "revoked", "this seat was revoked by the studio")
        return Principal(seat.seat_id, seat.name, "external"), seat.project_id

    def _issue(self, seat_id: str, project_id: str, session_id: str) -> dict[str, Any]:
        project = self.db.project(project_id)
        if project is None:
            raise GatewayError(401, "unauthorized", "this gateway no longer serves the project")
        host = self.host(project_id)
        with host.lock:
            host.index.refresh()
            assignments = [a.id for a in live_assignments(host.index, seat_id)]
        if not assignments:
            raise GatewayError(401, "revoked", "this seat has no assignment any more")
        now = time.time()
        claims = tokens.AccessClaims(
            seat_id=seat_id,
            project_id=project_id,
            session_id=session_id,
            assignments=tuple(sorted(assignments)),
            issued_at=now,
            expires_at=now + self.settings.access_lifetime,
        )
        return {
            "access_token": tokens.mint(project.token_key, claims),
            "expires_in": int(self.settings.access_lifetime),
        }

    def join(self, invitation: str) -> dict[str, Any]:
        seat_id = self.db.invitation_seat(invitation) if invitation else None
        if seat_id is None:
            raise GatewayError(401, "unauthorized", "the invitation is unknown, used or expired")
        principal, project_id = self._principal(seat_id)
        session_id = new_id()
        # Mint first: if the project folder is briefly unreachable the invitation stays
        # unused for a retry. The token is no use until the session below exists.
        out = self._issue(seat_id, project_id, session_id)
        project = self.db.project(project_id)
        assert project is not None
        if self.db.use_invitation(invitation) != seat_id:  # another join took it meanwhile
            raise GatewayError(401, "unauthorized", "the invitation is unknown, used or expired")
        refresh = self.db.create_session(session_id, seat_id, self.settings.refresh_lifetime)
        out.update(
            {
                "refresh_token": refresh,
                "refresh_expires_in": int(self.settings.refresh_lifetime),
                "seat": {"id": seat_id, "name": principal.name},
                "project": {"id": project_id, "name": project.name},
            }
        )
        return out

    def refresh(self, refresh_token: str) -> dict[str, Any]:
        session = self.db.session_for_refresh(refresh_token) if refresh_token else None
        if session is None:
            raise GatewayError(401, "unauthorized", "the gateway does not know this session")
        try:
            if session.revoked_at is not None:
                raise GatewayError(401, "revoked", "this seat was revoked by the studio")
            if time.time() >= session.refresh_expires_at:
                raise GatewayError(401, "expired", "this session ran out; ask the studio again")
            principal, project_id = self._principal(session.seat_id)
            out = self._issue(session.seat_id, project_id, session.session_id)
        except GatewayError as exc:
            exc.seat_id = exc.seat_id or session.seat_id
            raise
        out["seat"] = {"id": session.seat_id, "name": principal.name}
        out["project"] = {"id": project_id}
        return out

    def authenticate(self, token: str) -> Session:
        """The seat of an access token. Checks the signature locally, then that neither the
        seat nor the session was revoked. Raises ``GatewayError`` (401)."""
        project_id = tokens.peek_project(token) if token else None
        project = self.db.project(project_id) if project_id else None
        if project is None:
            raise GatewayError(401, "unauthorized", "the gateway does not accept this token")
        try:
            claims = tokens.verify(project.token_key, token, time.time())
        except tokens.TokenError as exc:
            raise GatewayError(401, exc.code, str(exc)) from None
        try:
            principal, seat_project = self._principal(claims.seat_id)
            session = self.db.session(claims.session_id)
            if session is None or session.revoked_at is not None or seat_project != project_id:
                raise GatewayError(401, "revoked", "this session was revoked by the studio")
        except GatewayError as exc:
            exc.seat_id, exc.project_id = claims.seat_id, project_id
            raise
        return Session(claims.seat_id, project_id, claims.session_id, principal, claims.assignments)

    # Helpers ------------------------------------------------------------------------
    def _authorize(self, session: Session, action: str, target: str | None) -> ProjectHost:
        """``authorize()`` the seat for ``action`` on ``target``; record both for the audit."""
        session.audit.update({"action": action, "target": target})
        host = self.host(session.project_id)
        if target is not None and not is_id(target):
            raise GatewayError(403, "forbidden", f"{session.principal.name} may not see that")
        try:
            with host.lock:
                authorize(session.principal, action, target, host.policy)
        except PermissionDenied as exc:
            raise GatewayError(403, "forbidden", str(exc)) from None
        return host

    def _record(self, host: ProjectHost, record_id: str) -> Record:
        record = host.index.find(record_id)
        if record is None:  # authorized means it is in the view, so this is a race
            raise GatewayError(404, "not_found", "no such record")
        return record

    # Reading ------------------------------------------------------------------------
    def seat_status(self, session: Session) -> dict[str, Any]:
        host = self._authorize(session, "read", session.project_id)
        with host.lock:
            view = host.view(session.principal)
            assignments = []
            for assignment in view.assignments:
                task = self._record(host, assignment.parent_id or "")
                assignments.append(
                    {
                        "id": assignment.id,
                        "task_id": task.id,
                        "path": host.path_of(task),
                        "capabilities": sorted(view.tasks.get(task.id, ())),
                        "inputs": list(assignment.body.get("inputs") or ()),
                    }
                )
            engine = host.engine(session.principal)
            # list_submissions refreshes the index once; each submission is then judged
            # against that snapshot instead of re-reading every event log per submission.
            with host.policy.fresh():
                found = list_submissions(engine, principal_id=session.seat_id)
            submissions = [_submission_summary(s) for s in found]
            project = self._record(host, session.project_id)
        return {
            "seat": {"id": session.seat_id, "name": session.principal.name},
            "project": {"id": project.id, "name": host.index.label(project.id)},
            "assignments": assignments,
            "inputs": sorted(view.input_versions),
            "submissions": submissions,
        }

    def view(self, session: Session) -> dict[str, Any]:
        host = self._authorize(session, "read", session.project_id)
        with host.lock:
            view = host.view(session.principal)
            records = []
            for record_id in sorted(view.visible_ids()):
                record = host.index.find(record_id)
                if record is not None:
                    records.append(record.to_dict())
            wanted = self._wanted(host, view)
        # Hashing scenes reads them from the share: outside the lock, so one seat's
        # pull does not hold up the project's other seats.
        files = self._files(host, wanted)
        return {"project": session.project_id, "records": records, "files": files}

    def _wanted(self, host: ProjectHost, view: SeatView) -> list[Record]:
        """The versions a pull fetches: the input publish versions, each publish's newest
        publish version under the assigned tasks, and the seat's latest work version of
        each work. Call under ``host.lock``."""
        index = host.index
        wanted: list[Record] = [r for i in sorted(view.input_versions) if (r := index.find(i))]
        for record_id in sorted(view.subtree):
            record = index.find(record_id)
            if record is None:
                continue
            if record.kind == "publish":
                versions = index.publish_versions(record.id)
                if versions:
                    wanted.append(versions[-1])
            elif record.kind == "work":
                own = [
                    v
                    for v in index.work_versions(record.id)
                    if v.body.get("author") == view.principal_id
                ]
                if own:
                    wanted.append(own[-1])
        return wanted

    def _files(self, host: ProjectHost, wanted: list[Record]) -> list[dict[str, Any]]:
        """The files of the ``wanted`` versions: every element of a publish version, the
        scene of a work version."""
        files = []
        for record in wanted:
            if record.kind == "publish_version":
                for element in record.body.get("elements") or ():
                    files.append(
                        {
                            "record_id": record.id,
                            "role": element["role"],
                            "path": element["path"],
                            "sha256": element["sha256"],
                            "size": element["size"],
                        }
                    )
            elif record.kind == "work_version":
                path = host.root.joinpath(*record.body["scene_path"].split("/"))
                if path.is_file():
                    sha, size = self._hash(path)
                    files.append(
                        {
                            "record_id": record.id,
                            "role": "scene",
                            "path": record.body["scene_path"],
                            "sha256": sha,
                            "size": size,
                        }
                    )
        return files

    def record(self, session: Session, record_id: str) -> dict[str, Any]:
        host = self._authorize(session, "read", record_id)
        with host.lock:
            return self._record(host, record_id).to_dict()

    def file(self, session: Session, record_id: str, role: str) -> tuple[Path, str, int]:
        """The file to stream: ``(path, sha256, size)``. Reads of files are audited too."""
        host = self._authorize(session, "read_files", record_id)
        session.audit["detail"] = f"role={role}"
        with host.lock:
            record = self._record(host, record_id)
        if record.kind == "work_version" and role == "scene":
            rel = str(record.body.get("scene_path", ""))
            sha = None
        elif record.kind == "publish_version":
            element = next(
                (e for e in record.body.get("elements") or () if e.get("role") == role), None
            )
            if element is None:
                raise GatewayError(404, "not_found", f"no element {role!r}")
            rel, sha = str(element["path"]), str(element["sha256"])
        else:
            raise GatewayError(404, "not_found", "that record has no such file")
        path = _inside(host.root, rel)
        if not path.is_file():
            raise GatewayError(404, "not_found", f"{rel} is missing on the studio's side")
        if sha is None:
            sha, size = self._hash(path)
        else:
            size = path.stat().st_size
        return path, sha, size

    def _hash(self, path: Path) -> tuple[str, int]:
        """``_hash(path)``, remembered while the file's size, mtime, ctime and inode stay
        the same. A digest is kept only if the file did not change while it was read."""
        key = os.path.abspath(path)
        st = os.stat(key)
        stamp = (st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)
        with self._shas_lock:
            hit = self._shas.get(key)
            if hit is not None and hit[0] == stamp:
                self._shas.move_to_end(key)
                return hit[1], st.st_size
        sha, size = _hash(path)
        st = os.stat(key)
        if (st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino) == stamp:
            with self._shas_lock:
                self._shas[key] = (stamp, sha)
                self._shas.move_to_end(key)
                while len(self._shas) > _SHA_CACHE_SIZE:
                    self._shas.popitem(last=False)
        return sha, size

    def submissions(self, session: Session) -> dict[str, Any]:
        host = self._authorize(session, "read", session.project_id)
        with host.lock:
            engine = host.engine(session.principal)
            with host.policy.fresh():  # list_submissions refreshes once, see seat_status
                found = list_submissions(engine, principal_id=session.seat_id)
        return {"submissions": [_submission_summary(s) for s in found]}

    # Writing ------------------------------------------------------------------------
    def upload(
        self,
        session: Session,
        target: str,
        purpose: str,
        name: str,
        stream: BinaryIO,
        length: int,
        sha256: str | None,
    ) -> dict[str, Any]:
        if purpose not in ("scene", "element"):
            raise GatewayError(400, "bad_request", "purpose must be scene or element")
        action = "new_work_version" if purpose == "scene" else "create_submission"
        self._authorize(session, action, target)
        self.sweep_uploads()
        session.audit["detail"] = f"upload {purpose} {name!r} ({length} bytes)"
        if not _NAME.match(name or "") or name in (".", "..") or name.endswith((".", " ")):
            raise GatewayError(400, "bad_request", f"{name!r} is not a usable file name")
        if length < 0 or length > self.settings.max_upload:
            raise GatewayError(413, "too_large", "the file is bigger than this gateway takes")
        upload_id = new_id()
        path = self.uploads_dir / upload_id
        digest = hashlib.sha256()
        remaining = length
        try:
            with open(path, "wb") as handle:
                while remaining > 0:
                    chunk = stream.read(min(_CHUNK, remaining))
                    if not chunk:
                        raise GatewayError(400, "bad_request", "the upload was cut short")
                    digest.update(chunk)
                    handle.write(chunk)
                    remaining -= len(chunk)
            sha = digest.hexdigest()
            if sha256 and sha256.lower() != sha:
                raise GatewayError(400, "damaged", "the file arrived damaged; send it again")
            self.db.add_upload(
                UploadRow(upload_id, session.seat_id, target, purpose, name, str(path), sha, length)
            )
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return {"upload_id": upload_id, "sha256": sha, "size": length}

    def _take_upload(self, session: Session, upload_id: Any, target: str, purpose: str):
        row = self.db.upload(upload_id) if isinstance(upload_id, str) else None
        if (
            row is None
            or row.seat_id != session.seat_id
            or row.target != target
            or row.purpose != purpose
            or not Path(row.path).is_file()
        ):
            raise GatewayError(400, "bad_request", f"no {purpose} upload {upload_id!r} for this")
        return row

    def _check_inputs(self, host: ProjectHost, session: Session, inputs: Iterable[Any]) -> list:
        refs = []
        view = host.view(session.principal)
        for ref in inputs:
            if not isinstance(ref, str) or not view.can_read_files(ref):
                raise GatewayError(403, "forbidden", f"input {ref!r} is not one this seat may use")
            refs.append(ref)
        return refs

    def create_work(self, session: Session, category_id: str, name: str, dcc: str) -> dict:
        host = self._authorize(session, "create_work", category_id)
        with host.lock:
            engine = host.engine(session.principal)
            return engine.create_work(category_id, name, dcc).to_dict()

    def save_work_version(self, session: Session, body: dict[str, Any]) -> dict[str, Any]:
        work_id = _id(body, "work_id")
        host = self._authorize(session, "new_work_version", work_id)
        upload = self._take_upload(session, body.get("upload_id"), work_id, "scene")
        extension = Path(upload.name).suffix
        if not extension:
            raise GatewayError(400, "bad_request", "the scene file needs an extension")
        derived_from = body.get("derived_from")
        with host.lock:
            if derived_from is not None:
                authorize(session.principal, "read", _id(body, "derived_from"), host.policy)
            inputs = self._check_inputs(host, session, body.get("inputs") or ())
            engine = host.engine(session.principal)
            work = self._record(host, work_id)
            handler = _UploadedScene(
                str(work.body.get("dcc", "")),
                Path(upload.path),
                extension,
                str(body.get("dcc_version") or ""),
                inputs,
            )
            record = engine.new_work_version(
                work_id,
                handler,
                str(body.get("notes") or ""),
                derived_from,
                file_format=extension,
            )
        Path(upload.path).unlink(missing_ok=True)
        self.db.drop_upload(upload.upload_id)
        return record.to_dict()

    def submit(self, session: Session, body: dict[str, Any]) -> dict[str, Any]:
        work_version_id = _id(body, "work_version_id")
        host = self._authorize(session, "create_submission", work_version_id)
        elements = body.get("elements")
        if not isinstance(elements, list) or not elements:
            raise GatewayError(400, "bad_request", "elements must list {role, upload_id}")
        files, uploads = [], []
        for element in elements:
            if not isinstance(element, dict) or not isinstance(element.get("role"), str):
                raise GatewayError(400, "bad_request", "elements must list {role, upload_id}")
            row = self._take_upload(session, element.get("upload_id"), work_version_id, "element")
            uploads.append(row)
            files.append(SubmittedFile(element["role"], Path(row.path), row.name, row.sha256))
        with host.lock:
            inputs = body.get("inputs")
            if inputs is not None:
                inputs = self._check_inputs(host, session, inputs)
            engine = host.engine(session.principal)
            submission = submit(
                engine,
                work_version_id,
                files,
                str(body.get("entry") or ""),
                inputs=inputs,
                notes=str(body.get("notes") or ""),
                move=True,
                service=host.service,
            )
        for row in uploads:
            self.db.drop_upload(row.upload_id)
        session.audit["detail"] = f"submission {submission.id}"
        return {"submission": submission.record.to_dict(), **_submission_summary(submission)}


def _submission_summary(submission) -> dict[str, Any]:
    record = submission.record
    return {
        "id": record.id,
        "work_version_id": record.body.get("work_version_id"),
        "entry": record.body.get("entry"),
        "roles": [e.get("role") for e in record.body.get("elements") or ()],
        "notes": record.body.get("notes", ""),
        "created_at": record.created_at,
        "state": submission.state,
        "reason": submission.ingest.reason,
        "publish_version_id": submission.ingest.publish_version_id,
    }


def _id(body: dict[str, Any], key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not is_id(value):
        raise GatewayError(400, "bad_request", f"{key} must be a record id")
    return value


def _inside(root: Path, rel: str) -> Path:
    pure = PurePosixPath(rel)
    if pure.is_absolute() or ".." in pure.parts:
        raise GatewayError(404, "not_found", "that file is outside the project")
    path = root.joinpath(*pure.parts)
    if not Path(os.path.abspath(path)).is_relative_to(os.path.abspath(root)):
        raise GatewayError(404, "not_found", "that file is outside the project")
    return path


def _hash(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size
