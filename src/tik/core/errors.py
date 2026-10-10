"""Engine error types. Every error the store or engine raises derives from TikError."""

from __future__ import annotations

__all__ = [
    "TikError",
    "RecordExists",
    "RecordNotFound",
    "RecordNotReady",
    "ClaimCollision",
    "ClaimNotOwned",
    "ClaimAlreadyRecorded",
    "PointerConflict",
    "SchemaTooNew",
    "PermissionDenied",
    "IncrementVersionRequired",
    "StoreBusy",
]


class TikError(Exception):
    """Base class for every TM5 error."""


class RecordExists(TikError):
    """A write-once record already exists. Records are never rewritten."""


class RecordNotFound(TikError):
    pass


class RecordNotReady(TikError):
    """A record file exists but is empty or truncated; its writer has not finished.

    Readers on SMB can list a file a millisecond after its create. Treat this as
    "not there yet", never as corruption.
    """


class ClaimCollision(TikError):
    """Someone else owns this number in the stream. Try the next one."""

    def __init__(self, stream_id: str, number: int, owner: dict | None = None):
        super().__init__(f"v{number:03d} of {stream_id} is claimed by someone else")
        self.stream_id = stream_id
        self.number = number
        self.owner = owner or {}


class ClaimNotOwned(TikError):
    """An operation on a claim was attempted with the wrong owner token."""


class ClaimAlreadyRecorded(TikError):
    """A claim whose record exists cannot be abandoned."""


class PointerConflict(TikError):
    """A pointer's revision changed since it was read."""

    def __init__(self, name: str, expected: str | None, actual: str | None):
        super().__init__(f"pointer {name!r} is at {actual}, expected {expected}")
        self.name = name
        self.expected = expected
        self.actual = actual


class SchemaTooNew(TikError):
    """A record was written by a newer TM5. Refuse rather than corrupt it."""


class PermissionDenied(TikError):
    pass


class IncrementVersionRequired(TikError):
    """Plain save is not allowed on this work version; the caller must increment the version.

    Raised when the principal is not the work version's author, or the work
    version is referenced by a publish version.
    """

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class StoreBusy(TikError):
    """A filesystem operation kept failing (antivirus, indexer, open handle).

    Surfaced to the artist as a retryable error after bounded backoff.
    """
