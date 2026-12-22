"""``LocalCache``: a SQLite index over one project's records.

The cache is derived data. The store (records plus per-actor event logs) is the truth; the
cache only makes it fast to browse. Rules:

- It lives on local disk, never on the share, and is never shared between machines.
- It is never migrated. A schema mismatch or a corrupt file is deleted and rebuilt.
- ``refresh()`` catches up from the event logs using a per-actor high-water mark.
- ``rebuild()`` is the full recovery path: take event marks, then scan every record.
- Every write is an idempotent upsert, so seeing a record twice is harmless.
- Nothing is ever ordered by wall clock across machines. Work versions and publish versions
  order by their claimed number; annotations order by (actor, seq) within one actor only.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tik_manager5.cache.snapshot import (
    covered,
    read_snapshot,
    read_snapshot_marks,
    snapshot_path,
    write_snapshot,
)
from tik_manager5.core import sqlite as sqlite3
from tik_manager5.core.annotations import (
    AnnotationRef,
    Resolution,
    fallback_actor,
    is_annotation_field,
    pick_annotation,
    resolve_annotations,
    supersedes_of,
)
from tik_manager5.core.errors import RecordNotFound, RecordNotReady, SchemaTooNew
from tik_manager5.core.iters import zip_equal
from tik_manager5.core.metadata import FIELD_PREFIX, key_of
from tik_manager5.core.records import Record
from tik_manager5.core.scenes import pick_scene_work_version, scene_key
from tik_manager5.store.port import StorePort

__all__ = [
    "CACHE_SCHEMA_VERSION",
    "AnnotationRef",
    "LocalCache",
    "RefreshSummary",
    "pick_annotation",
]

log = logging.getLogger(__name__)

#: Bump whenever the table layout or the meaning of a column changes. A cache file with any
#: other version is deleted and rebuilt, never migrated.
CACHE_SCHEMA_VERSION = 6

#: Records read at once when catching up.
_FETCHERS = 8

#: Ids bound in one ``IN (...)`` query, under SQLITE_MAX_VARIABLE_NUMBER (999 on the older
#: sqlite builds Python 3.9 hosts bundle).
_IN_CHUNK = 500

#: Events a cache reads past the store's snapshot before it writes a new one.
SNAPSHOT_AFTER = 200

#: Annotation fields whose resolved value is materialized on the records table.
_MATERIALIZED_FIELDS = ("label", "deleted")

_SCHEMA = """
CREATE TABLE schema_version (version INTEGER NOT NULL);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE marks (actor TEXT PRIMARY KEY, seq INTEGER NOT NULL);
CREATE TABLE records (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    parent_id TEXT,
    schema_version INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    host TEXT NOT NULL,
    body_json TEXT NOT NULL,
    meta_json TEXT NOT NULL,
    actor TEXT NOT NULL,
    seq INTEGER,
    number INTEGER,
    label TEXT,
    deleted INTEGER NOT NULL DEFAULT 0,
    scene_key TEXT,
    work_version_id TEXT
);
CREATE INDEX records_parent_kind ON records (parent_id, kind);
CREATE INDEX records_kind ON records (kind);
CREATE INDEX records_scene_key ON records (scene_key) WHERE scene_key IS NOT NULL;
CREATE INDEX records_work_version ON records (work_version_id) WHERE work_version_id IS NOT NULL;
CREATE TABLE inputs (
    from_id TEXT NOT NULL,
    publish_version_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    PRIMARY KEY (from_id, publish_version_id)
);
CREATE INDEX inputs_publish_version ON inputs (publish_version_id);
CREATE TABLE annotations (
    id TEXT PRIMARY KEY,
    target_id TEXT NOT NULL,
    field TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    actor TEXT NOT NULL,
    seq INTEGER,
    value_json TEXT NOT NULL,
    supersedes_json TEXT NOT NULL
);
CREATE INDEX annotations_target_field ON annotations (target_id, field);
CREATE INDEX annotations_field ON annotations (field, target_id);
CREATE TABLE pending (
    record_id TEXT PRIMARY KEY,
    actor TEXT NOT NULL,
    seq INTEGER NOT NULL,
    reason TEXT NOT NULL,
    attempts INTEGER NOT NULL
);
"""

_RECORD_COLUMNS = (
    "id, kind, parent_id, schema_version, created_by, created_at, host, body_json, meta_json"
)


def _close_quietly(conn: sqlite3.Connection) -> None:
    try:
        conn.close()
    except sqlite3.Error:  # pragma: no cover - best effort
        pass


@dataclass(frozen=True)
class RefreshSummary:
    """What one ``refresh()`` or ``rebuild()`` did."""

    new_records: int = 0
    events: int = 0
    pending: int = 0
    dropped: int = 0
    rebuilt: bool = False
    from_snapshot: bool = False


def _number(record: Record) -> int | None:
    if record.kind not in ("work_version", "publish_version"):
        return None
    value = record.body.get("number")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _base_label(record: Record) -> str | None:
    name = record.body.get("name")
    return name if isinstance(name, str) else None


def _scene_key(record: Record) -> str | None:
    path = record.body.get("scene_path") if record.kind == "work_version" else None
    return scene_key(path) if isinstance(path, str) else None


def _work_version_id(record: Record) -> str | None:
    value = record.body.get("work_version_id") if record.kind == "publish_version" else None
    return value if isinstance(value, str) and value else None


def _dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _row_to_record(row: Sequence[Any]) -> Record:
    return Record.from_dict(
        {
            "id": row[0],
            "kind": row[1],
            "parent_id": row[2],
            "schema_version": row[3],
            "created_by": row[4],
            "created_at": row[5],
            "host": row[6],
            "body": json.loads(row[7]),
            "meta": json.loads(row[8]),
        }
    )


class LocalCache:
    """A SQLite index over one store. Thread-safe: one connection per thread, one write lock.

    A new, reset or half-built cache rebuilds itself on the first ``refresh()``.
    """

    def __init__(
        self,
        path: str | Path,
        store: StorePort,
        *,
        max_missing_attempts: int = 5,
        snapshots: bool = False,
    ):
        """``snapshots``: build from the store's index snapshot when there is one, and write
        one when this cache has read enough events past it (``tik_manager5.cache.snapshot``).
        """
        self._path = Path(path)
        self._store = store
        self._max_missing = max_missing_attempts
        self._write_lock = threading.RLock()
        # Refreshes begun so far, and what the last finished one found (see ``refresh``).
        self._refreshes = 0
        self._last_refresh: RefreshSummary | None = None
        self._snapshots = snapshots and snapshot_path(store) is not None
        # Events the snapshot on the share has read, as far as this cache knows (None: not
        # looked yet), and the thread writing a new one.
        self._snapshot_covered: int | None = None
        self._snapshot_thread: threading.Thread | None = None
        self._local = threading.local()
        # Every open connection with the thread it belongs to (one per thread, see ``_conn``).
        self._conns: list[tuple[threading.Thread, sqlite3.Connection]] = []
        self._conns_lock = threading.Lock()
        # Whether this cache was checked against the project on disk (see ``_same_project``).
        self._checked = False
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._open_or_reset()

    # Connection handling --------------------------------------------------
    @property
    def path(self) -> Path:
        return self._path

    @property
    def store(self) -> StorePort:
        """The store this cache indexes."""
        return self._store

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self._path, timeout=30.0, isolation_level=None, check_same_thread=False
        )
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.Error:
            # A corrupt file fails here. Close the handle, or Windows refuses to delete the file.
            conn.close()
            raise
        return conn

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._connect()
            self._local.conn = conn
            with self._conns_lock:
                # A thread that has ended can never reach its connection again, so close it
                # here. A server that starts a thread per request (the sidecar) otherwise
                # leaks two file handles per request until ``close``.
                live = []
                for thread, old in self._conns:
                    if thread.is_alive():
                        live.append((thread, old))
                    else:
                        _close_quietly(old)
                live.append((threading.current_thread(), conn))
                self._conns = live
        return conn

    def close(self) -> None:
        self.wait_for_snapshot()
        with self._conns_lock:
            for _thread, conn in self._conns:
                _close_quietly(conn)
            self._conns.clear()
        self._local = threading.local()

    def __enter__(self) -> LocalCache:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _open_or_reset(self) -> None:
        reason = self._check_file()
        if reason is None:
            return
        if self._path.exists():
            log.info("local cache %s: %s; deleting and rebuilding", self._path, reason)
        self.close()
        for suffix in ("", "-wal", "-shm", "-journal"):
            Path(str(self._path) + suffix).unlink(missing_ok=True)
        conn = self._conn()
        conn.executescript(_SCHEMA)
        conn.execute("INSERT INTO schema_version (version) VALUES (?)", (CACHE_SCHEMA_VERSION,))
        conn.execute("INSERT INTO meta (key, value) VALUES ('complete', '0')")

    def _check_file(self) -> str | None:
        """None if the file is a usable cache of this schema version, else why not."""
        if not self._path.exists():
            return "missing"
        try:
            conn = self._conn()
            row = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'"
            ).fetchone()
            if row is None:
                return "no schema_version table"
            versions = [r[0] for r in conn.execute("SELECT version FROM schema_version")]
            if versions != [CACHE_SCHEMA_VERSION]:
                return f"schema version {versions} != {CACHE_SCHEMA_VERSION}"
        except sqlite3.DatabaseError as exc:
            return f"unreadable ({exc})"
        return None

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            conn = self._conn()
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")

    # State ---------------------------------------------------------------
    @property
    def is_built(self) -> bool:
        return self._complete(self._conn())

    def marks(self) -> dict[str, int]:
        """The per-actor high-water marks: the last event seq read from each actor."""
        return dict(self._conn().execute("SELECT actor, seq FROM marks").fetchall())

    def pending(self) -> dict[str, str]:
        """Records named by events but not yet readable, with the reason."""
        return dict(self._conn().execute("SELECT record_id, reason FROM pending").fetchall())

    # Catch-up ------------------------------------------------------------
    def refresh(self) -> RefreshSummary:
        """Read events past the high-water marks and index the records they name.

        Records that are half-written (``RecordNotReady``) stay pending and are retried on
        the next refresh. Records not visible yet (``RecordNotFound``, a sync lag) are
        retried too, and given up on after ``max_missing_attempts`` refreshes.

        Threads that ask while one runs share the next one: a refresh that began after this
        call did has read everything this one would, so its summary is returned instead of
        reading the share again (the hub's panels all refresh at once).
        """
        asked = self._refreshes
        with self._write_lock:
            if self._refreshes > asked and self._last_refresh is not None:
                return self._last_refresh
            self._refreshes += 1
            self._last_refresh = None
            summary = self._refresh()
            self._last_refresh = summary
            return summary

    def _refresh(self) -> RefreshSummary:
        # The write lock orders this process only. The hub and every DCC on a workstation
        # share one cache file, so the share is read before ``BEGIN IMMEDIATE``: another
        # process waits on that transaction for 30 s at most, and a scan or an SMB stall
        # can take longer.
        with self._write_lock:
            loaded = None
            if not self._checked:
                self._checked = True
                if self.is_built and not self._same_project():
                    log.info("local cache %s: the project on disk was replaced", self._path)
                    with self._write() as conn:
                        self._clear(conn)
            if not self.is_built:
                loaded = self._load_snapshot() if self._snapshots else None
                if loaded is None:
                    summary = self._rebuild(unless_built=True)
                    if summary is not None:
                        self._maybe_write_snapshot()
                        return summary
                    # Another process built the file meanwhile: catch up from its marks.
            marks = self.marks()
            events = self._store.read_events(after=marks)
            wanted: dict[str, tuple[str, int]] = {}
            for event in events:
                if event.seq > marks.get(event.actor, 0):
                    marks[event.actor] = event.seq
                if event.type == "record.created" and event.record_id:
                    wanted[event.record_id] = (event.actor, event.seq)
            # Upserts are idempotent and marks only move forward, so reading the pending
            # rows and the records outside the write transaction is safe.
            todo = {
                rid: (actor, seq, n)
                for rid, actor, seq, n in self._conn().execute(
                    "SELECT record_id, actor, seq, attempts FROM pending"
                )
            }
            for rid, (actor, seq) in wanted.items():
                todo[rid] = (actor, seq, todo[rid][2] if rid in todo else 0)
            fetched = self._prefetch(self._unindexed(todo))
            with self._write() as conn:
                new, dropped, dirty = self._fetch_and_index(conn, todo, fetched)
                self._recompute(conn, dirty)
                self._add_dropped(conn, dropped)
                self._save_marks(conn, marks)
                pending = conn.execute("SELECT COUNT(*) FROM pending").fetchone()[0]
            self._maybe_write_snapshot()
            return RefreshSummary(
                new_records=new + (loaded or 0),
                events=len(events),
                pending=pending,
                dropped=dropped,
                rebuilt=loaded is not None,
                from_snapshot=loaded is not None,
            )

    def rebuild(self) -> RefreshSummary:
        """Clear everything and index every record in the store.

        Event marks are taken before the scan, so anything written during the scan is
        either found by the scan or read again by the next refresh (and upserted twice,
        harmlessly). Records that events name but the scan missed go pending.
        """
        summary = self._rebuild(unless_built=False)
        assert summary is not None
        return summary

    def _rebuild(self, *, unless_built: bool) -> RefreshSummary | None:
        """``rebuild``, reading the whole share before the write transaction begins.

        ``unless_built``: give up (None) when the cache is built already, or becomes built
        by another process while this one scans; the caller then refreshes from its marks.
        """
        with self._write_lock:
            if unless_built and self.is_built:
                return None
            events = self._store.read_events()
            marks: dict[str, int] = {}
            named: dict[str, tuple[str, int]] = {}
            for event in events:
                marks[event.actor] = max(marks.get(event.actor, 0), event.seq)
                if event.type == "record.created" and event.record_id:
                    named[event.record_id] = (event.actor, event.seq)
            records = list(self._store.iter_records(skip_unreadable=True))
            seen = {record.id for record in records}
            missing = {
                rid: (actor, seq, 0) for rid, (actor, seq) in named.items() if rid not in seen
            }
            fetched = self._prefetch(list(missing))
            with self._write() as conn:
                if unless_built and self._complete(conn):
                    return None
                self._clear(conn)
                for record in records:
                    self._upsert(conn, record, named.get(record.id))
                new, dropped, _ = self._fetch_and_index(conn, missing, fetched)
                targets = [
                    r[0]
                    for r in conn.execute(
                        "SELECT DISTINCT target_id FROM annotations WHERE field IN (?, ?)",
                        _MATERIALIZED_FIELDS,
                    )
                ]
                self._recompute(conn, targets)
                self._save_marks(conn, marks)
                self._add_dropped(conn, dropped)
                conn.execute("UPDATE meta SET value='1' WHERE key='complete'")
                pending = conn.execute("SELECT COUNT(*) FROM pending").fetchone()[0]
            return RefreshSummary(
                new_records=len(seen) + new,
                events=len(events),
                pending=pending,
                dropped=dropped,
                rebuilt=True,
            )

    def _same_project(self, ids: Iterable[str] | None = None) -> bool:
        """False when a project record this cache has (or ``ids``) is gone from disk.

        The cache file is named by the project's path, so a project deleted and made again
        at the same path finds the old project's cache (and the old snapshot's index can be
        copied into the new project's). Its project record is the first record ever
        written, so if it is not on disk this is another project: one read, once per open.
        A record not readable yet (half-written, still syncing) counts as there.
        """
        if ids is None:
            query = "SELECT id FROM records WHERE kind='project'"
            ids = [r[0] for r in self._conn().execute(query)]
        for record_id in ids:
            try:
                self._store.get_record(record_id)
            except RecordNotFound:
                return False
            except RecordNotReady:
                continue
        return True

    @staticmethod
    def _complete(conn: sqlite3.Connection) -> bool:
        row = conn.execute("SELECT value FROM meta WHERE key='complete'").fetchone()
        return row is not None and row[0] == "1"

    @staticmethod
    def _clear(conn: sqlite3.Connection) -> None:
        conn.execute("UPDATE meta SET value='0' WHERE key='complete'")
        conn.execute("DELETE FROM meta WHERE key='dropped'")
        for table in ("records", "inputs", "annotations", "pending", "marks"):
            conn.execute(f"DELETE FROM {table}")

    @staticmethod
    def _add_dropped(conn: sqlite3.Connection, dropped: int) -> None:
        """Count records given up on since the build: such a cache writes no snapshot."""
        if dropped:
            conn.execute(
                "INSERT INTO meta (key, value) VALUES ('dropped', ?) ON CONFLICT(key) "
                "DO UPDATE SET value=CAST(CAST(value AS INTEGER) + ? AS TEXT)",
                (str(dropped), dropped),
            )

    # Snapshot --------------------------------------------------------------
    def _load_snapshot(self) -> int | None:
        """Build from the store's snapshot; the records loaded, or None when there is none
        (or another process built the cache while this one read it).

        The caller then catches up from the events past the snapshot's marks.
        """
        path = snapshot_path(self._store)
        snap = read_snapshot(path) if path is not None else None
        if snap is None:
            self._snapshot_covered = -1  # none, or not whole: the scan writes a new one
            return None
        records: list[tuple[Record, tuple[str, int] | None]] = []
        skipped = 0
        for data, actor, seq in snap.entries:
            try:
                record = Record.from_dict(data)
            except SchemaTooNew as exc:
                log.warning("local cache: skipping %s: %s", data.get("id"), exc)
                skipped += 1
                continue
            except (KeyError, TypeError, ValueError):
                log.warning("local cache: snapshot %s is damaged; scanning instead", path)
                return None
            records.append((record, (actor, seq) if actor is not None else None))
        if not self._same_project(r.id for r, _ in records if r.kind == "project"):
            # Written from a cache of a project that was here before: scan instead, and the
            # scan writes a new snapshot over it.
            log.warning("local cache: snapshot %s is of another project; scanning", path)
            self._snapshot_covered = -1
            return None
        with self._write() as conn:
            if self._complete(conn):
                return None  # built by another process meanwhile
            self._clear(conn)
            for record, event in records:
                self._upsert(conn, record, event)
            targets = [
                r[0]
                for r in conn.execute(
                    "SELECT DISTINCT target_id FROM annotations WHERE field IN (?, ?)",
                    _MATERIALIZED_FIELDS,
                )
            ]
            self._recompute(conn, targets)
            self._save_marks(conn, snap.marks)
            self._add_dropped(conn, skipped)
            conn.execute("UPDATE meta SET value='1' WHERE key='complete'")
        self._snapshot_covered = covered(snap.marks)
        return len(records)

    def _maybe_write_snapshot(self) -> None:
        """Write a new snapshot in the background when this cache has read
        ``SNAPSHOT_AFTER`` events more than the one on the share (or there is none)."""
        if not self._snapshots:
            return
        known = self._snapshot_covered
        if known is not None and known >= 0 and covered(self.marks()) - known < SNAPSHOT_AFTER:
            return
        thread = self._snapshot_thread
        if thread is not None and thread.is_alive():
            return
        if not self._snapshot_ready(self._conn()):
            return
        thread = threading.Thread(target=self._write_snapshot, name="tik-snapshot", daemon=True)
        self._snapshot_thread = thread
        thread.start()

    def snapshot_running(self) -> bool:
        """True while a snapshot is being written to the share."""
        thread = self._snapshot_thread
        return thread is not None and thread.is_alive()

    def wait_for_snapshot(self, timeout: float | None = None) -> None:
        """Wait for a snapshot being written (tests, and before closing)."""
        thread = self._snapshot_thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    def _write_snapshot(self) -> None:
        path = snapshot_path(self._store)
        if path is None:
            return
        try:
            if self._snapshot_covered is None:
                theirs = read_snapshot_marks(path)
                self._snapshot_covered = -1 if theirs is None else covered(theirs)
            conn = self._connect()  # its own read transaction: one consistent view
            try:
                conn.execute("BEGIN")
                if not self._snapshot_ready(conn):
                    return
                marks = dict(conn.execute("SELECT actor, seq FROM marks").fetchall())
                known = self._snapshot_covered
                if known >= 0 and covered(marks) - known < SNAPSHOT_AFTER:
                    return
                entries = [
                    (
                        _row_to_record(row[:9]).to_dict(),
                        row[9] if row[10] is not None else None,
                        row[10],
                    )
                    for row in conn.execute(
                        f"SELECT {_RECORD_COLUMNS}, actor, seq FROM records ORDER BY id"
                    )
                ]
                conn.execute("COMMIT")
            finally:
                conn.close()
            write_snapshot(path, marks, entries)
            self._snapshot_covered = covered(marks)
        except Exception as exc:  # a read-only share, a busy file: the next refresh retries
            log.info("local cache: no snapshot written (%s)", exc)

    @staticmethod
    def _snapshot_ready(conn: sqlite3.Connection) -> bool:
        """True when every record an event up to the marks names is in the cache."""
        complete = conn.execute("SELECT value FROM meta WHERE key='complete'").fetchone()
        dropped = conn.execute("SELECT value FROM meta WHERE key='dropped'").fetchone()
        pending = conn.execute("SELECT COUNT(*) FROM pending").fetchone()[0]
        return bool(complete and complete[0] == "1" and not dropped and not pending)

    def add(self, record: Record, event: tuple[str, int] | None = None) -> None:
        """Index a record this process just wrote, without waiting for ``refresh()``.

        ``event`` is the ``(actor, seq)`` of its ``record.created`` event. Marks are not
        advanced: the next refresh reads that event again and only re-attaches it. A cache
        that is not built yet ignores the call; its first refresh rebuilds and finds the record.
        """
        with self._write_lock:
            if not self.is_built:
                return
            with self._write() as conn:
                self._upsert(conn, record, event)
                dirty = {record.id}
                if record.kind == "annotation" and record.parent_id:
                    dirty.add(record.parent_id)
                self._recompute(conn, dirty)

    def _fetch_and_index(
        self,
        conn: sqlite3.Connection,
        todo: Mapping[str, tuple[str, int, int]],
        fetched: Mapping[str, Record | BaseException],
    ) -> tuple[int, int, set[str]]:
        """Index ``todo`` from ``fetched`` (``_prefetch``): no share reads, since the caller
        holds the write transaction."""
        new = dropped = 0
        dirty: set[str] = set()
        for rid, (actor, seq, attempts) in todo.items():
            if self._learn_event(conn, rid, actor, seq, dirty):
                conn.execute("DELETE FROM pending WHERE record_id=?", (rid,))
                continue
            try:
                got = fetched.get(rid)
                if got is None:
                    # Indexed when fetched, gone since (another process rebuilt): retry later.
                    self._set_pending(conn, rid, actor, seq, "not_ready", attempts)
                    continue
                if isinstance(got, BaseException):
                    raise got
                record = got
            except RecordNotReady:
                self._set_pending(conn, rid, actor, seq, "not_ready", attempts + 1)
                continue
            except RecordNotFound:
                if attempts + 1 >= self._max_missing:
                    log.warning(
                        "local cache: record %s (event %s#%d) still missing after %d "
                        "refreshes; giving up until the next rebuild",
                        rid,
                        actor,
                        seq,
                        attempts + 1,
                    )
                    conn.execute("DELETE FROM pending WHERE record_id=?", (rid,))
                    dropped += 1
                else:
                    self._set_pending(conn, rid, actor, seq, "not_found", attempts + 1)
                continue
            except SchemaTooNew as exc:
                log.warning("local cache: skipping %s: %s", rid, exc)
                conn.execute("DELETE FROM pending WHERE record_id=?", (rid,))
                dropped += 1
                continue
            self._upsert(conn, record, (actor, seq))
            conn.execute("DELETE FROM pending WHERE record_id=?", (rid,))
            dirty.add(record.id)
            if record.kind == "annotation" and record.parent_id:
                dirty.add(record.parent_id)
            new += 1
        return new, dropped, dirty

    def _unindexed(self, ids: Iterable[str]) -> list[str]:
        conn = self._conn()
        return [
            rid
            for rid in ids
            if conn.execute("SELECT 1 FROM records WHERE id=?", (rid,)).fetchone() is None
        ]

    def _prefetch(self, ids: Sequence[str]) -> dict[str, Record | BaseException]:
        """Read the records ``ids`` names, side by side: catching up after a snapshot or a
        busy hour reads many, and on a share each read waits. Called outside any write
        transaction."""

        def get(rid: str) -> Record | BaseException:
            try:
                return self._store.get_record(rid)
            except (RecordNotReady, RecordNotFound, SchemaTooNew) as exc:
                return exc

        if len(ids) < 2:
            return {rid: get(rid) for rid in ids}
        with ThreadPoolExecutor(max_workers=_FETCHERS, thread_name_prefix="tik-fetch") as pool:
            return dict(zip_equal(ids, pool.map(get, ids)))

    def _learn_event(
        self, conn: sqlite3.Connection, rid: str, actor: str, seq: int, dirty: set[str]
    ) -> bool:
        """Attach an event's (actor, seq) to a record already indexed. False if not indexed.

        Records are write-once, so a record already in the cache is never fetched again.
        """
        row = conn.execute("SELECT kind, parent_id FROM records WHERE id=?", (rid,)).fetchone()
        if row is None:
            return False
        conn.execute("UPDATE records SET actor=?, seq=? WHERE id=?", (actor, seq, rid))
        if row[0] == "annotation":
            conn.execute("UPDATE annotations SET actor=?, seq=? WHERE id=?", (actor, seq, rid))
            if row[1]:
                dirty.add(row[1])
        return True

    @staticmethod
    def _set_pending(
        conn: sqlite3.Connection, rid: str, actor: str, seq: int, reason: str, attempts: int
    ) -> None:
        conn.execute(
            "INSERT INTO pending (record_id, actor, seq, reason, attempts) VALUES (?,?,?,?,?) "
            "ON CONFLICT(record_id) DO UPDATE SET actor=excluded.actor, seq=excluded.seq, "
            "reason=excluded.reason, attempts=excluded.attempts",
            (rid, actor, seq, reason, attempts),
        )

    @staticmethod
    def _save_marks(conn: sqlite3.Connection, marks: Mapping[str, int]) -> None:
        conn.executemany(
            "INSERT INTO marks (actor, seq) VALUES (?, ?) "
            "ON CONFLICT(actor) DO UPDATE SET seq=MAX(seq, excluded.seq)",
            list(marks.items()),
        )

    def _upsert(
        self, conn: sqlite3.Connection, record: Record, event: tuple[str, int] | None
    ) -> None:
        """Insert or re-insert a record. Idempotent; an event's (actor, seq) is never lost."""
        if event is not None:
            actor, seq = event
        else:
            actor, seq = fallback_actor(record.created_by, record.host), None
        label = _base_label(record)
        conn.execute(
            "INSERT INTO records (id, kind, parent_id, schema_version, created_by, created_at, "
            "host, body_json, meta_json, actor, seq, number, label, scene_key, work_version_id) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET "
            "actor=CASE WHEN excluded.seq IS NULL THEN records.actor ELSE excluded.actor END, "
            "seq=COALESCE(excluded.seq, records.seq)",
            (
                record.id,
                record.kind,
                record.parent_id,
                record.schema_version,
                record.created_by,
                record.created_at,
                record.host,
                _dumps(record.body),
                _dumps(record.meta),
                actor,
                seq,
                _number(record),
                label,
                _scene_key(record),
                _work_version_id(record),
            ),
        )
        if record.kind in ("work_version", "publish_version"):
            conn.execute("DELETE FROM inputs WHERE from_id=?", (record.id,))
            inputs = record.body.get("inputs") or []
            conn.executemany(
                "INSERT OR IGNORE INTO inputs (from_id, publish_version_id, position) "
                "VALUES (?,?,?)",
                [(record.id, pid, i) for i, pid in enumerate(inputs) if isinstance(pid, str)],
            )
        if record.kind == "annotation" and record.parent_id:
            conn.execute(
                "INSERT INTO annotations (id, target_id, field, created_by, created_at, actor, "
                "seq, value_json, supersedes_json) VALUES (?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET "
                "actor=CASE WHEN excluded.seq IS NULL THEN annotations.actor "
                "ELSE excluded.actor END, seq=COALESCE(excluded.seq, annotations.seq)",
                (
                    record.id,
                    record.parent_id,
                    str(record.body.get("field", "")),
                    record.created_by,
                    record.created_at,
                    actor,
                    seq,
                    _dumps(record.body.get("value")),
                    _dumps(list(supersedes_of(record.body))),
                ),
            )

    def _recompute(self, conn: sqlite3.Connection, ids: Iterable[str]) -> None:
        """Refresh the materialized label and deleted flag of ``ids``."""
        for rid in ids:
            row = conn.execute("SELECT body_json FROM records WHERE id=?", (rid,)).fetchone()
            if row is None:
                continue  # an annotation whose target is not indexed yet
            (body_json,) = row
            label_ann = self._resolution(conn, rid, "label").winner
            if label_ann is not None and isinstance(label_ann.value, str):
                label = label_ann.value
            else:
                name = json.loads(body_json).get("name")
                label = name if isinstance(name, str) else None
            deleted_ann = self._resolution(conn, rid, "deleted").winner
            deleted = 1 if deleted_ann is not None and deleted_ann.value is True else 0
            conn.execute("UPDATE records SET label=?, deleted=? WHERE id=?", (label, deleted, rid))

    # Annotation reads ----------------------------------------------------
    @staticmethod
    def _annotation_rows(
        conn: sqlite3.Connection, target_id: str, field: str
    ) -> list[AnnotationRef]:
        return [
            AnnotationRef(r[0], r[1], r[2], r[3], r[4], json.loads(r[5]), tuple(json.loads(r[6])))
            for r in conn.execute(
                "SELECT id, created_by, created_at, actor, seq, value_json, supersedes_json "
                "FROM annotations WHERE target_id=? AND field=?",
                (target_id, field),
            )
        ]

    def _resolution(self, conn: sqlite3.Connection, target_id: str, field: str) -> Resolution:
        return resolve_annotations(self._annotation_rows(conn, target_id, field))

    # Queries -------------------------------------------------------------
    def _records(self, sql: str, params: Sequence[Any] = ()) -> list[Record]:
        return [_row_to_record(r) for r in self._conn().execute(sql, params)]

    def get(self, record_id: str) -> Record | None:
        found = self._records(f"SELECT {_RECORD_COLUMNS} FROM records WHERE id=?", (record_id,))
        return found[0] if found else None

    def annotation_targets(self, field: str) -> set[str]:
        """Ids of the records with at least one annotation of ``field``."""
        rows = self._conn().execute(
            "SELECT DISTINCT target_id FROM annotations WHERE field=?", (field,)
        )
        return {r[0] for r in rows}

    def event_of(self, record_id: str) -> tuple[str, int | None]:
        """(actor, seq) of the record's ``record.created`` event; the actor is
        ``created_by@host`` and seq None when no event named it."""
        row = (
            self._conn()
            .execute("SELECT actor, seq FROM records WHERE id=?", (record_id,))
            .fetchone()
        )
        if row is None:
            raise KeyError(record_id)
        return str(row[0]), None if row[1] is None else int(row[1])

    def records(self, kind: str | None = None, include_deleted: bool = True) -> list[Record]:
        """Every indexed record, optionally of one kind, ordered by id."""
        sql = f"SELECT {_RECORD_COLUMNS} FROM records WHERE 1=1"
        params: list[Any] = []
        if kind is not None:
            sql += " AND kind=?"
            params.append(kind)
        if not include_deleted:
            sql += " AND deleted=0"
        return self._records(sql + " ORDER BY id", params)

    def count(self) -> int:
        """How many records are indexed, deleted ones included (``len(records())``)."""
        return int(self._conn().execute("SELECT COUNT(*) FROM records").fetchone()[0])

    def children(
        self, parent_id: str, kind: str | None = None, include_deleted: bool = False
    ) -> list[Record]:
        """Direct children, ordered by id. Annotations are left out unless asked for by kind."""
        sql = f"SELECT {_RECORD_COLUMNS} FROM records WHERE parent_id=?"
        params: list[Any] = [parent_id]
        if kind is None:
            sql += " AND kind != 'annotation'"
        else:
            sql += " AND kind=?"
            params.append(kind)
        if not include_deleted:
            sql += " AND deleted=0"
        return self._records(sql + " ORDER BY id", params)

    def label(self, record_id: str) -> str | None:
        """The resolved ``label`` annotation, else ``body.name``; None if unknown."""
        row = self._conn().execute("SELECT label FROM records WHERE id=?", (record_id,)).fetchone()
        return row[0] if row else None

    def is_deleted(self, record_id: str) -> bool:
        row = (
            self._conn().execute("SELECT deleted FROM records WHERE id=?", (record_id,)).fetchone()
        )
        return bool(row and row[0])

    def _get_all(self, ids: Iterable[str]) -> list[Record]:
        out = []
        for rid in ids:
            record = self.get(rid)
            if record is not None:
                out.append(record)
        return out

    def annotations(self, target_id: str, field: str) -> list[Record]:
        """Every actor's latest annotation of ``field`` on the target, the winner first.

        Then any competing heads, then the superseded ones (see ``pick_annotation``).
        """
        rows = self._annotation_rows(self._conn(), target_id, field)
        return self._get_all(a.id for a in pick_annotation(rows))

    def conflicts(self, target_id: str, field: str) -> list[Record]:
        """Concurrent heads of ``field`` (winner first), or [] when there is no conflict."""
        res = self._resolution(self._conn(), target_id, field)
        return self._get_all(a.id for a in res.heads) if res.conflicted else []

    def conflicted_fields(self, target_ids: Iterable[str] | None = None) -> list[tuple[str, str]]:
        """Every (target id, annotation field) with competing heads, sorted; only
        ``target_ids``' when given (None: the whole project).

        Only fields written by two or more actors can conflict, so only those are resolved.
        """
        conn = self._conn()
        if target_ids is None:
            rows = conn.execute(
                "SELECT target_id, field FROM annotations GROUP BY target_id, field "
                "HAVING COUNT(DISTINCT actor) > 1 ORDER BY target_id, field"
            ).fetchall()
        else:
            ids = sorted(set(target_ids))
            rows = []
            for start in range(0, len(ids), _IN_CHUNK):
                chunk = ids[start : start + _IN_CHUNK]
                rows += conn.execute(
                    "SELECT target_id, field FROM annotations "
                    f"WHERE target_id IN ({','.join('?' * len(chunk))}) "
                    "GROUP BY target_id, field HAVING COUNT(DISTINCT actor) > 1",
                    chunk,
                ).fetchall()
            rows.sort()
        return [
            (t, f)
            for t, f in rows
            if is_annotation_field(f) and self._resolution(conn, t, f).conflicted
        ]

    def metadata_keys(self, target_id: str) -> list[str]:
        """Keys of the ``metadata.<key>`` annotations on the target, sorted."""
        rows = self._conn().execute(
            "SELECT DISTINCT field FROM annotations WHERE target_id=? AND substr(field, 1, ?) = ?",
            (target_id, len(FIELD_PREFIX), FIELD_PREFIX),
        )
        return sorted(k for (f,) in rows if (k := key_of(f)) is not None)

    def annotated_fields(self, target_id: str, prefix: str) -> list[str]:
        """Fields starting with ``prefix`` with an annotation on the target, sorted."""
        rows = self._conn().execute(
            "SELECT DISTINCT field FROM annotations WHERE target_id=? AND substr(field, 1, ?) = ?",
            (target_id, len(prefix), prefix),
        )
        return sorted(f for (f,) in rows)

    def resolve(self, target_id: str, field: str, default: Any = None) -> Any:
        """The one value of ``field`` (latest change wins), or ``default``."""
        winner = self._resolution(self._conn(), target_id, field).winner
        return default if winner is None else winner.value

    def _numbered(self, parent_id: str, kind: str, include_deleted: bool) -> list[Record]:
        sql = f"SELECT {_RECORD_COLUMNS} FROM records WHERE parent_id=? AND kind=?"
        if not include_deleted:
            sql += " AND deleted=0"
        return self._records(sql + " ORDER BY number IS NULL, number, id", (parent_id, kind))

    def work_versions(self, work_id: str, include_deleted: bool = False) -> list[Record]:
        """A work's work versions ordered by claimed ``body.number`` (then id, for duplicates)."""
        return self._numbered(work_id, "work_version", include_deleted)

    def latest_work_version(self, work_id: str, include_deleted: bool = False) -> Record | None:
        """The work version with the highest claimed number. Never read from the pointer."""
        sql = f"SELECT {_RECORD_COLUMNS} FROM records WHERE parent_id=? AND kind='work_version'"
        if not include_deleted:
            sql += " AND deleted=0"
        found = self._records(
            sql + " AND number IS NOT NULL ORDER BY number DESC, id DESC LIMIT 1", (work_id,)
        )
        return found[0] if found else None

    def publish_versions(self, publish_id: str, include_deleted: bool = False) -> list[Record]:
        """A publish's publish versions ordered by claimed ``body.number``."""
        return self._numbered(publish_id, "publish_version", include_deleted)

    def work_version_by_scene_path(self, rel_path: str) -> Record | None:
        """The live work version whose ``scene_path`` matches ``rel_path`` (see ``scene_key``)."""
        found = self._records(
            f"SELECT {_RECORD_COLUMNS} FROM records "
            "WHERE scene_key=? AND kind='work_version' AND deleted=0",
            (scene_key(rel_path),),
        )
        return pick_scene_work_version(rel_path, found)

    def publish_versions_of_work_version(self, work_version_id: str) -> list[Record]:
        """Publish versions made from a work version, deleted ones included, ordered by id."""
        return self._records(
            f"SELECT {_RECORD_COLUMNS} FROM records "
            "WHERE work_version_id=? AND kind='publish_version' ORDER BY id",
            (work_version_id,),
        )

    def consumers_of(self, publish_version_id: str) -> list[Record]:
        """Work versions and publish versions whose ``inputs`` list ``publish_version_id``,
        ordered by id."""
        return self._records(
            f"SELECT {', '.join('r.' + c.strip() for c in _RECORD_COLUMNS.split(','))} "
            "FROM inputs i JOIN records r ON r.id = i.from_id WHERE i.publish_version_id=? "
            "ORDER BY r.id",
            (publish_version_id,),
        )
