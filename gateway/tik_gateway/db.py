"""The gateway's own state: one SQLite file.

- **projects** it serves: id, folder, metadata folder, the key its access tokens are
  signed with, and the address seats reach it at (for invitations);
- **seats**: one per external principal invited, with when (and why) it was revoked;
- **invitations**: one-time, expiring; only their SHA-256 is kept;
- **sessions**: one per join, holding the SHA-256 of its refresh token and its expiry;
- **uploads**: files a seat sent, staged until a work version or submission names them;
- **audit**: one row per request, append-only (triggers refuse UPDATE and DELETE).

Secrets never go into the project's records: records are write-once and travel with the
project folder, so a secret there could never be taken back (as for the relay, 0004).
Times are this machine's clock only; nothing here is compared with another machine's.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tik_gateway import tokens
from tik_manager5.core.iters import zip_equal

__all__ = ["GatewayDb", "ProjectRow", "SeatRow", "SessionRow", "UploadRow", "utc_iso"]

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS projects (
    project_id TEXT PRIMARY KEY,
    root TEXT NOT NULL,
    metadata_root TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    token_key TEXT NOT NULL,
    public_url TEXT NOT NULL DEFAULT '',
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS seats (
    seat_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    name TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL DEFAULT '',
    revoked_at TEXT,
    revoked_by TEXT,
    revoke_reason TEXT
);
CREATE TABLE IF NOT EXISTS invitations (
    token_hash TEXT PRIMARY KEY,
    seat_id TEXT NOT NULL,
    expires_at REAL NOT NULL,
    created_at TEXT NOT NULL,
    used_at TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    seat_id TEXT NOT NULL,
    refresh_hash TEXT NOT NULL UNIQUE,
    refresh_expires_at REAL NOT NULL,
    created_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS uploads (
    upload_id TEXT PRIMARY KEY,
    seat_id TEXT NOT NULL,
    target TEXT NOT NULL,
    purpose TEXT NOT NULL,
    name TEXT NOT NULL,
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    project_id TEXT,
    seat_id TEXT,
    session_id TEXT,
    remote TEXT NOT NULL DEFAULT '',
    method TEXT NOT NULL,
    path TEXT NOT NULL,
    action TEXT NOT NULL DEFAULT '',
    target TEXT,
    status INTEGER NOT NULL,
    outcome TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TRIGGER IF NOT EXISTS audit_append_only_update BEFORE UPDATE ON audit
BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_append_only_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'the audit log is append-only'); END;
"""

_AUDIT_COLUMNS = (
    "seq",
    "at",
    "project_id",
    "seat_id",
    "session_id",
    "remote",
    "method",
    "path",
    "action",
    "target",
    "status",
    "outcome",
    "detail",
)


def utc_iso(ts: float | None = None) -> str:
    moment = datetime.fromtimestamp(time.time() if ts is None else ts, timezone.utc)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class ProjectRow:
    project_id: str
    root: str
    metadata_root: str
    name: str
    token_key: str
    public_url: str


@dataclass(frozen=True)
class SeatRow:
    seat_id: str
    project_id: str
    name: str
    email: str
    created_at: str
    created_by: str
    revoked_at: str | None
    revoke_reason: str | None

    @property
    def revoked(self) -> bool:
        return self.revoked_at is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "seat_id": self.seat_id,
            "project_id": self.project_id,
            "name": self.name,
            "email": self.email,
            "created_at": self.created_at,
            "created_by": self.created_by,
            "revoked_at": self.revoked_at,
            "revoke_reason": self.revoke_reason,
        }


@dataclass(frozen=True)
class SessionRow:
    session_id: str
    seat_id: str
    refresh_expires_at: float
    revoked_at: str | None


@dataclass(frozen=True)
class UploadRow:
    upload_id: str
    seat_id: str
    target: str
    purpose: str
    name: str
    path: str
    sha256: str
    size: int


class GatewayDb:
    """Safe from many threads. Every change runs in ``BEGIN IMMEDIATE``."""

    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = not self.path.exists()
        self._conn = sqlite3.connect(
            str(self.path), isolation_level=None, check_same_thread=False, timeout=30.0
        )
        if new:
            try:
                os.chmod(self.path, 0o600)  # it holds the token keys
            except OSError:
                pass
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=FULL")
            self._conn.executescript(_SCHEMA)
            self._conn.execute(
                "INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def _one(self, sql: str, params: tuple = ()) -> tuple | None:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def _all(self, sql: str, params: tuple = ()) -> list[tuple]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    # Projects --------------------------------------------------------------------------
    def add_project(
        self,
        project_id: str,
        root: str,
        metadata_root: str,
        name: str = "",
        public_url: str = "",
    ) -> ProjectRow:
        """Serve a project (again). Adding it again keeps its token key unless ``rotate_key``
        is used, so tokens already handed out keep working."""
        existing = self.project(project_id)
        key = existing.token_key if existing is not None else tokens.new_secret()
        with self._write() as conn:
            conn.execute(
                "INSERT INTO projects (project_id, root, metadata_root, name, token_key, "
                "public_url, added_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (project_id) DO UPDATE SET root = excluded.root, "
                "metadata_root = excluded.metadata_root, name = excluded.name, "
                "public_url = excluded.public_url",
                (project_id, root, metadata_root, name, key, public_url, utc_iso()),
            )
        row = self.project(project_id)
        assert row is not None
        return row

    def rotate_key(self, project_id: str) -> None:
        """A new token key: every access token of the project stops working at once."""
        with self._write() as conn:
            conn.execute(
                "UPDATE projects SET token_key = ? WHERE project_id = ?",
                (tokens.new_secret(), project_id),
            )

    def project(self, project_id: str) -> ProjectRow | None:
        row = self._one(
            "SELECT project_id, root, metadata_root, name, token_key, public_url FROM projects "
            "WHERE project_id = ?",
            (project_id,),
        )
        return None if row is None else ProjectRow(*row)

    def projects(self) -> list[ProjectRow]:
        rows = self._all(
            "SELECT project_id, root, metadata_root, name, token_key, public_url FROM projects "
            "ORDER BY project_id"
        )
        return [ProjectRow(*r) for r in rows]

    # Seats ------------------------------------------------------------------------------
    def add_seat(
        self, seat_id: str, project_id: str, name: str, email: str = "", created_by: str = ""
    ) -> SeatRow:
        with self._write() as conn:
            conn.execute(
                "INSERT INTO seats (seat_id, project_id, name, email, created_at, created_by) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (seat_id) DO NOTHING",
                (seat_id, project_id, name, email, utc_iso(), created_by),
            )
        seat = self.seat(seat_id)
        assert seat is not None
        return seat

    def seat(self, seat_id: str) -> SeatRow | None:
        row = self._one(
            "SELECT seat_id, project_id, name, email, created_at, created_by, revoked_at, "
            "revoke_reason FROM seats WHERE seat_id = ?",
            (seat_id,),
        )
        return None if row is None else SeatRow(*row)

    def seats(self, project_id: str | None = None) -> list[SeatRow]:
        sql = (
            "SELECT seat_id, project_id, name, email, created_at, created_by, revoked_at, "
            "revoke_reason FROM seats"
        )
        params: tuple = ()
        if project_id is not None:
            sql += " WHERE project_id = ?"
            params = (project_id,)
        return [SeatRow(*r) for r in self._all(sql + " ORDER BY created_at, seat_id", params)]

    def revoke_seat(self, seat_id: str, by: str = "", reason: str = "") -> bool:
        """End a seat: its sessions and invitations stop working. Returns False when it was
        revoked already."""
        now = utc_iso()
        with self._write() as conn:
            cur = conn.execute(
                "UPDATE seats SET revoked_at = ?, revoked_by = ?, revoke_reason = ? "
                "WHERE seat_id = ? AND revoked_at IS NULL",
                (now, by, reason, seat_id),
            )
            conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE seat_id = ? AND revoked_at IS NULL",
                (now, seat_id),
            )
            conn.execute(
                "UPDATE invitations SET used_at = ? WHERE seat_id = ? AND used_at IS NULL",
                (now, seat_id),
            )
        return cur.rowcount > 0

    # Invitations and sessions -----------------------------------------------------------
    def create_invitation(self, seat_id: str, lifetime: float) -> str:
        token = tokens.new_secret()
        with self._write() as conn:
            conn.execute(
                "INSERT INTO invitations (token_hash, seat_id, expires_at, created_at) "
                "VALUES (?, ?, ?, ?)",
                (tokens.digest(token), seat_id, time.time() + lifetime, utc_iso()),
            )
        return token

    def invitation_seat(self, token: str) -> str | None:
        """The seat an unused, unexpired invitation is for, leaving it unused; else None."""
        row = self._one(
            "SELECT seat_id, expires_at, used_at FROM invitations WHERE token_hash = ?",
            (tokens.digest(token),),
        )
        if row is None or row[2] is not None or time.time() >= float(row[1]):
            return None
        return str(row[0])

    def use_invitation(self, token: str) -> str | None:
        """The seat an unused, unexpired invitation is for, marking it used; else None."""
        with self._write() as conn:
            row = conn.execute(
                "SELECT seat_id, expires_at, used_at FROM invitations WHERE token_hash = ?",
                (tokens.digest(token),),
            ).fetchone()
            if row is None or row[2] is not None or time.time() >= float(row[1]):
                return None
            conn.execute(
                "UPDATE invitations SET used_at = ? WHERE token_hash = ?",
                (utc_iso(), tokens.digest(token)),
            )
        return str(row[0])

    def create_session(self, session_id: str, seat_id: str, lifetime: float) -> str:
        refresh = tokens.new_secret()
        with self._write() as conn:
            conn.execute(
                "INSERT INTO sessions (session_id, seat_id, refresh_hash, refresh_expires_at, "
                "created_at) VALUES (?, ?, ?, ?, ?)",
                (session_id, seat_id, tokens.digest(refresh), time.time() + lifetime, utc_iso()),
            )
        return refresh

    def session_for_refresh(self, refresh_token: str) -> SessionRow | None:
        row = self._one(
            "SELECT session_id, seat_id, refresh_expires_at, revoked_at FROM sessions "
            "WHERE refresh_hash = ?",
            (tokens.digest(refresh_token),),
        )
        return None if row is None else SessionRow(str(row[0]), str(row[1]), float(row[2]), row[3])

    def session(self, session_id: str) -> SessionRow | None:
        row = self._one(
            "SELECT session_id, seat_id, refresh_expires_at, revoked_at FROM sessions "
            "WHERE session_id = ?",
            (session_id,),
        )
        return None if row is None else SessionRow(str(row[0]), str(row[1]), float(row[2]), row[3])

    # Uploads ----------------------------------------------------------------------------
    def add_upload(self, row: UploadRow) -> None:
        with self._write() as conn:
            conn.execute(
                "INSERT INTO uploads (upload_id, seat_id, target, purpose, name, path, sha256, "
                "size, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row.upload_id,
                    row.seat_id,
                    row.target,
                    row.purpose,
                    row.name,
                    row.path,
                    row.sha256,
                    row.size,
                    time.time(),
                ),
            )

    def upload(self, upload_id: str) -> UploadRow | None:
        row = self._one(
            "SELECT upload_id, seat_id, target, purpose, name, path, sha256, size FROM uploads "
            "WHERE upload_id = ?",
            (upload_id,),
        )
        return None if row is None else UploadRow(*row)

    def drop_upload(self, upload_id: str) -> None:
        with self._write() as conn:
            conn.execute("DELETE FROM uploads WHERE upload_id = ?", (upload_id,))

    def stale_uploads(self, older_than: float) -> list[UploadRow]:
        rows = self._all(
            "SELECT upload_id, seat_id, target, purpose, name, path, sha256, size FROM uploads "
            "WHERE created_at < ?",
            (time.time() - older_than,),
        )
        return [UploadRow(*r) for r in rows]

    # Audit ------------------------------------------------------------------------------
    def audit(
        self,
        *,
        method: str,
        path: str,
        status: int,
        outcome: str,
        project_id: str | None = None,
        seat_id: str | None = None,
        session_id: str | None = None,
        remote: str = "",
        action: str = "",
        target: str | None = None,
        detail: str = "",
    ) -> int:
        with self._write() as conn:
            cur = conn.execute(
                "INSERT INTO audit (at, project_id, seat_id, session_id, remote, method, path, "
                "action, target, status, outcome, detail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    utc_iso(),
                    project_id,
                    seat_id,
                    session_id,
                    remote,
                    method,
                    path[:2000],
                    action,
                    target,
                    status,
                    outcome,
                    detail[:2000],
                ),
            )
        return int(cur.lastrowid or 0)

    def audit_rows(
        self,
        *,
        project_id: str | None = None,
        seat_id: str | None = None,
        after: int = 0,
    ) -> list[dict[str, Any]]:
        sql = f"SELECT {', '.join(_AUDIT_COLUMNS)} FROM audit WHERE seq > ?"
        params: list[Any] = [after]
        if project_id is not None:
            sql += " AND project_id = ?"
            params.append(project_id)
        if seat_id is not None:
            sql += " AND seat_id = ?"
            params.append(seat_id)
        rows = self._all(sql + " ORDER BY seq", tuple(params))
        return [dict(zip_equal(_AUDIT_COLUMNS, r)) for r in rows]

    def export_audit(self, out, **filters: Any) -> int:
        """Write the audit rows as JSON lines to ``out`` (a text stream). Returns the count."""
        rows = self.audit_rows(**filters)
        for row in rows:
            out.write(json.dumps(row, sort_keys=True) + "\n")
        return len(rows)
