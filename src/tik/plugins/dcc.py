"""What the engine and plugins may ask of a DCC, and of the storage under the files.

:class:`DccHandler` is the instance API a bridge implements per DCC. It keeps
the essential surface of TM4's ``main_core.MainCore`` (save, open, ranges,
fps, thumbnail, preview, version, formats) without the UI and plugin
registries TM4 hung on the same class.

:class:`Transport` sits between the engine and the bytes: a plain filesystem
does nothing, a cloud or sync backend fetches before reads and locks around
writes.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

__all__ = [
    "FrameRanges",
    "DccHandler",
    "BaseDccHandler",
    "Transport",
    "FilesystemTransport",
]


@dataclass(frozen=True)
class FrameRanges:
    """Timeline ranges, in TM4's order: animation start, user min, user max, animation end."""

    start: float
    min: float
    max: float
    end: float

    @classmethod
    def from_list(cls, values: Sequence[float]) -> FrameRanges:
        start, lo, hi, end = values
        return cls(start, lo, hi, end)

    def to_list(self) -> list[float]:
        return [self.start, self.min, self.max, self.end]


@runtime_checkable
class DccHandler(Protocol):
    """The scene operations the engine needs from a DCC.

    ``name`` is the DCC id plugins declare in ``dcc`` (``"maya"``, ``"houdini"``...).
    ``formats`` lists the scene extensions it saves, the first being the default.
    Methods a DCC cannot support return ``None`` (queries) or raise
    ``NotImplementedError`` (actions).
    """

    name: str
    formats: Sequence[str]

    def save_as(self, path: Path) -> Path: ...

    def save(self) -> None: ...

    def open(self, path: Path, force: bool = True) -> None: ...

    def is_modified(self) -> bool: ...

    def get_scene_file(self) -> Path | None: ...

    def thumbnail(self, path: Path, width: int, height: int) -> Path | None: ...

    def preview(
        self,
        path: Path,
        camera: str | None,
        resolution: Sequence[int],
        frame_range: Sequence[float],
        settings: Mapping[str, Any] | None = None,
    ) -> Path | None: ...

    def get_ranges(self) -> FrameRanges | None: ...

    def set_ranges(self, ranges: FrameRanges) -> None: ...

    def get_fps(self) -> float | None: ...

    def set_fps(self, fps: float) -> None: ...

    def version(self) -> str: ...


class BaseDccHandler:
    """A do-nothing :class:`DccHandler` to subclass. Standalone mode uses it as is."""

    name = "standalone"
    formats: Sequence[str] = ()

    def save_as(self, path: Path) -> Path:
        raise NotImplementedError(f"{self.name} cannot save scenes")

    def save(self) -> None:
        raise NotImplementedError(f"{self.name} cannot save scenes")

    def open(self, path: Path, force: bool = True) -> None:
        raise NotImplementedError(f"{self.name} cannot open scenes")

    def is_modified(self) -> bool:
        return False

    def get_scene_file(self) -> Path | None:
        return None

    def thumbnail(self, path: Path, width: int, height: int) -> Path | None:
        return None

    def preview(
        self,
        path: Path,
        camera: str | None,
        resolution: Sequence[int],
        frame_range: Sequence[float],
        settings: Mapping[str, Any] | None = None,
    ) -> Path | None:
        return None

    def get_ranges(self) -> FrameRanges | None:
        return None

    def set_ranges(self, ranges: FrameRanges) -> None:
        return None

    def get_fps(self) -> float | None:
        return None

    def set_fps(self, fps: float) -> None:
        return None

    def version(self) -> str:
        return ""


@runtime_checkable
class Transport(Protocol):
    """Storage hooks around plugin file access.

    ``ensure_local`` returns a readable local path for a file (fetching it if
    needed). ``before_write`` is called on a directory before files are written
    into it, ``after_write`` with the files that were written. ``is_locked``
    reports whether someone else holds a path.
    """

    def ensure_local(self, path: Path) -> Path: ...

    def before_write(self, path: Path) -> None: ...

    def after_write(self, paths: Iterable[Path]) -> None: ...

    def is_locked(self, path: Path) -> bool: ...


class FilesystemTransport:
    """The files are already where they are. Nothing to fetch, nothing to lock."""

    def ensure_local(self, path: Path) -> Path:
        return Path(path)

    def before_write(self, path: Path) -> None:
        return None

    def after_write(self, paths: Iterable[Path]) -> None:
        return None

    def is_locked(self, path: Path) -> bool:
        return False
