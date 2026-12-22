"""This machine's local files DB: ``<Local Cache Folder>/.tik-local/local.sqlite``.

It sits beside the files it describes, so moving or losing the folder moves or loses
both together. Standard library ``sqlite3`` only. Two tables:

- ``files``: one row per local copy (project id, record id, element role), with its
  project-relative path, size, modification time and sha256 when it was last recorded,
  the sha256 last sent to the studio, its state (``local``, ``sent``, ``pulled``) and
  when it was last used. It proves possession (a renamed machine still knows its own
  files) and tells a copy saved again after its send ("changed since sent").
- ``jobs``: the per-machine transfer queue (``tik_manager5.localization.queue``).
- ``pulls``: for a copy made available here from the studio, the studio file's size and
  modification time when it was copied, so a copy the studio has since replaced is never
  read in its place.

The DB is a cache of facts about local files, never the truth about the studio: the
records and the ``storage`` annotations are.
"""

from __future__ import annotations

import contextlib
import os
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tik_manager5.core import sqlite as sqlite3
from tik_manager5.localization.area import STATE_DIR

__all__ = ["DB_NAME", "FileRow", "LocalDB"]

DB_NAME = "local.sqlite"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    project_id TEXT NOT NULL,
    record_id TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    rel_path TEXT NOT NULL,
    size INTEGER,
    mtime_ns INTEGER,
    sha256 TEXT,
    sent_sha256 TEXT,
    state TEXT NOT NULL DEFAULT 'local',
    last_used REAL,
    PRIMARY KEY (project_id, record_id, role)
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    project_root TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,
    record_id TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'queued',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_try REAL NOT NULL DEFAULT 0,
    lease_owner TEXT,
    lease_until REAL,
    bytes_done INTEGER NOT NULL DEFAULT 0,
    bytes_total INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL,
    temps TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs (state, next_try);
CREATE TABLE IF NOT EXISTS pulls (
    project_id TEXT NOT NULL,
    record_id TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT '',
    origin_size INTEGER,
    origin_mtime_ns INTEGER,
    PRIMARY KEY (project_id, record_id, role)
);
"""


@dataclass(frozen=True)
class FileRow:
    project_id: str
    record_id: str
    role: str
    rel_path: str
    size: int | None
    mtime_ns: int | None
    sha256: str | None
    sent_sha256: str | None
    state: str
    last_used: float | None

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


class LocalDB:
    """The local files DB of one Local Cache Folder. Safe across threads and processes
    (each call opens its own short transaction; writers take ``BEGIN IMMEDIATE``)."""

    def __init__(self, folder: str | os.PathLike[str]):
        self.folder = Path(folder)
        self.path = self.folder / STATE_DIR / DB_NAME
        self._lock = threading.Lock()
        self._ready = False

    @contextlib.contextmanager
    def connect(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        if not self._ready:
            with self._lock:
                if not self._ready:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    conn = sqlite3.connect(str(self.path), timeout=30)
                    try:
                        conn.executescript(_SCHEMA)
                        _migrate(conn)
                        conn.commit()
                    finally:
                        conn.close()
                    self._ready = True
        conn = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            if write:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    yield conn
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
                conn.execute("COMMIT")
            else:
                yield conn
        finally:
            conn.close()

    # files ------------------------------------------------------------------------
    def record_file(
        self,
        project_id: str,
        record_id: str,
        rel_path: str,
        path: str | os.PathLike[str],
        *,
        role: str = "",
        sha256: str | None = None,
        sent_sha256: str | None = None,
        state: str | None = None,
    ) -> None:
        """Remember a local copy as it is now (its size and modification time)."""
        try:
            stat = os.stat(path)
            size, mtime = _size_of(Path(path), stat), stat.st_mtime_ns
        except OSError:
            size, mtime = None, None
        with self.connect(write=True) as conn:
            row = conn.execute(
                "SELECT * FROM files WHERE project_id=? AND record_id=? AND role=?",
                (project_id, record_id, role),
            ).fetchone()
            sent = sent_sha256 if sent_sha256 is not None else (row["sent_sha256"] if row else None)
            new_state = state or (row["state"] if row else "local")
            conn.execute(
                "INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    project_id,
                    record_id,
                    role,
                    rel_path,
                    size,
                    mtime,
                    sha256 if sha256 is not None else (row["sha256"] if row else None),
                    sent,
                    new_state,
                    time.time(),
                ),
            )

    def file(self, project_id: str, record_id: str, role: str = "") -> FileRow | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM files WHERE project_id=? AND record_id=? AND role=?",
                (project_id, record_id, role),
            ).fetchone()
        return FileRow(**dict(row)) if row else None

    def files(self, project_id: str | None = None) -> list[FileRow]:
        with self.connect() as conn:
            if project_id is None:
                rows = conn.execute("SELECT * FROM files ORDER BY project_id, rel_path")
            else:
                rows = conn.execute(
                    "SELECT * FROM files WHERE project_id=? ORDER BY rel_path", (project_id,)
                )
            return [FileRow(**dict(r)) for r in rows.fetchall()]

    def touch(self, project_id: str, record_id: str, role: str = "") -> None:
        with self.connect(write=True) as conn:
            conn.execute(
                "UPDATE files SET last_used=? WHERE project_id=? AND record_id=? AND role=?",
                (time.time(), project_id, record_id, role),
            )

    def forget(self, project_id: str, record_id: str, role: str | None = None) -> None:
        with self.connect(write=True) as conn:
            if role is None:
                conn.execute(
                    "DELETE FROM files WHERE project_id=? AND record_id=?", (project_id, record_id)
                )
            else:
                conn.execute(
                    "DELETE FROM files WHERE project_id=? AND record_id=? AND role=?",
                    (project_id, record_id, role),
                )

    def record_pull(
        self, project_id: str, record_id: str, role: str, origin: str | os.PathLike[str]
    ) -> None:
        """Remember the studio file a pulled copy was made from (its size and mtime)."""
        try:
            stat = os.stat(origin)
            size, mtime = _size_of(Path(origin), stat), stat.st_mtime_ns
        except OSError:
            size, mtime = None, None
        with self.connect(write=True) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO pulls VALUES (?,?,?,?,?)",
                (project_id, record_id, role, size, mtime),
            )

    def pulled_from(self, project_id: str, record_id: str, role: str = "") -> tuple | None:
        """``(origin size, origin mtime_ns)`` a pulled copy was made from, or None."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT origin_size, origin_mtime_ns FROM pulls WHERE project_id=? AND "
                "record_id=? AND role=?",
                (project_id, record_id, role),
            ).fetchone()
        return (row[0], row[1]) if row else None

    def forget_pull(self, project_id: str, record_id: str, role: str | None = None) -> None:
        with self.connect(write=True) as conn:
            if role is None:
                conn.execute(
                    "DELETE FROM pulls WHERE project_id=? AND record_id=?", (project_id, record_id)
                )
            else:
                conn.execute(
                    "DELETE FROM pulls WHERE project_id=? AND record_id=? AND role=?",
                    (project_id, record_id, role),
                )

    def changed_since_sent(
        self, project_id: str, record_id: str, path: str | os.PathLike[str], role: str = ""
    ) -> bool:
        """True when the local copy was saved again after it was sent: its size or
        modification time is not what it was when the send recorded it."""
        row = self.file(project_id, record_id, role)
        if row is None or row.sent_sha256 is None:
            return False
        try:
            stat = os.stat(path)
        except OSError:
            return False
        return (_size_of(Path(path), stat), stat.st_mtime_ns) != (row.size, row.mtime_ns)


def _migrate(conn: sqlite3.Connection) -> None:
    """Bring a DB made by an earlier build up to this schema (additive columns only)."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
    if "temps" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN temps TEXT NOT NULL DEFAULT ''")


def _size_of(path: Path, stat: os.stat_result) -> int:
    if path.is_dir():
        return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return stat.st_size
