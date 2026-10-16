"""Where a version's file is: the storage facts in records, and the ``Location`` readers get.

A work version or publish version is always a central, write-once record with a centrally
claimed number; only its file may live on one machine (decision 0014, item 1):

- ``body.storage`` says where the file was written when the version was made: ``origin``
  (the project folder every machine mounts) or ``local`` (the author's Local Cache
  Folder). Absent means ``origin``: every record made before local work, and TM4 imports.
- a reserved ``storage`` annotation records what happened later, written only by
  ``tik_manager5.localization``: ``{state: origin, sha256, size}`` after a verified send,
  ``{state: lost, reason}`` when the owner or a configure holder declares it gone, and
  ``{state: purged, sha256, size, reason}`` after a purge at the studio.
- ``sync_request`` is a log of Ask to Send requests (``{note}``), kept like notes.

Records never hold an absolute or local path: each machine derives its own copy's path
from its Local Cache Folder and the project id. The envelope's ``host`` names the machine
that holds a local file, and ``body.author`` its owner.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tik_manager5.core.errors import TikError

__all__ = [
    "BADGES",
    "FileUnreachable",
    "LocalCacheProblem",
    "STORAGE",
    "STORAGE_STATES",
    "SYNC_REQUEST",
    "WHERE",
    "Location",
    "badge",
    "body_storage",
    "check_storage_value",
    "storage_annotation",
    "storage_state",
]


class FileUnreachable(TikError):
    """The version's file cannot be reached from this machine: it is on another machine,
    not here yet, or lost. The message is ``Location.reason``."""


class LocalCacheProblem(TikError):
    """Localization is on but the Local Cache Folder cannot take a file; the message says
    what is wrong and where to fix it."""


STORAGE = "storage"
SYNC_REQUEST = "sync_request"
#: A ``storage`` annotation's states.
STORAGE_STATES = ("origin", "lost", "purged")
#: Where a file is, as ``locate`` reports it.
WHERE = ("origin", "local", "elsewhere", "not_here_yet", "lost", "missing")

#: The hub's badge per state: (short text, tooltip). ``{host}`` is the holder's machine.
BADGES: dict[str, tuple[str, str]] = {
    "origin": ("At studio", "The file is in the project folder at the studio."),
    "local": ("Local (not sent)", "Saved on this machine only; not sent to the studio yet."),
    "dirty": ("Changed since sent", "Saved again on this machine after it was sent."),
    "elsewhere": ("On {host} (not sent)", "Saved on {host}; not sent to the studio yet."),
    "not_here_yet": (
        "Not here yet",
        "Sent to the studio but not on this machine yet; a synced folder may still be copying.",
    ),
    "lost": ("Lost", "Its file was declared lost; it can never be opened."),
    "missing": ("Missing", "Its file is not where it should be."),
}

_HEX = frozenset("0123456789abcdef")


def _sha(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= _HEX


def check_storage_value(value: Any) -> dict[str, Any]:
    """A ``storage`` annotation's value, checked: ``{state, sha256?, size?, reason?, ...}``."""
    if not isinstance(value, dict) or value.get("state") not in STORAGE_STATES:
        raise ValueError(f"storage must be an object whose state is one of {STORAGE_STATES}")
    state = value["state"]
    out: dict[str, Any] = {"state": state}
    if state in ("origin", "purged"):
        if value.get("sha256") is not None and not _sha(value["sha256"]):
            raise ValueError("storage sha256 must be a sha256 hex digest")
        size = value.get("size")
        if size is not None and (not isinstance(size, int) or isinstance(size, bool) or size < 0):
            raise ValueError("storage size must be a whole number of bytes")
    for key in ("sha256", "size"):
        if value.get(key) is not None:
            out[key] = value[key]
    for key in ("reason", "machine"):
        if value.get(key) is not None:
            if not isinstance(value[key], str):
                raise ValueError(f"storage {key} must be text")
            out[key] = value[key]
    elements = value.get("elements")
    if elements is not None:
        if not isinstance(elements, dict) or not all(_sha(v) for v in elements.values()):
            raise ValueError("storage elements must map each role to its sha256")
        out["elements"] = dict(elements)
    return out


def body_storage(record: Any) -> str:
    """``origin`` or ``local``: where the version's file was written when it was made."""
    value = record.body.get(STORAGE) if record is not None else None
    return "local" if value == "local" else "origin"


def storage_annotation(index: Any, record_id: str) -> dict[str, Any] | None:
    """The current ``storage`` annotation value, or None. A version whose files a purge at
    the studio removed (the ``purged`` annotation, TM5-148: admin only, with every file's
    hash) reads as ``{state: purged}``."""
    value = index.value(record_id, STORAGE)
    if isinstance(value, dict) and value.get("state") in STORAGE_STATES:
        return value
    purged = index.value(record_id, "purged")
    if isinstance(purged, dict):
        return {"state": "purged", "by": purged.get("by"), "files": purged.get("files")}
    return None


def owner_of(record: Any) -> str:
    return str(record.body.get("author") or record.created_by or "")


@dataclass(frozen=True)
class Location:
    """Where one version's file (a publish version: one element) is, for this machine.

    ``path`` is the file this machine should read, or None when it cannot reach one: the
    local copy when this machine holds one (the artist's working file), else the studio's.
    ``reason`` says it in a sentence, so a reader never needs an exception.
    """

    record_id: str
    where: str
    path: Path | None
    reason: str
    role: str | None = None
    rel_path: str = ""
    origin_path: Path | None = None
    local_path: Path | None = None
    host: str = ""
    owner: str = ""
    #: The file is in the project folder (checked on disk).
    at_origin: bool = False
    #: This machine's Local Cache Folder holds a copy.
    local_copy: bool = False
    #: The local copy was saved again after it was sent ("Changed since sent").
    dirty: bool = False
    #: ``body.storage``: where it was written when made.
    storage: str = "origin"
    #: The ``storage`` annotation's state, if any.
    state: str | None = None

    @property
    def reachable(self) -> bool:
        return self.path is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "role": self.role,
            "where": self.where,
            "path": str(self.path) if self.path is not None else None,
            "rel_path": self.rel_path,
            "origin_path": str(self.origin_path) if self.origin_path is not None else None,
            "local_path": str(self.local_path) if self.local_path is not None else None,
            "host": self.host,
            "owner": self.owner,
            "at_origin": self.at_origin,
            "local_copy": self.local_copy,
            "dirty": self.dirty,
            "storage": self.storage,
            "state": self.state,
            "reachable": self.reachable,
            "reason": self.reason,
            "badge": badge(self.where, self.host, dirty=self.dirty)[0],
        }


def badge(where: str, host: str = "", *, dirty: bool = False) -> tuple[str, str]:
    """``(text, tooltip)`` for a location badge."""
    key = "dirty" if dirty and where in ("origin", "local") else where
    text, tip = BADGES.get(key, BADGES["missing"])
    host = host or "another machine"
    return text.format(host=host), tip.format(host=host)


def storage_state(index: Any, record: Any, this_host: str) -> dict[str, Any]:
    """Where a version's file is, from records alone (no file system calls), for lists:
    ``{storage, state, where, host, owner, badge, tooltip, unsent, requests}``. ``where`` is
    ``origin``, ``local`` (made here, not sent), ``elsewhere`` (made on another machine,
    not sent), ``lost`` or ``missing`` (purged at the studio)."""
    storage = body_storage(record)
    annotation = storage_annotation(index, record.id)
    state = annotation.get("state") if annotation else None
    host = str(record.host or "")
    if state == "lost":
        where = "lost"
    elif state == "purged":
        where = "missing"
    elif state == "origin" or storage == "origin":
        where = "origin"
    else:
        where = "local" if host == this_host else "elsewhere"
    unsent = storage == "local" and state is None
    requests = len(index.annotations(record.id, SYNC_REQUEST)) if unsent else 0
    text, tip = badge(where, host)
    return {
        "storage": storage,
        "state": state,
        "where": where,
        "host": host,
        "owner": owner_of(record),
        "unsent": unsent,
        "requests": requests,
        "badge": text,
        "tooltip": tip,
    }
