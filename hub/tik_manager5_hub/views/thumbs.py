"""Thumbnails loaded off the UI thread, each read from disk at most once.

On a share every file call costs milliseconds, so painting a row must never touch the
disk. ``Thumbnails.get(path, w, h)`` answers from memory: the pixmap when it is loaded,
None while it loads (the caller draws a placeholder) or when the file is missing. The
first ``get`` of a path queues a load on a small thread pool; ``loaded`` fires (on the UI
thread) when it lands, and views repaint. Loads are newest-first, so the rows on screen
come in before ones scrolled past.

A work version's thumbnail is written once when the version is saved, so a loaded image
stays valid; ``clear()`` (Refresh) forgets everything.
"""

from __future__ import annotations

import threading
from collections import OrderedDict

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QRect, QSize, Qt, Signal, Slot
from PySide6.QtGui import QImage, QImageReader, QPixmap

__all__ = ["Thumbnails", "thumbnails"]

_MISSING = object()


def _load(path: str, width: int, height: int) -> QImage | None:
    """``path`` scaled to fill width x height and centre-cropped; None when unreadable."""
    # Read the bytes in Python, which lets other threads run while the share answers.
    # Qt's own file reads hold the interpreter lock, so on a share every thumbnail
    # opened that way froze the window for the length of the network round trip.
    try:
        with open(path, "rb") as stream:
            data = QByteArray(stream.read())
    except OSError:
        return None
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    size = reader.size()
    if size.isValid() and size.width() > 0 and size.height() > 0:
        # Decode straight at the target size: much less work for big frames.
        scale = max(width / size.width(), height / size.height())
        w = max(width, round(size.width() * scale))
        h = max(height, round(size.height() * scale))
        reader.setScaledSize(QSize(w, h))
    image = reader.read()
    if image.isNull():
        return None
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


class Thumbnails(QObject):
    """A memory cache of scaled thumbnails, filled by background threads."""

    loaded = Signal(str)
    _landed = Signal(object, object)  # key, QImage or None (worker -> UI thread)

    def __init__(self, workers: int = 3, limit: int = 600):
        super().__init__()
        self._cache: OrderedDict[tuple, object] = OrderedDict()
        self._queue: list[tuple] = []
        self._queued: set[tuple] = set()
        self._limit = limit
        self._cond = threading.Condition()
        self._generation = 0
        self._landed.connect(self._on_landed, Qt.ConnectionType.QueuedConnection)
        for n in range(workers):
            threading.Thread(target=self._work, name=f"tik-thumbs-{n}", daemon=True).start()

    def get(self, path: str | None, width: int, height: int) -> QPixmap | None:
        if not path:
            return None
        key = (path, width, height)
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

    def missing(self, path: str | None, width: int, height: int) -> bool:
        """True once a load found no readable image at ``path``."""
        return bool(path) and self._cache.get((path, width, height)) is _MISSING

    def clear(self) -> None:
        with self._cond:
            self._generation += 1
            self._queue.clear()
            self._queued.clear()
        self._cache.clear()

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
        while len(self._cache) > self._limit:
            self._cache.popitem(last=False)
        self.loaded.emit(key[0])


_instance: list[Thumbnails] = []


def thumbnails() -> Thumbnails:
    """The hub's one thumbnail cache (made on first use, on the UI thread)."""
    if not _instance:
        _instance.append(Thumbnails())
    return _instance[0]
