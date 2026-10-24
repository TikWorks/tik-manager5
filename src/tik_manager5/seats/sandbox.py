"""A seat's local sandbox: the part of the project the seat may see, on its own machine.

The sandbox is laid out like the project, so every path in a record resolves the same way::

    <sandbox>/.tik/                     a read-only mirror of the records the seat sees
    <sandbox>/<path from a record>      the files pulled: inputs' elements, the task's live
                                        publish versions, the seat's own latest work versions

``pull`` asks the gateway for the seat's view and fetches what is new or changed (by
SHA-256). Records are write-once, so the mirror only ever grows; files are replaced only
when the gateway's hash differs. A local copy's hash is remembered in
``<sandbox>/.tik/seat/pulled.json`` with its size, mtime, inode and ctime, so a later pull
re-reads only the files whose stat changed (git's index makes the same trade-off). The
mirror opens with a normal ``Engine`` (see ``engine``), so the seat can browse it, and the
DCC panel can, offline.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from stat import S_ISREG
from typing import Any

from tik_manager5.core.errors import RecordExists, StoreBusy
from tik_manager5.core.records import Record
from tik_manager5.engine import METADATA_DIR, Engine, Principal
from tik_manager5.seats.client import GatewayClient
from tik_manager5.seats.errors import SeatError
from tik_manager5.store.fs import FileStore, atomic

__all__ = ["Sandbox", "PullResult"]

_CHUNK = 1024 * 1024
# A file modified this recently may change again within the same timestamp tick (whole
# seconds or 2-second steps on SMB, FAT, HFS+ and ext3), so its stat proves nothing yet.
_RACY_NS = 2_000_000_000


@dataclass
class PullResult:
    records: int = 0
    downloaded: list[str] = field(default_factory=list)
    unchanged: int = 0
    bytes: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "records": self.records,
            "downloaded": list(self.downloaded),
            "unchanged": self.unchanged,
            "bytes": self.bytes,
        }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _stamp(stat: os.stat_result) -> list[int]:
    """What must stay the same for a remembered hash to still be the file's hash."""
    return [stat.st_size, stat.st_mtime_ns, stat.st_ino, stat.st_ctime_ns]


def _settled(stat: os.stat_result) -> bool:
    """Whether the file was last modified long enough ago for its stamp to be trusted
    (git's racy check): a later edit in the same tick would leave the stamp unchanged."""
    return stat.st_mtime_ns < time.time_ns() - _RACY_NS


class Sandbox:
    def __init__(self, root: str | os.PathLike[str], seat_id: str):
        self.root = Path(os.path.abspath(root))
        self.seat_id = seat_id

    @property
    def metadata_root(self) -> Path:
        return self.root / METADATA_DIR

    @property
    def pulled_path(self) -> Path:
        """The hashes of the local copies, by path (a cache: losing it only costs a re-hash)."""
        return self.metadata_root / "seat" / "pulled.json"

    def store(self) -> FileStore:
        return FileStore(self.metadata_root, f"{self.seat_id}@mirror")

    def path_of(self, rel_path: str) -> Path:
        """Where a project-relative path lands in the sandbox; never outside it."""
        pure = PurePosixPath(rel_path)
        if pure.is_absolute() or ".." in pure.parts or not pure.parts:
            raise SeatError(f"the gateway sent an unusable path {rel_path!r}", "bad_path")
        if pure.parts[0] == METADATA_DIR:
            raise SeatError(f"the gateway sent a path inside {METADATA_DIR}", "bad_path")
        target = self.root.joinpath(*pure.parts)
        if not Path(os.path.abspath(target)).is_relative_to(self.root):
            raise SeatError(f"the gateway sent a path outside the sandbox: {rel_path!r}")
        return target

    def mirror(self, records: list[dict[str, Any]]) -> int:
        """Add records not mirrored yet. Returns how many were added."""
        self.root.mkdir(parents=True, exist_ok=True)
        store = self.store()
        added = 0
        for data in records:
            record = Record.from_dict(data)
            if store.record_path(record.id).is_file():
                continue  # write-once: already mirrored
            try:
                store.put_record(record)
            except RecordExists:
                continue
            store.append_event(
                "record.created", record.id, {"kind": record.kind, "parent_id": record.parent_id}
            )
            added += 1
        return added

    def pull(self, client: GatewayClient) -> PullResult:
        """Mirror the seat's view and download the files that are new or changed."""
        view = client.view()
        result = PullResult(records=self.mirror(list(view.get("records") or ())))
        known = self._load_pulled()
        pulled: dict[str, list[Any]] = {}
        files = list(view.get("files") or ())
        visited: set[str] = set()
        complete = False
        try:
            for item in files:
                rel = str(item["path"])
                visited.add(rel)
                target = self.path_of(rel)
                if self._unchanged(rel, target, item, known, pulled):
                    result.unchanged += 1
                    continue
                client.download(str(item["record_id"]), str(item["role"]), target)
                self._remember_download(rel, target, item, pulled)
                result.downloaded.append(rel)
                result.bytes += int(item.get("size") or 0)
            complete = True
        finally:
            if not complete:  # keep what is known of the files this pull did not reach
                for item in files:
                    rel = str(item.get("path"))
                    if rel not in visited and rel in known:
                        pulled[rel] = known[rel]
            self._save_pulled(pulled)
        return result

    def _unchanged(
        self,
        rel: str,
        target: Path,
        item: dict[str, Any],
        known: dict[str, Any],
        pulled: dict[str, list[Any]],
    ) -> bool:
        """Whether the local copy at ``target`` already has the gateway's SHA-256. A copy
        of another size cannot; one whose stat matches what was remembered is not read."""
        try:
            stat = target.stat()
        except OSError:
            return False
        if not S_ISREG(stat.st_mode):
            return False
        size = item.get("size")
        if isinstance(size, int) and stat.st_size != size:
            return False
        stamp = _stamp(stat)
        entry = known.get(rel)
        if isinstance(entry, list) and len(entry) == 5 and entry[:4] == stamp:
            sha = entry[4]
        else:
            sha = _sha256(target)
            try:
                if _stamp(target.stat()) != stamp:  # changed while it was read
                    return sha == item.get("sha256")
            except OSError:
                return False
        if _settled(stat):
            pulled[rel] = [*stamp, sha]
        return sha == item.get("sha256")

    @staticmethod
    def _remember_download(
        rel: str, target: Path, item: dict[str, Any], pulled: dict[str, list[Any]]
    ) -> None:
        """Remember the hash of bytes just downloaded: download() has checked them against
        the gateway's SHA-256, so the next pull need not read them again. GatewayClient
        dates checked bytes past the racy window before they land; a file a client wrote
        just now is not trusted, and is hashed once on the next pull."""
        sha = item.get("sha256")
        if not sha:
            return
        try:
            stat = target.stat()
        except OSError:
            return
        if _settled(stat):
            pulled[rel] = [*_stamp(stat), sha]

    def _load_pulled(self) -> dict[str, Any]:
        try:
            with open(self.pulled_path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save_pulled(self, pulled: dict[str, list[Any]]) -> None:
        """Keep what this pull hashed or confirmed; paths gone from the view drop out. A pull
        that stopped partway also keeps the earlier entries of the paths it did not reach."""
        folder = self.pulled_path.parent
        try:
            folder.mkdir(parents=True, exist_ok=True)
            data = json.dumps(pulled, sort_keys=True).encode("utf-8")
            tmp = atomic.write_temp(folder, self.pulled_path.name, data)
            try:
                atomic.replace(tmp, self.pulled_path)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
        except (OSError, StoreBusy):
            pass  # only a cache: the next pull hashes again

    def engine(self, principal: Principal | None = None) -> Engine:
        """A read-only look at the mirror with a normal engine (no policy: it is a copy).
        It never picks up this machine's own studio: the studio's settings reach a seat
        from its gateway, not from the freelancer's own studio folder (decision 0013)."""
        principal = principal or Principal(self.seat_id, "", "external")
        return Engine(self.store(), self.root, principal, host="mirror", studio=None)
