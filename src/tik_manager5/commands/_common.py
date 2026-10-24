"""Shared helpers for CLI commands: opening a project's store and taking an inventory of it.

The inventory walks the ``FileStore`` layout directly (records, claims, pointers,
events) so it can report what the store port hides on purpose: half-written or
unreadable record files, streams whose records are gone, every pointer name.
"""

from __future__ import annotations

import argparse
import os
from collections import defaultdict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from tik_manager5.core.errors import RecordNotReady, SchemaTooNew, TikError
from tik_manager5.core.ids import is_id
from tik_manager5.core.iters import zip_equal
from tik_manager5.core.records import Record
from tik_manager5.engine import METADATA_DIR, Principal, actor_for, streams
from tik_manager5.store.fs import FileStore
from tik_manager5.store.fs.names import decode_component
from tik_manager5.store.port import Claim, ClaimState, Event, Pointer

__all__ = [
    "CommandError",
    "add_project_arguments",
    "metadata_root",
    "cli_principal",
    "open_engine",
    "open_store",
    "Inventory",
    "take_inventory",
    "claim_label",
]


class CommandError(Exception):
    """A command cannot run. The message is shown as ``tik: error: <message>``."""

    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


def add_project_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("project_root", help="the project folder")
    parser.add_argument(
        "--metadata-root",
        metavar="PATH",
        help=f"metadata folder, when it is not <project_root>/{METADATA_DIR}",
    )


def metadata_root(args: argparse.Namespace) -> Path:
    meta = getattr(args, "metadata_root", None)
    return Path(meta) if meta else Path(args.project_root) / METADATA_DIR


def cli_principal(user: str | None = None) -> Principal:
    """Who a read-only command names in its store actor: ``--user``, ``TIK_USER``, else the
    login from the process token. Commands that write use :func:`open_engine`, which
    resolves the studio person (decision 0013)."""
    from tik_manager5.engine.identity import USER_ENV, os_login

    name = user or os.environ.get(USER_ENV) or os_login() or "tik"
    return Principal(name)


def open_engine(
    project_root: str | os.PathLike[str],
    user: str | None = None,
    *,
    metadata_root: str | os.PathLike[str] | None = None,
):
    """An engine on the project acting as whoever runs the command: the studio person this
    login is (``tik_manager5.engine.identity``). ``--user`` or ``TIK_USER`` is honoured only
    where the project's access mode allows it; elsewhere the command stops with why."""
    from tik_manager5.core.errors import PermissionDenied
    from tik_manager5.engine import Engine
    from tik_manager5.engine.identity import USER_ENV, apply, host_name, login_principal

    engine = Engine.open(
        project_root, login_principal(), metadata_root=metadata_root, host=host_name()
    )
    try:
        apply(engine, requested=user or os.environ.get(USER_ENV) or None)
    except PermissionDenied as exc:
        raise CommandError(str(exc)) from None
    return engine


def open_store(args: argparse.Namespace, *, must_exist: bool = True) -> FileStore:
    """A FileStore on the project's metadata folder, as ``<user>@<host>``.

    Read-only commands never write through it, so opening it leaves no trace.
    """
    meta = metadata_root(args)
    if must_exist and not meta.is_dir():
        raise CommandError(f"{meta} does not exist; is {args.project_root} a tik project?")
    user = getattr(args, "user", None)
    from tik_manager5.engine.identity import host_name

    return FileStore(meta, actor_for(cli_principal(user), host_name()))


# Inventory ----------------------------------------------------------------


@dataclass
class Inventory:
    records: dict[str, Record] = field(default_factory=dict)
    #: record id (or file path) -> why it could not be read
    unreadable: dict[str, str] = field(default_factory=dict)
    #: stream id -> every claim, conflict copies included
    claims: dict[str, list[Claim]] = field(default_factory=dict)
    pointers: dict[str, Pointer] = field(default_factory=dict)
    unreadable_pointers: dict[str, str] = field(default_factory=dict)
    events: list[Event] = field(default_factory=list)
    #: claims that will never become records, marked ``ABANDONED``
    abandoned: list[Claim] = field(default_factory=list)

    def by_kind(self) -> dict[str, int]:
        counts: dict[str, int] = defaultdict(int)
        for record in self.records.values():
            counts[record.kind] += 1
        return dict(sorted(counts.items()))

    def event_marks(self) -> dict[str, int]:
        marks: dict[str, int] = {}
        for event in self.events:
            marks[event.actor] = max(marks.get(event.actor, 0), event.seq)
        return dict(sorted(marks.items()))

    def recorded_numbers(self) -> dict[str, set[int]]:
        """Stream id -> the numbers of its work version or publish version records."""
        out: dict[str, set[int]] = defaultdict(set)
        for record in self.records.values():
            if record.kind in ("work_version", "publish_version") and record.parent_id:
                number = record.body.get("number")
                if isinstance(number, int):
                    out[record.parent_id].add(number)
        return out

    def conflicted(self) -> list[Claim]:
        return [c for c in self.all_claims() if c.conflicted]

    def all_claims(self) -> Iterable[Claim]:
        for stream_id in sorted(self.claims):
            yield from self.claims[stream_id]


def _walk_files(base: Path) -> Iterable[Path]:
    if not base.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for name in sorted(filenames):
            if not name.startswith("."):
                yield Path(dirpath) / name


def _read_record(store: FileStore, path: Path) -> Record | tuple[str, str]:
    """The record a file holds, or ``(key, reason)`` for one that cannot be read."""
    rid = path.stem
    if not is_id(rid):
        return ("", "not a record file name")
    try:
        record = store.get_record(rid)
    except RecordNotReady:
        return (rid, "empty or half-written")
    except SchemaTooNew as exc:
        return (rid, str(exc))
    except (TikError, ValueError, KeyError, TypeError) as exc:
        return (rid, f"invalid record: {exc}")
    if record.id != rid:
        return (rid, f"file holds record {record.id}")
    return record


def _read_pointer(store: FileStore, name: str) -> Pointer | str | None:
    """The pointer, None when it is gone, or the reason it cannot be read."""
    try:
        return store.read_pointer(name)
    except (TikError, ValueError) as exc:
        return str(exc)


def take_inventory(store: FileStore, stale_after: timedelta = timedelta(hours=1)) -> Inventory:
    inv = Inventory()
    root = store.root
    # Events first: a record written during the walk is then found by the walk.
    inv.events = store.read_events()

    # One read per record file: on a share each waits on the network, so they run
    # side by side (TM5-25). Results keep the walk's order.
    paths = [p for p in _walk_files(root / "records") if p.suffix == ".json"]
    with ThreadPoolExecutor(max_workers=16, thread_name_prefix="tik-inventory") as pool:
        for path, found in zip_equal(paths, pool.map(lambda p: _read_record(store, p), paths)):
            if isinstance(found, Record):
                inv.records[path.stem] = found
            elif path.stem == found[0]:
                inv.unreadable[found[0]] = found[1]
            else:
                inv.unreadable[str(path.relative_to(root))] = found[1]

    claims_dir = root / "claims"
    if claims_dir.is_dir():
        stream_ids = [
            decode_component(name)
            for name in sorted(os.listdir(claims_dir))
            if not name.startswith(".") and (claims_dir / name).is_dir()
        ]
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="tik-inventory") as pool:
            inv.claims.update(zip_equal(stream_ids, pool.map(store.list_claims, stream_ids)))

    recorded = inv.recorded_numbers()
    for stream_id, claims in sorted(inv.claims.items()):
        numbers = recorded.get(stream_id, set())
        found = {
            (c.number, c.conflicted): c
            for c in streams.abandoned_claims(
                store, stream_id, numbers, stale_after=stale_after, claims=claims
            )
        }
        for claim in claims:  # the store already judged these abandoned (older than a day)
            if claim.state == ClaimState.ABANDONED and claim.number not in numbers:
                found.setdefault((claim.number, claim.conflicted), claim)
        inv.abandoned.extend(found[k] for k in sorted(found))

    pointers_dir = root / "pointers"
    names = []
    for path in _walk_files(pointers_dir):
        if path.suffix != ".json":
            continue
        parts = list(path.relative_to(pointers_dir).parts)
        parts[-1] = parts[-1][: -len(".json")]
        names.append("/".join(decode_component(p) for p in parts))
    # Pointer reads wait on the share too: side by side like the records (TM5-25).
    with ThreadPoolExecutor(max_workers=16, thread_name_prefix="tik-inventory") as pool:
        for name, found in zip_equal(names, pool.map(lambda n: _read_pointer(store, n), names)):
            if isinstance(found, str):
                inv.unreadable_pointers[name] = found
            elif found is not None:
                inv.pointers[name] = found
    return inv


def claim_label(inv: Inventory, claim: Claim) -> str:
    """``work 'main' v002`` style name of a claim, for reports."""
    stream = inv.records.get(claim.stream_id)
    if stream is None:
        where = f"stream {claim.stream_id}"
    else:
        where = f"{stream.kind.replace('_', ' ')} {stream.body.get('name', '')!r} ({stream.id})"
    who = f"{claim.user}@{claim.host}" if claim.user or claim.host else "unknown"
    return f"{where} v{claim.number:03d}, claimed by {who}"
