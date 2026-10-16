"""A seat's local sandbox: the part of the project the seat may see, on its own machine.

The sandbox is laid out like the project, so every path in a record resolves the same way::

    <sandbox>/.tik/                     a read-only mirror of the records the seat sees
    <sandbox>/<path from a record>      the files pulled: inputs' elements, the task's live
                                        publish versions, the seat's own latest work versions

``pull`` asks the gateway for the seat's view and fetches what is new or changed (by
SHA-256). Records are write-once, so the mirror only ever grows; files are replaced only
when the gateway's hash differs. The mirror opens with a normal ``Engine`` (see
``engine``), so the seat can browse it, and the DCC panel can, offline.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from tik_manager5.core.errors import RecordExists
from tik_manager5.core.records import Record
from tik_manager5.engine import METADATA_DIR, Engine, Principal
from tik_manager5.seats.client import GatewayClient
from tik_manager5.seats.errors import SeatError
from tik_manager5.store.fs import FileStore

__all__ = ["Sandbox", "PullResult"]

_CHUNK = 1024 * 1024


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


class Sandbox:
    def __init__(self, root: str | os.PathLike[str], seat_id: str):
        self.root = Path(os.path.abspath(root))
        self.seat_id = seat_id

    @property
    def metadata_root(self) -> Path:
        return self.root / METADATA_DIR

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
        for item in view.get("files") or ():
            target = self.path_of(str(item["path"]))
            if target.is_file() and _sha256(target) == item.get("sha256"):
                result.unchanged += 1
                continue
            client.download(str(item["record_id"]), str(item["role"]), target)
            result.downloaded.append(str(item["path"]))
            result.bytes += int(item.get("size") or 0)
        return result

    def engine(self, principal: Principal | None = None) -> Engine:
        """A read-only look at the mirror with a normal engine (no policy: it is a copy).
        It never picks up this machine's own studio: the studio's settings reach a seat
        from its gateway, not from the freelancer's own studio folder (decision 0013)."""
        principal = principal or Principal(self.seat_id, "", "external")
        return Engine(self.store(), self.root, principal, host="mirror", studio=None)
