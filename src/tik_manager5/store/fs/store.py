"""``FileStore``: the Phase 1 store on a plain folder (local disk, SMB/NFS share, sync folder).

Layout under the metadata root (by default ``<project>/.tik/``)::

    records/<yyyy-mm>/<xx>/<id>.json         write-once records; yyyy-mm from the UUIDv7
                                             timestamp, xx = last two hex chars of the id
    claims/<stream>/v00006.claim             one file per claimed number, exclusive create
    pointers/latest/<work_id>.json           {"value", "revision"}, replaced atomically
    events/<actor>/000000000001.jsonl        one append-only log per actor, in segments
    presence/<scope>/<actor>.json            one "I have this open" note per actor per
                                             scope, replaced atomically by its actor only

Every path is derived from an id or name alone, so reads never search. Names
that reach the disk go through ``names.encode_component``. Files starting with
a dot (temp files, lock files) are invisible to every listing.

Nothing here orders by wall clock. ``claimed_at`` is only used to derive
``ABANDONED`` for display, with a threshold (24 h) far wider than any clock skew.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from typing import Any

from tik_manager5.core import canonical
from tik_manager5.core.errors import (
    ClaimAlreadyRecorded,
    ClaimCollision,
    ClaimNotOwned,
    PointerConflict,
    RecordExists,
    RecordNotFound,
    RecordNotReady,
    SchemaTooNew,
    StoreBusy,
)
from tik_manager5.core.ids import id_timestamp_ms, is_id
from tik_manager5.core.iters import zip_equal
from tik_manager5.core.machine import host_name
from tik_manager5.core.records import Record, utc_now
from tik_manager5.store.fs import atomic
from tik_manager5.store.fs.conflicts import claim_filename, parse_claim_filename
from tik_manager5.store.fs.lock import FileLock
from tik_manager5.store.fs.names import decode_component, encode_component
from tik_manager5.store.port import (
    Capabilities,
    Claim,
    ClaimState,
    Event,
    Pointer,
    Presence,
    Receipt,
    Visibility,
)
from tik_manager5.store.presence import next_note, presence_from_doc

__all__ = ["FileStore"]

log = logging.getLogger(__name__)

_O_BINARY = getattr(os, "O_BINARY", 0)
#: Default seconds an event-log lock may sit unchanged before a waiter breaks it. It must
#: outlast an SMB lease break (about 35 s, TM5-24): a holder stalled that long would
#: otherwise write the seq its breaker writes too.
_APPEND_STALE_AFTER = 60.0
#: Times an append takes the lock again after finding it broken before it gives up.
_APPEND_TRIES = 3
_SEGMENT = re.compile(r"^(\d{12,})\.jsonl$")
_MISSING = object()


def _load_json(raw: bytes) -> Any:
    """Parse a file's bytes; ``None`` when the file is empty or cut short (not written yet)."""
    if not raw.strip():
        return None
    try:
        return canonical.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return None


def _parse_segment(raw: bytes) -> tuple[list[dict[str, Any]], int]:
    """Events in a segment, and the byte offset just past the last complete line.

    A line without its trailing newline is a torn write (crash or a write still
    in flight) and is ignored. A complete line that does not parse is skipped.
    """
    events: list[dict[str, Any]] = []
    end = raw.rfind(b"\n") + 1
    for line in raw[:end].splitlines():
        if not line.strip():
            continue
        try:
            data = canonical.loads(line)
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(data, dict) and isinstance(data.get("seq"), int):
            events.append(data)
    return events, end


class FileStore:
    """The store port on a folder. See the module docstring for the layout."""

    def __init__(
        self,
        root: str | os.PathLike[str],
        actor: str,
        *,
        visibility: Visibility = Visibility.SHARED,
        abandon_after: timedelta = timedelta(hours=24),
        events_per_segment: int = 1000,
        hardlinks: bool = True,
        lock_stale_after: float = 10.0,
        append_lock_stale_after: float = _APPEND_STALE_AFTER,
        write_packs: bool = True,
    ):
        """
        ``visibility``: what receipts report. Use ``Visibility.LOCAL`` on a sync
        folder, where a write is only on this machine until the sync tool runs.
        ``abandon_after``: a claim still ``claiming`` after this is reported
        ``ABANDONED``. Its number is never reused.
        ``hardlinks``: publish write-once files by hard link (falls back
        automatically when the filesystem refuses). ``False`` forces the
        ``O_CREAT|O_EXCL`` path; tests use it.
        ``lock_stale_after``: seconds a pointer lock may sit unchanged before a
        waiter breaks it. ``append_lock_stale_after``: the same for an actor's
        event-log lock; keep it above an SMB stall, or two processes of one actor
        can write the same seq.
        ``write_packs``: a scan may write a folder's pack (see ``_scan_folder``).
        ``False`` keeps reads from writing anything (a studio folder, TM5-25).
        """
        if events_per_segment < 1:
            raise ValueError("events_per_segment must be at least 1")
        self._root = Path(root)
        self._actor = actor
        self._actor_dir = encode_component(actor)  # validates the actor id
        self._visibility = Visibility(visibility)
        self._abandon_after = abandon_after
        self._per_segment = events_per_segment
        self._use_link = hardlinks
        self._lock_stale_after = lock_stale_after
        self._append_stale_after = append_lock_stale_after
        self._write_packs = write_packs
        self._lock = threading.Lock()
        # Event log state: (segment path, its size after our last append), next
        # seq, current segment start. None until first append.
        self._log_mark: tuple[str, int] | None = None
        self._next_seq = 1
        self._segment_start: int | None = None
        # Event log reading: per actor folder, (last segment name, offset just past the
        # last complete line read, highest seq read up to that offset). A refresh whose
        # floor already covers that seq reads only the bytes past the offset.
        self._tails: dict[str, tuple[str, int, int]] = {}
        self._tails_lock = threading.Lock()

    # ------------------------------------------------------------------
    @property
    def capabilities(self) -> Capabilities:
        return Capabilities(exclusive_claim=True)

    @property
    def actor(self) -> str:
        return self._actor

    def with_actor(self, actor: str) -> FileStore:
        """The same folder written as another actor (the engine adopting who acts)."""
        return FileStore(
            self._root,
            actor,
            visibility=self._visibility,
            abandon_after=self._abandon_after,
            events_per_segment=self._per_segment,
            hardlinks=self._use_link,
            lock_stale_after=self._lock_stale_after,
            append_lock_stale_after=self._append_stale_after,
            write_packs=self._write_packs,
        )

    @property
    def root(self) -> Path:
        return self._root

    def _publish(self, path: Path, data: bytes) -> None:
        """Write-once create with no half-written window where hard links exist."""
        path.parent.mkdir(parents=True, exist_ok=True)
        linked = atomic.retry_busy(
            lambda: atomic.publish_exclusive(path, data, use_link=self._use_link),
            what=f"creating {path}",
        )
        if not linked:
            self._use_link = False

    def _replace(self, path: Path, data: bytes, budget: float = 5.0) -> None:
        tmp = atomic.write_temp(path.parent, path.name, data)
        try:
            atomic.replace(tmp, path, budget=budget)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    # Records ---------------------------------------------------------------
    def record_path(self, record_id: str) -> Path:
        """Where a record lives. Derived from the id alone."""
        stamp = datetime.fromtimestamp(id_timestamp_ms(record_id) / 1000, timezone.utc)
        return self._root / "records" / f"{stamp:%Y-%m}" / record_id[-2:] / f"{record_id}.json"

    def put_record(self, record: Record) -> Receipt:
        path = self.record_path(record.id)
        try:
            self._publish(path, canonical.dumps(record.to_dict()))
        except FileExistsError:
            raise RecordExists(record.id) from None
        return Receipt(self._visibility, record.revision)

    def get_record(self, record_id: str) -> Record:
        if not is_id(record_id):
            raise RecordNotFound(record_id)
        path = self.record_path(record_id)
        try:
            raw = atomic.read_bytes_shared(path)
        except FileNotFoundError:
            raise RecordNotFound(record_id) from None
        data = _load_json(raw)
        if not isinstance(data, dict):
            raise RecordNotReady(record_id)
        return Record.from_dict(data)

    def iter_records(
        self, kind: str | None = None, *, skip_unreadable: bool = False
    ) -> Iterator[Record]:
        # One file per record: on a share each read waits on the network, so folders are
        # read side by side, and a folder's pack (see ``_scan_folder``) saves reading its
        # files one by one. Order is still listing order.
        base = self._root / "records"
        folders = [
            base / month / shard for month in _listdir(base) for shard in _listdir(base / month)
        ]
        if not folders:
            return
        with ThreadPoolExecutor(max_workers=_READERS, thread_name_prefix="tik-read") as pool:
            for docs in pool.map(self._scan_folder, folders):
                for data in docs:
                    if kind is None or data.get("kind") == kind:
                        try:
                            record = Record.from_dict(data)
                        except SchemaTooNew as exc:
                            if not skip_unreadable:
                                raise
                            log.warning("skipping record %s: %s", data.get("id"), exc)
                            continue
                        yield record

    def _scan_folder(self, folder: Path) -> list[dict[str, Any]]:
        """Every readable record in one shard folder, in listing order.

        Records are write-once, so a copy of a folder's records in one file (its pack,
        ``.pack.jsonl``) stays true for good. Opening a big project from a share then
        costs one read per folder instead of one per record (TM5-25). The record files
        stay the truth: a pack entry is used only for a file the listing shows, under
        the id the file is named by, and a record missing from the pack is read from
        its file. A scan that had to read ``_PACK_AFTER`` or more files rewrites the
        pack; two scans doing that at once both write a true pack, and either one wins.
        """
        names = [n for n in _listdir(folder) if n.endswith(".json")]
        packed = _read_pack(folder / _PACK)
        docs: list[dict[str, Any]] = []
        unpacked = 0
        for name in names:
            data = packed.get(name[: -len(".json")])
            if data is None:
                raw = _read_or_none(folder / name)
                data = _load_json(raw) if raw is not None else None
                if not isinstance(data, dict):
                    continue  # still being written; the next scan will see it
                unpacked += 1
            docs.append(data)
        if unpacked >= _PACK_AFTER and self._write_packs:
            self._write_pack(folder, docs)
        return docs

    def _write_pack(self, folder: Path, docs: list[dict[str, Any]]) -> None:
        lines = [
            canonical.dumps(d).rstrip(b"\n") + b"\n" for d in docs if is_id(str(d.get("id", "")))
        ]
        try:
            self._replace(folder / _PACK, b"".join(lines))
        except (OSError, StoreBusy):
            pass  # a read-only share, or busy: the next scan tries again

    # Claims ----------------------------------------------------------------
    def _claims_dir(self, stream_id: str) -> Path:
        return self._root / "claims" / encode_component(stream_id)

    def claim(
        self, stream_id: str, number: int, owner_token: str, info: Mapping[str, Any]
    ) -> Claim:
        path = self._claims_dir(stream_id) / claim_filename(number)
        doc = {
            "stream_id": stream_id,
            "number": number,
            "state": ClaimState.CLAIMING.value,
            "owner_token": owner_token,
            "user": str(info.get("user", "")),
            "host": str(info.get("host", host_name())),
            "pid": int(info.get("pid", os.getpid())),
            "claimed_at": utc_now(),
            "record_id": None,
            "extra": {k: v for k, v in info.items() if k not in ("user", "host", "pid")},
        }
        data = canonical.dumps(doc)
        for _ in range(5):
            try:
                self._publish(path, data)
            except FileExistsError:
                pass
            else:
                return self._claim_from_doc(stream_id, number, doc)
            # The exclusive create failed: the number is taken. Read the claim
            # back; an SMB client that lost the reply to our own CREATE and
            # replayed it lands here too, and must get its claim back.
            existing = self._read_claim(path, attempts=40)
            if existing is _MISSING:
                continue  # a failed writer removed its partial file; try again
            if isinstance(existing, dict) and existing.get("owner_token") == owner_token:
                return self._claim_from_doc(stream_id, number, existing)
            owner = (
                {"user": existing.get("user", ""), "host": existing.get("host", "")}
                if isinstance(existing, dict)
                else {}
            )
            raise ClaimCollision(stream_id, number, owner)
        raise ClaimCollision(stream_id, number)

    def promote_claim(self, stream_id: str, number: int, owner_token: str, record_id: str) -> Claim:
        path = self._claims_dir(stream_id) / claim_filename(number)
        existing = self._read_claim(path, attempts=40)
        if not isinstance(existing, dict) or existing.get("owner_token") != owner_token:
            raise ClaimNotOwned(f"v{number:03d} of {stream_id}")
        if existing.get("state") == ClaimState.ABANDONED.value:
            raise ClaimNotOwned(f"v{number:03d} of {stream_id} was abandoned by its owner")
        doc = dict(existing, state=ClaimState.RECORDED.value, record_id=record_id)
        self._replace(path, canonical.dumps(doc), budget=_CLAIM_BUDGET)
        return self._claim_from_doc(stream_id, number, doc)

    def abandon_claim(
        self, stream_id: str, number: int, owner_token: str, reason: str = ""
    ) -> Claim:
        path = self._claims_dir(stream_id) / claim_filename(number)
        existing = self._read_claim(path, attempts=40)
        if not isinstance(existing, dict) or existing.get("owner_token") != owner_token:
            raise ClaimNotOwned(f"v{number:03d} of {stream_id}")
        state = existing.get("state")
        if state == ClaimState.RECORDED.value:
            raise ClaimAlreadyRecorded(f"v{number:03d} of {stream_id} is recorded")
        if state == ClaimState.ABANDONED.value:
            return self._claim_from_doc(stream_id, number, existing)
        extra = dict(existing.get("extra") or {})
        if reason:
            extra["abandon_reason"] = reason
        doc = dict(existing, state=ClaimState.ABANDONED.value, extra=extra)
        self._replace(path, canonical.dumps(doc), budget=_CLAIM_BUDGET)
        return self._claim_from_doc(stream_id, number, doc)

    def list_claims(self, stream_id: str) -> list[Claim]:
        folder = self._claims_dir(stream_id)
        found: list[tuple[int, bool, str, Claim]] = []
        named = [(n, p) for n in _listdir(folder) for p in [parse_claim_filename(n)] if p]
        # One read per claim: on a share each waits on the network, so a long stream's
        # claims are read side by side (TM5-25).
        read = partial(self._read_claim, attempts=4)
        if len(named) > 1:
            with ThreadPoolExecutor(max_workers=_READERS, thread_name_prefix="tik-read") as pool:
                docs = list(pool.map(read, [folder / n for n, _ in named]))
        else:
            docs = [read(folder / n) for n, _ in named]
        for (name, parsed), doc in zip_equal(named, docs):
            if doc is _MISSING:
                continue
            if not isinstance(doc, dict):
                # Created but not written yet (only possible without hard links).
                # The number is taken all the same, so it is listed.
                doc = {"owner_token": "", "extra": {"unreadable": True}}
            claim = self._claim_from_doc(stream_id, parsed.number, doc, parsed.conflicted)
            found.append((parsed.number, parsed.conflicted, name, claim))
        found.sort(key=lambda item: item[:3])
        return [item[3] for item in found]

    def highest_claimed(self, stream_id: str) -> int:
        # File names are enough: a claim counts from the moment it exists.
        numbers = (parse_claim_filename(n) for n in _listdir(self._claims_dir(stream_id)))
        return max((p.number for p in numbers if p is not None), default=0)

    def _read_claim(self, path: Path, attempts: int) -> Any:
        """The claim's JSON dict, ``_MISSING``, or ``None`` if it stayed unreadable.

        An empty or cut-short claim is a writer between create and write; it
        gets a short grace period before we give up on it.
        """
        for attempt in range(attempts):
            try:
                raw = atomic.read_bytes_shared(path)
            except FileNotFoundError:
                return _MISSING
            except PermissionError:
                raw = b""  # Windows: momentarily held by a replace or scanner
            doc = _load_json(raw)
            if isinstance(doc, dict):
                return doc
            if attempt + 1 < attempts:
                time.sleep(0.025)
        return None

    def _claim_from_doc(
        self, stream_id: str, number: int, doc: Mapping[str, Any], conflicted: bool = False
    ) -> Claim:
        try:
            state = ClaimState(doc.get("state", ClaimState.CLAIMING.value))
        except ValueError:
            state = ClaimState.CLAIMING
        claimed_at = str(doc.get("claimed_at", ""))
        if state is ClaimState.CLAIMING and self._is_abandoned(claimed_at):
            state = ClaimState.ABANDONED
        return Claim(
            stream_id=stream_id,
            number=number,
            owner_token=str(doc.get("owner_token", "")),
            state=state,
            user=str(doc.get("user", "")),
            host=str(doc.get("host", "")),
            pid=int(doc.get("pid", 0) or 0),
            claimed_at=claimed_at,
            record_id=doc.get("record_id"),
            conflicted=conflicted,
            extra=dict(doc.get("extra") or {}),
        )

    def _is_abandoned(self, claimed_at: str) -> bool:
        try:
            # Before 3.11 fromisoformat does not read a trailing "Z".
            when = datetime.fromisoformat(claimed_at.replace("Z", "+00:00"))
        except ValueError:
            return False
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - when > self._abandon_after

    # Pointers --------------------------------------------------------------
    def pointer_path(self, name: str) -> Path:
        parts = name.split("/")
        if not name or any(not p for p in parts):
            raise ValueError(f"bad pointer name {name!r}")
        encoded = [encode_component(p) for p in parts]
        return self._root.joinpath("pointers", *encoded[:-1], encoded[-1] + ".json")

    def _read_pointer_doc(self, path: Path) -> dict[str, Any] | None:
        # Pointers are only ever replaced atomically, so an unreadable one is
        # a transient oddity (a scanner, an SMB hiccup). Retry, then give up.
        for _ in range(20):
            try:
                raw = atomic.read_bytes_shared(path)
            except FileNotFoundError:
                return None
            except PermissionError:
                raw = b""
            doc = _load_json(raw)
            if isinstance(doc, dict) and "value" in doc and "revision" in doc:
                return doc
            time.sleep(0.025)
        raise RecordNotReady(f"pointer file {path} is unreadable")

    def read_pointer(self, name: str) -> Pointer | None:
        doc = self._read_pointer_doc(self.pointer_path(name))
        if doc is None:
            return None
        return Pointer(name, str(doc["value"]), str(doc["revision"]))

    def swap_pointer(self, name: str, value: str, expected_revision: str | None) -> Receipt:
        """Compare-and-swap a pointer.

        The compare and the replace are two steps on a plain filesystem. Every
        FileStore takes a short lock file (``.<name>.json.lock``) around them,
        which makes the swap exact between cooperating writers. The remaining
        window is a lock broken as stale (a holder frozen for ``lock_stale_after``
        seconds) or a sync folder, where each machine locks its own copy; there
        the last writer wins. That is accepted: pointers are hints, always
        recomputable from records.

        The revision is ``content_hash({name, value, prev})``, stored in the
        file next to the value. Writing the same value again still yields a new
        revision, so a stale expected revision can never match by accident.
        """
        path = self.pointer_path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = FileLock(path.with_name(f".{path.name}.lock"), stale_after=self._lock_stale_after)
        with lock:
            current = self._read_pointer_doc(path)
            actual = str(current["revision"]) if current else None
            if actual != expected_revision:
                raise PointerConflict(name, expected_revision, actual)
            revision = canonical.content_hash({"name": name, "value": value, "prev": actual})
            self._replace(path, canonical.dumps({"value": value, "revision": revision}))
        return Receipt(self._visibility, revision)

    # Events ----------------------------------------------------------------
    def _events_root(self) -> Path:
        return self._root / "events"

    def append_event(
        self, type: str, record_id: str | None = None, payload: Mapping[str, Any] | None = None
    ) -> Event:
        folder = self._events_root() / self._actor_dir
        folder.mkdir(parents=True, exist_ok=True)
        # The thread lock orders this process; the file lock covers another
        # process running as the same actor (two DCCs on one workstation).
        with self._lock:
            for _ in range(_APPEND_TRIES):
                lock = FileLock(folder / ".append.lock", stale_after=self._append_stale_after)
                with lock:
                    if not self._sync_log_state(folder, lock) or not lock.held():
                        # Stalled long enough for a waiter to break the lock: it may have
                        # written the seq just computed. Take the lock again and re-read.
                        self._log_mark = None
                        continue
                    return self._append_locked(folder, type, record_id, payload)
            raise StoreBusy(f"the event log of {self._actor} keeps losing its lock")

    def _append_locked(
        self,
        folder: Path,
        type: str,
        record_id: str | None,
        payload: Mapping[str, Any] | None,
    ) -> Event:
        """Write the next event; the caller holds both locks and has synced the log."""
        seq = self._next_seq
        if self._segment_start is None or seq - self._segment_start >= self._per_segment:
            self._segment_start = seq
        path = folder / f"{self._segment_start:012d}.jsonl"
        event = Event(
            actor=self._actor,
            seq=seq,
            type=type,
            at=utc_now(),
            record_id=record_id,
            payload=dict(payload or {}),
        )
        line = canonical.dumps(
            {
                "actor": event.actor,
                "seq": event.seq,
                "type": event.type,
                "at": event.at,
                "record_id": event.record_id,
                "payload": dict(event.payload),
            }
        )
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | _O_BINARY, 0o644)
            try:
                atomic.write_all(fd, line)
                size = os.fstat(fd).st_size
            finally:
                os.close(fd)
        except BaseException:
            self._log_mark = None  # re-read (and repair) the log on the next append
            raise
        self._next_seq = seq + 1
        self._log_mark = (path.name, size)
        return event

    def _sync_log_state(self, folder: Path, lock: FileLock | None = None) -> bool:
        """Make ``_next_seq`` match the log on disk, recovering from a crash if needed.

        Cheap when nothing changed: one listing and one stat. Otherwise reads
        backwards from the last segment. A torn last line is cut off (this log
        is ours alone) so the next line starts clean, but only while ``lock`` is
        still ours and the file has not grown since the read: a holder that
        stalled until a waiter broke its lock would otherwise cut the waiter's
        line in flight. Returns False when the repair was skipped for that
        reason; the caller takes the lock again and re-reads.
        """
        segments = _segments(folder)
        if not segments:
            self._next_seq, self._segment_start, self._log_mark = 1, None, None
            return True
        start, last = segments[-1]
        size = last.stat().st_size
        if self._log_mark == (last.name, size):
            return True
        for index in range(len(segments) - 1, -1, -1):
            seg_start, seg_path = segments[index]
            raw = atomic.read_bytes_shared(seg_path)
            events, end = _parse_segment(raw)
            if index == len(segments) - 1 and end < len(raw):
                if (lock is not None and not lock.held()) or seg_path.stat().st_size != len(raw):
                    self._log_mark = None
                    return False
                os.truncate(seg_path, end)
                size = end
            if events:
                self._next_seq = max(e["seq"] for e in events) + 1
                break
            if index == 0:
                self._next_seq = seg_start
        # Keep appending to the last segment (roll-over is decided by count).
        self._segment_start = start
        self._next_seq = max(self._next_seq, start)
        self._log_mark = (last.name, size)
        return True

    def read_events(self, after: Mapping[str, int] | None = None) -> list[Event]:
        # Every refresh comes here, and a project has one log per person and machine. On a
        # share each file call waits on the network, so the logs are read side by side, and
        # a log already read is read only past where the last read stopped: a refresh with
        # nothing new costs a listing and an empty read per log, not every log's lines.
        after = after or {}
        base = self._events_root()
        dirnames = _listdir(base)
        read = partial(self._read_actor_events, base, after)
        if len(dirnames) > 1:
            with ThreadPoolExecutor(max_workers=_READERS, thread_name_prefix="tik-read") as pool:
                found = list(pool.map(read, dirnames))
        else:
            found = [read(d) for d in dirnames]
        out = [event for events in found for event in events]
        out.sort(key=lambda e: (e.actor, e.seq))
        return out

    def _read_actor_events(self, base: Path, after: Mapping[str, int], dirname: str) -> list[Event]:
        try:
            actor = decode_component(dirname)
        except (ValueError, UnicodeDecodeError):
            return []
        floor = after.get(actor, 0)
        segments = _segments(base / dirname)
        with self._tails_lock:
            tail = self._tails.get(dirname)
        out: list[Event] = []
        for index, (_, path) in enumerate(segments):
            last = index + 1 == len(segments)
            # Segment i holds seqs below the start of segment i+1.
            if not last and segments[index + 1][0] - 1 <= floor:
                continue
            # Records and logs only grow, and the writer cuts nothing but a torn last
            # line, so the bytes before the offset are as they were when read.
            offset, seen = 0, 0
            if tail is not None and tail[0] == path.name and floor >= tail[2]:
                offset, seen = tail[1], tail[2]
            try:
                raw = _read_from(path, offset)
            except FileNotFoundError:
                continue
            events, end = _parse_segment(raw)
            for data in events:
                seen = max(seen, data["seq"])
                if data["seq"] > floor:
                    out.append(
                        Event(
                            actor=actor,
                            seq=data["seq"],
                            type=str(data.get("type", "")),
                            at=str(data.get("at", "")),
                            record_id=data.get("record_id"),
                            payload=dict(data.get("payload") or {}),
                        )
                    )
            if last:
                with self._tails_lock:
                    self._tails[dirname] = (path.name, offset + end, seen)
        return out

    # Presence --------------------------------------------------------------
    def _presence_path(self, scope_id: str, actor: str | None = None) -> Path:
        folder = self._root / "presence" / encode_component(scope_id)
        name = self._actor_dir if actor is None else encode_component(actor)
        return folder / f"{name}.json"

    def write_presence(self, scope_id: str, info: Mapping[str, Any]) -> None:
        """Replace this actor's note. Nobody else writes it, so no lock is needed:
        two processes of one actor (two DCCs on one workstation) share the note
        and the last write wins, which is the right answer for "is it open"."""
        path = self._presence_path(scope_id)
        previous: Any = None
        try:
            previous = _load_json(atomic.read_bytes_shared(path))
        except (FileNotFoundError, PermissionError):
            pass
        path.parent.mkdir(parents=True, exist_ok=True)
        self._replace(path, canonical.dumps(next_note(previous, info)))

    def clear_presence(self, scope_id: str) -> None:
        path = self._presence_path(scope_id)
        try:
            atomic.retry_busy(lambda: os.unlink(path), what=f"removing {path}")
        except FileNotFoundError:
            pass

    def read_presence(self, scope_id: str) -> list[Presence]:
        folder = self._presence_path(scope_id).parent
        out: list[Presence] = []
        for name in _listdir(folder):
            if not name.endswith(".json"):
                continue  # sync-tool conflict copies and strays are ignored
            try:
                actor = decode_component(name[: -len(".json")])
                raw = atomic.read_bytes_shared(folder / name)
            except (ValueError, UnicodeDecodeError, FileNotFoundError, PermissionError):
                continue
            doc = _load_json(raw)
            if isinstance(doc, dict):
                out.append(presence_from_doc(scope_id, actor, doc))
        return out


#: Seconds a claim's state change keeps retrying while others hold the file open. Its
#: record is already written, so giving up early only strands the claim as "claiming"
#: (TM5-24: 50 artists on a NAS kept a claim file busy past the usual 5 s).
_CLAIM_BUDGET = 60.0

#: Files read at once on a share: record folders (``iter_records``), claims, event logs.
_READERS = 16
#: A record folder's pack file, and how many of its records a scan may read one by one
#: before it rewrites the pack.
_PACK = ".pack.jsonl"
_PACK_AFTER = 2


def _read_pack(path: Path) -> dict[str, dict[str, Any]]:
    """A folder's packed records by id; empty when there is no pack or it is unreadable."""
    try:
        raw = atomic.read_bytes_shared(path)
    except OSError:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for line in raw.splitlines():
        data = _load_json(line)
        if isinstance(data, dict) and isinstance(data.get("id"), str):
            out[data["id"]] = data
    return out


def _read_from(path: Path, offset: int) -> bytes:
    """The bytes of ``path`` from ``offset`` on (empty when it has no more)."""
    with atomic.open_shared_read(path) as fh:
        if offset:
            fh.seek(offset)
        return fh.read()


def _read_or_none(path: Path) -> bytes | None:
    try:
        return atomic.read_bytes_shared(path)
    except (FileNotFoundError, NotADirectoryError):
        return None


def _listdir(folder: Path) -> list[str]:
    """Sorted visible entries of ``folder``; empty if it does not exist."""
    try:
        names = os.listdir(folder)
    except (FileNotFoundError, NotADirectoryError):
        return []
    return sorted(n for n in names if not n.startswith("."))


def _segments(folder: Path) -> list[tuple[int, Path]]:
    found = []
    for name in _listdir(folder):
        m = _SEGMENT.match(name)
        if m:
            found.append((int(m.group(1)), folder / name))
    found.sort()
    return found
