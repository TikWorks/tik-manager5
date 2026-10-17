"""Engine-level errors. They extend ``tik_manager5.core.errors`` without changing it."""

from __future__ import annotations

from tik_manager5.core.errors import PermissionDenied, TikError
from tik_manager5.core.metadata import InvalidMetadata

__all__ = [
    "InvalidName",
    "NameCollision",
    "WrongKind",
    "ParentDeleted",
    "DccMismatch",
    "PublishError",
    "SourceFileError",
    "InvalidMetadata",
    "NotConflicted",
    "InvalidTemplate",
    "StructureLocked",
    "Omitted",
    "BatchRefused",
    "StudioNotFound",
    "ReadOnlyProject",
    "NotesRequired",
]


class InvalidName(TikError, ValueError):
    """A name cannot become a path component (empty after sanitizing, reserved word)."""


class NameCollision(TikError):
    """A sibling already uses this name on disk (compared case-insensitively)."""

    def __init__(
        self,
        name: str,
        existing: str,
        existing_id: str | None = None,
        message: str | None = None,
    ):
        super().__init__(message or f"{name!r} collides with existing {existing!r} on disk")
        self.name = name
        self.existing = existing
        self.existing_id = existing_id


class StructureLocked(PermissionDenied):
    """The project's structure is driven by a production tracker: subprojects, tasks and
    linked categories change there and arrive by sync (TM5-145)."""

    def __init__(self, message: str, tracker: str = ""):
        super().__init__(message)
        self.tracker = tracker


class Omitted(PermissionDenied):
    """The task, work or publish was omitted and the project closes omitted items
    (``publish.omitted_closes``): revive it first (TM5-147)."""

    def __init__(self, message: str, record_id: str = ""):
        super().__init__(message)
        self.record_id = record_id


class WrongKind(TikError, ValueError):
    """A record of an unexpected kind was passed (e.g. a category id where a work id belongs)."""


class ParentDeleted(TikError, ValueError):
    """A record under a deleted record cannot be restored on its own: restore the parent."""


class DccMismatch(TikError):
    """The scene handler's DCC is not the DCC of the work being saved."""


class PublishError(TikError):
    """A publish version package is malformed: missing file, duplicate role, stray file."""


class SceneChanged(PublishError):
    """The work version's scene file is not what was saved (TM5-106): it changed after the
    save, so a publish from it would point at the wrong contents. Save a new work version
    and publish from that."""


class SourceFileError(TikError, ValueError):
    """New Work from File was given something that is not a readable file with an extension."""


class NotConflicted(TikError, ValueError):
    """Resolving a conflict named a value that is not one of the field's competing values
    (anymore): someone settled it meanwhile, or the id names another annotation."""


class InvalidTemplate(TikError, ValueError):
    """A project template (file or definition) cannot be used. The message names the file,
    when there is one, and what is wrong, in words a person can act on."""


class BatchRefused(TikError, ValueError):
    """A batch (one task under several subprojects) was checked before anything was
    written and refused: ``problems`` is ``[(record_id, why), ...]``, one per refused
    target. Nothing was written."""

    def __init__(self, problems):
        self.problems = [(str(i), str(why)) for i, why in problems]
        lines = "; ".join(why for _i, why in self.problems)
        count = len(self.problems)
        super().__init__(
            f"nothing was created: {count} of the targets refused it ({lines})"
            if count > 1
            else f"nothing was created: {lines}"
        )


class StudioNotFound(TikError):
    """A folder holds no studio (decision 0013): studios are made only on purpose, with
    ``tik studio init``, the hub's Create studio here or the TM4 commons import, so writing
    to a mistyped folder never creates one. ``damaged``: the folder has a studio store with
    no studio record, which needs a look rather than a new studio."""

    def __init__(self, message: str, folder: str = "", damaged: bool = False):
        super().__init__(message)
        self.folder = folder
        self.damaged = damaged


class ReadOnlyProject(PermissionDenied):
    """The project is bound to a studio this machine does not know (decision 0013): it
    opens read-only until Locate studio is given a folder with that studio's uid."""


class NotesRequired(TikError, ValueError):
    """The project requires notes on this publish or work version (``publish.notes_required``,
    TM5-158) and none, or too short ones, were given."""
