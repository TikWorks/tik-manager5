"""The index snapshot: every record of a project in one file, so a cold open is one read.

A cache that has never seen a project (a new machine, a new project, a cache reset by an
update) used to list every record folder and read each one's pack. On a NAS each listing
waits on the network, and a project has hundreds of folders, so a cold open took seconds
(TM4 reads one ``project_structure.json`` and scans lazily).

A cache that knows it holds every record its event marks name writes them all, with each
record's event position and the marks, to ``<metadata root>/snapshot.jsonl.gz``. A cold
cache loads that file and catches up from the event logs past its marks, as a warm cache
does. Like the packs and the local cache, the snapshot is derived data:

- Records are write-once, so a record in the snapshot stays true for good.
- It is written only by a cache with nothing pending and nothing given up on since it was
  built, so every record an event up to its marks names is in it.
- Any machine may replace it with one that has read more events; two writers racing each
  write a true snapshot and either one wins. Nothing compares wall clocks.
- A missing, partial (still syncing) or unreadable snapshot is ignored: the cache scans.

Line 1 is ``{"format": 1, "marks": {actor: seq}, "records": N}``; then one line per record:
``[record, actor, seq]`` (``actor``/``seq`` of its ``record.created`` event, or null).
"""

from __future__ import annotations

import gzip
import json
import zlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tik_manager5.store.port import StorePort

__all__ = [
    "SNAPSHOT_FORMAT",
    "SNAPSHOT_NAME",
    "Snapshot",
    "covered",
    "read_snapshot",
    "read_snapshot_marks",
    "snapshot_path",
    "write_snapshot",
]

SNAPSHOT_NAME = "snapshot.jsonl.gz"
SNAPSHOT_FORMAT = 1

Entry = tuple[dict[str, Any], "str | None", "int | None"]


@dataclass(frozen=True)
class Snapshot:
    marks: dict[str, int]
    entries: list[Entry]


def snapshot_path(store: StorePort) -> Path | None:
    """Where ``store`` keeps its snapshot, or None for a store without a folder."""
    root = getattr(store, "root", None)
    return Path(root) / SNAPSHOT_NAME if isinstance(root, Path) else None


def covered(marks: Mapping[str, int]) -> int:
    """How many events a set of marks has read (each actor's seqs start at 1)."""
    return sum(int(seq) for seq in marks.values())


def _header(line: bytes) -> tuple[dict[str, int], int] | None:
    try:
        head = json.loads(line)
    except ValueError:
        return None
    if not isinstance(head, dict) or head.get("format") != SNAPSHOT_FORMAT:
        return None
    marks, count = head.get("marks"), head.get("records")
    if not isinstance(marks, dict) or not isinstance(count, int):
        return None
    if not all(isinstance(a, str) and isinstance(s, int) for a, s in marks.items()):
        return None
    return dict(marks), count


def read_snapshot_marks(path: Path) -> dict[str, int] | None:
    """The marks of the snapshot at ``path`` (reads its first line only), or None."""
    from tik_manager5.store.fs import atomic

    try:
        with atomic.open_shared_read(path) as fh, gzip.GzipFile(fileobj=fh) as gz:
            parsed = _header(gz.readline())
    except (OSError, EOFError, zlib.error):
        return None
    return None if parsed is None else parsed[0]


def read_snapshot(path: Path) -> Snapshot | None:
    """The snapshot at ``path``, or None when there is none or it is not whole."""
    from tik_manager5.store.fs import atomic

    try:
        raw = gzip.decompress(atomic.read_bytes_shared(path))
    except (OSError, EOFError, zlib.error):
        return None
    lines = raw.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    if not lines:
        return None
    parsed = _header(lines[0])
    if parsed is None:
        return None
    marks, count = parsed
    if len(lines) - 1 != count:
        return None
    entries: list[Entry] = []
    for line in lines[1:]:
        try:
            item = json.loads(line)
        except ValueError:
            return None
        if not (isinstance(item, list) and len(item) == 3 and isinstance(item[0], dict)):
            return None
        record, actor, seq = item
        if (actor is None) != (seq is None):
            return None
        entries.append((record, actor, seq))
    return Snapshot(marks, entries)


def write_snapshot(path: Path, marks: Mapping[str, int], entries: Iterable[Entry]) -> None:
    """Replace the snapshot at ``path`` atomically (temp file, then rename)."""
    from tik_manager5.store.fs import atomic

    body = [
        json.dumps([record, actor, seq], sort_keys=True, separators=(",", ":")).encode()
        for record, actor, seq in entries
    ]
    head = {"format": SNAPSHOT_FORMAT, "marks": dict(marks), "records": len(body)}
    data = gzip.compress(
        b"\n".join([json.dumps(head, sort_keys=True).encode(), *body]) + b"\n", compresslevel=6
    )
    tmp = atomic.write_temp(path.parent, path.name, data)
    try:
        atomic.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
