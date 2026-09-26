"""Engine-level errors. They extend ``tik.core.errors`` without changing it."""

from __future__ import annotations

from tik.core.errors import TikError

__all__ = ["InvalidName", "NameCollision", "WrongKind", "DccMismatch", "PublishError"]


class InvalidName(TikError, ValueError):
    """A name cannot become a path component (empty after sanitizing, reserved word)."""


class NameCollision(TikError):
    """A sibling already uses this name on disk (compared case-insensitively)."""

    def __init__(self, name: str, existing: str, existing_id: str | None = None):
        super().__init__(f"{name!r} collides with existing {existing!r} on disk")
        self.name = name
        self.existing = existing
        self.existing_id = existing_id


class WrongKind(TikError, ValueError):
    """A record of an unexpected kind was passed (e.g. a task id where a work id belongs)."""


class DccMismatch(TikError):
    """The scene handler's DCC is not the DCC of the work being saved."""


class PublishError(TikError):
    """A publish package is malformed: missing file, duplicate role, file outside the package."""
