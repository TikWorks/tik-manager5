"""The frames of a reviewed movie, as pictures in this machine's cache (TM5-200).

Qt's player is not frame accurate, so the review window shows pictures ffmpeg pulled out of
the movie by frame number (``tik_manager5.media.extract_frames``). They are pulled a window
at a time around the playhead and kept in ``review_frames`` in the machine's cache folder,
one folder per movie, named by the movie's sha256: the same movie under another path is
found again, and a changed one is not mistaken for it. Everything here can be deleted at
any time and is pulled again when needed.

No Qt here: ``ensure`` runs on a worker thread, and loading a picture is the caller's.
"""

from __future__ import annotations

import contextlib
import os
import shutil
from pathlib import Path

from tik_manager5 import media
from tik_manager5.cache.location import default_cache_dir

__all__ = ["CACHE_CAP", "WINDOW", "FrameStore", "default_root"]

#: The most the frame cache keeps on disk, in bytes.
CACHE_CAP = 2 * 1024**3
#: How many frames are pulled at a time: a quarter behind the playhead, the rest ahead.
WINDOW = 48
FOLDER = "review_frames"


def default_root() -> Path:
    """The frame cache's folder, in the folder that holds the project caches."""
    return default_cache_dir() / FOLDER


class FrameStore:
    """The cached frames of one movie of ``frames`` frames."""

    def __init__(
        self,
        movie: str,
        sha256: str,
        frames: int,
        *,
        root: Path | None = None,
        ffmpeg: str | None = None,
    ):
        # It names a folder that trim deletes, so it must be one plain name.
        if not sha256 or sha256 == ".." or Path(sha256).name != sha256:
            raise ValueError(f"not a movie's sha256: {sha256!r}")
        self.movie = movie
        self.frames = frames
        self.ffmpeg = ffmpeg
        self.folder = (root or default_root()) / sha256
        self._known_end: int | None = None

    @property
    def known_end(self) -> int | None:
        """The frame number the movie is known to end before, None until a pull came back
        short. ``frames`` is a count of packets, and a movie cut without encoding it again
        has fewer frames than that. A pull that got no frame at all only says that the end
        is not later, so a later pull may lower this."""
        return self._known_end

    def available(self) -> bool:
        """Whether frames can be pulled: ffmpeg is found and the movie is there."""
        return bool(media.find_ffmpeg(self.ffmpeg)) and os.path.isfile(self.movie)

    def path(self, index: int) -> Path | None:
        """The picture of frame ``index`` (from 0), None when it is not cached."""
        picture = self._picture(index)
        if not picture.is_file():
            return None
        self._touch()
        return picture

    def ensure(self, index: int) -> list[Path]:
        """Pull the missing frames of the window around ``index`` and return the window's
        pictures, none past the movie's real end. Blocks while ffmpeg runs; raises
        :class:`tik_manager5.media.MediaError`."""
        first = max(0, index - WINDOW // 4)
        end = self.frames if self._known_end is None else self._known_end
        last = min(end, index + 3 * WINDOW // 4)
        for start, count in self._missing(first, last):
            pulled = media.extract_frames(
                self.movie, self.folder, start, count, ffmpeg=media.find_ffmpeg(self.ffmpeg)
            )
            if len(pulled) < count:
                self._known_end = start + len(pulled)
                break  # the stretches after this one are past the end
        self._touch()
        return [p for p in map(self._picture, range(first, last)) if p.is_file()]

    @staticmethod
    def trim(root: Path, cap: int = CACHE_CAP) -> int:
        """Delete the least recently used movies' folders until ``root`` holds at most
        ``cap`` bytes of them; the bytes freed. Does nothing to a folder that is not a
        frame cache."""
        if Path(root).name != FOLDER:
            return 0
        try:
            with os.scandir(root) as entries:
                folders = [e.path for e in entries if e.is_dir(follow_symlinks=False)]
        except OSError:
            return 0  # nothing cached yet
        movies = sorted((*_usage(folder), folder) for folder in folders)
        total = sum(size for _used, size, _folder in movies)
        freed = 0
        for _used, size, folder in movies:
            if total - freed <= cap:
                break
            shutil.rmtree(folder, ignore_errors=True)
            freed += size - _usage(folder)[1]  # Windows keeps a picture that is open
        return freed

    def _picture(self, index: int) -> Path:
        return self.folder / f"{index:06d}.jpg"

    def _missing(self, first: int, last: int) -> list[tuple[int, int]]:
        """``(start, count)`` of each run of frames in ``[first, last)`` not cached yet."""
        runs: list[tuple[int, int]] = []
        for index in range(first, last):
            if self._picture(index).is_file():
                continue
            if runs and sum(runs[-1]) == index:
                runs[-1] = (runs[-1][0], runs[-1][1] + 1)
            else:
                runs.append((index, 1))
        return runs

    def _touch(self) -> None:
        """Mark the movie as just used, for :meth:`trim`."""
        with contextlib.suppress(OSError):
            os.utime(self.folder)


def _usage(folder: str) -> tuple[float, int]:
    """``(last used, bytes)`` of a movie's folder: the newest change of it or a file in it."""
    used, size = 0.0, 0
    with contextlib.suppress(OSError):
        used = os.stat(folder).st_mtime
    for parent, _folders, files in os.walk(folder):
        for name in files:
            with contextlib.suppress(OSError):  # another hub may be trimming too
                stat = os.stat(os.path.join(parent, name))
                used, size = max(used, stat.st_mtime), size + stat.st_size
    return used, size
