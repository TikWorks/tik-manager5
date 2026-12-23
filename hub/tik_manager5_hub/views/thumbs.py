"""Thumbnails loaded off the UI thread, each read from disk at most once.

On a share every file call costs milliseconds, so painting a row must never touch the
disk. ``Thumbnails.get(path, w, h)`` answers from memory: the pixmap when it is loaded,
None while it loads (the caller draws a placeholder) or when the file is missing. The
first ``get`` of a path queues a load on a small thread pool; ``loaded`` fires (on the UI
thread) when it lands, and views repaint. Loads are newest-first, so the rows on screen
come in before ones scrolled past.

A work version's thumbnail is written once when the version is saved, so a loaded image
stays valid (a replacement is a new file, TM5-151). A missing one may still be syncing from
another machine: ``forget_missing()`` (every Refresh, live updates too) reads those again on
their next ``get``. ``clear()`` forgets everything.

``fit=True`` scales the image to fit inside the box, keeping all of it (the caller
letterboxes it); the default fills the box and crops the middle.
"""

from __future__ import annotations

import threading
from collections import OrderedDict

from PySide6.QtCore import QByteArray, QDataStream, QObject, QRect, QSize, Qt, Signal, Slot
from PySide6.QtGui import QImage, QImageReader, QPixmap

__all__ = ["Thumbnails", "is_image", "thumbnails"]

_MISSING = object()
_FORMATS: set[str] = set()


def is_image(path: str | None) -> bool:
    """True when Qt reads files with ``path``'s extension (a file work's image)."""
    if not path:
        return False
    if not _FORMATS:
        _FORMATS.update(bytes(f).decode().lower() for f in QImageReader.supportedImageFormats())
    return path.rsplit(".", 1)[-1].lower() in _FORMATS if "." in path else False


def _load(path: str, width: int, height: int, fit: bool = False) -> QImage | None:
    """``path`` scaled to fill width x height and centre-cropped (``fit``: scaled to fit
    inside it, uncropped); None when unreadable."""
    # Read the bytes in Python, which lets other threads run while the share answers.
    # Qt's own file reads hold the interpreter lock, so on a share every thumbnail
    # opened that way froze the window for the length of the network round trip.
    try:
        with open(path, "rb") as stream:
            data = QByteArray(stream.read())
    except OSError:
        return None
    # The reader must not get a QBuffer made here: Qt calls such a buffer back through
    # Python while it holds its image plugin lock, and the UI thread, loading any icon with
    # the interpreter lock held, waits for that same lock: the window froze for good.
    # A data stream's buffer is Qt's own and never needs Python. (QImage.fromData is safe
    # too, but holds the interpreter lock for the whole decode, 0.1 s for a 4K frame.)
    stream = QDataStream(data)  # owns the buffer: must outlive the reader
    reader = QImageReader(stream.device())
    size = reader.size()
    if size.isValid() and size.width() > 0 and size.height() > 0:
        # Decode straight at the target size: much less work for big frames.
        if fit:
            scale = min(width / size.width(), height / size.height(), 1.0)
            reader.setScaledSize(
                QSize(max(1, round(size.width() * scale)), max(1, round(size.height() * scale)))
            )
            image = reader.read()
            return None if image.isNull() else image
        scale = max(width / size.width(), height / size.height())
        w = max(width, round(size.width() * scale))
        h = max(height, round(size.height() * scale))
        reader.setScaledSize(QSize(w, h))
    image = reader.read()
    if image.isNull():
        return None
    if fit:
        if image.width() > width or image.height() > height:
            image = image.scaled(
                width,
                height,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        return image
    if image.width() != width or image.height() != height:
        image = image.scaled(
            width,
            height,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        x = max(0, (image.width() - width) // 2)
        y = max(0, (image.height() - height) // 2)
        image = image.copy(QRect(x, y, width, height))
    return image


def _weight(entry: object) -> int:
    """Roughly how many bytes a cached thumbnail holds."""
    return entry.width() * entry.height() * 4 if isinstance(entry, QPixmap) else 0


class Thumbnails(QObject):
    """A memory cache of scaled thumbnails, filled by background threads."""

    loaded = Signal(str)
    _landed = Signal(object, object)  # key, QImage or None (worker -> UI thread)

    def __init__(self, workers: int = 3, limit: int = 600, limit_mb: int = 128):
        super().__init__()
        self._cache: OrderedDict[tuple, object] = OrderedDict()
        self._queue: list[tuple] = []
        self._queued: set[tuple] = set()
        self._limit = limit
        self._limit_bytes = limit_mb * 1024 * 1024
        self._bytes = 0
        self._cond = threading.Condition()
        self._generation = 0
        self._landed.connect(self._on_landed, Qt.ConnectionType.QueuedConnection)
        for n in range(workers):
            threading.Thread(target=self._work, name=f"tik-thumbs-{n}", daemon=True).start()

    def get(self, path: str | None, width: int, height: int, fit: bool = False) -> QPixmap | None:
        if not path:
            return None
        key = (path, width, height, fit)
        found = self._cache.get(key)
        if found is not None:
            self._cache.move_to_end(key)
            return None if found is _MISSING else found  # type: ignore[return-value]
        with self._cond:
            if key not in self._queued:
                self._queued.add(key)
                self._queue.append(key)
                self._cond.notify()
        return None

    def missing(self, path: str | None, width: int, height: int, fit: bool = False) -> bool:
        """True once a load found no readable image at ``path``."""
        return bool(path) and self._cache.get((path, width, height, fit)) is _MISSING

    def forget_missing(self) -> None:
        """Forget the paths found missing, so their next ``get`` reads them again (a
        thumbnail saved on another machine may have synced since). UI thread only."""
        for key in [k for k, v in self._cache.items() if v is _MISSING]:
            del self._cache[key]  # a missing one weighs nothing

    def clear(self) -> None:
        with self._cond:
            self._generation += 1
            self._queue.clear()
            self._queued.clear()
        self._cache.clear()
        self._bytes = 0

    def _work(self) -> None:
        while True:
            with self._cond:
                while not self._queue:
                    self._cond.wait()
                key = self._queue.pop()  # newest first: what was just painted
                generation = self._generation
            try:
                image = _load(*key)
            except Exception:  # a bad file is a missing thumbnail, never a crash
                image = None
            with self._cond:
                if generation != self._generation:
                    continue
            try:
                self._landed.emit(key, image)
            except RuntimeError:  # the hub is closing and this cache is gone
                return

    @Slot(object, object)
    def _on_landed(self, key, image) -> None:
        with self._cond:
            if key not in self._queued:
                return  # cleared meanwhile
            self._queued.discard(key)
        self._cache[key] = _MISSING if image is None else QPixmap.fromImage(image)
        self._bytes += _weight(self._cache[key])
        # The details panel's pictures are big (TM5-195): kept by weight as well as count.
        while len(self._cache) > 1 and (
            len(self._cache) > self._limit or self._bytes > self._limit_bytes
        ):
            self._bytes -= _weight(self._cache.popitem(last=False)[1])
        self.loaded.emit(key[0])


_instance: list[Thumbnails] = []


def thumbnails() -> Thumbnails:
    """The hub's one thumbnail cache (made on first use, on the UI thread)."""
    if not _instance:
        _instance.append(Thumbnails())
    return _instance[0]
