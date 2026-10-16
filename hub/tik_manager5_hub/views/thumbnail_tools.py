"""Thumbnails beyond the list (TM5-151): grab a screen region, prepare an image file, and
the lightbox.

``grab_region`` is TM4's screen region snapshot: the screen under the cursor is frozen,
dimmed, and the artist drags a rectangle over it (Esc cancels). It grabs at the screen's
device pixel ratio, so a HiDPI screen gives a sharp image. ``prepare_image`` turns any
image Qt reads into what a thumbnail is: animated GIF and WebP stay as they are, the rest
becomes a real JPEG no larger than ``MAX_SIDE`` (TM4 wrote PNG bytes into ``.jpg`` files).

``Lightbox`` is the full view on Space or a click: aspect ratio kept, the mouse wheel
zooms, dragging pans, the arrow keys step through the versions, Esc or a click closes
it. GIF and WebP play. A caption says which version, who captured the image and when.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEventLoop, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QGuiApplication,
    QImage,
    QImageReader,
    QKeyEvent,
    QMovie,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QDialog,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.theme import set_role

__all__ = ["Lightbox", "RegionGrabber", "grab_region", "is_animated", "prepare_image"]

#: Animated formats kept as they are (the hub plays them on hover and in the lightbox).
ANIMATED = (".gif", ".webp")
#: A thumbnail made from a big image is scaled to fit this square.
MAX_SIDE = 1920


def is_animated(path: str | None) -> bool:
    if not path or not path.lower().endswith(ANIMATED):
        return False
    reader = QImageReader(path)
    return reader.supportsAnimation() and reader.imageCount() != 1


def save_jpeg(image: QImage, folder: str | None = None, size: tuple[int, int] | None = None) -> str:
    """``image`` as a JPEG in a new temporary file; returns its path. With ``size`` (the
    project's thumbnail resolution, TM5-165) a bigger image is scaled to fit in it, whole."""
    width, height = size if size else (MAX_SIDE, MAX_SIDE)
    if image.width() > width or image.height() > height:
        image = image.scaled(
            width,
            height,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    handle, path = tempfile.mkstemp(prefix="tik_thumbnail_", suffix=".jpg", dir=folder)
    os.close(handle)
    if not image.convertToFormat(QImage.Format.Format_RGB888).save(path, "JPG", 92):
        os.remove(path)
        raise OSError("could not write the thumbnail image")
    return path


def prepare_image(path: str, size: tuple[int, int] | None = None) -> tuple[str, bool]:
    """``(path to copy in, temporary)``: an animated GIF or WebP as it is, anything else Qt
    reads as a JPEG, fitted in ``size``. Raises ValueError when it is not an image."""
    if is_animated(path):
        return path, False
    image = QImage(path)
    if image.isNull():
        raise ValueError(f"{os.path.basename(path)} is not an image the hub can read")
    return save_jpeg(image, size=size), True


class RegionGrabber(QWidget):
    """The frozen screen; drag a rectangle over it. ``chosen`` is the cropped image (or
    None when cancelled) once ``finished`` fires."""

    finished = Signal()

    def __init__(self, shot: QPixmap, geometry: QRect):
        super().__init__(
            None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self.shot = shot
        self.chosen: QImage | None = None
        self._start: QPoint | None = None
        self._end: QPoint | None = None
        self.setGeometry(geometry)

    def selection(self) -> QRect:
        if self._start is None or self._end is None:
            return QRect()
        return QRect(self._start, self._end).normalized()

    def crop(self, rect: QRect) -> QImage:
        """``rect`` in widget coordinates, cut from the shot at its device pixel ratio."""
        ratio = self.shot.devicePixelRatio() or 1.0
        scaled = QRect(
            round(rect.x() * ratio),
            round(rect.y() * ratio),
            round(rect.width() * ratio),
            round(rect.height() * ratio),
        )
        return self.shot.copy(scaled).toImage()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt's name
        painter = QPainter(self)
        painter.drawPixmap(self.rect(), self.shot)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 120))
        chosen = self.selection()
        if not chosen.isEmpty():
            ratio = self.shot.devicePixelRatio() or 1.0
            source = QRect(
                round(chosen.x() * ratio),
                round(chosen.y() * ratio),
                round(chosen.width() * ratio),
                round(chosen.height() * ratio),
            )
            painter.drawPixmap(chosen, self.shot, source)
            painter.setPen(QPen(QColor("#ff8a00"), 2))
            painter.drawRect(chosen)
            painter.setPen(QColor("white"))
            painter.drawText(
                chosen.bottomLeft() + QPoint(4, 18), f"{chosen.width()} x {chosen.height()}"
            )
        else:
            painter.setPen(QColor("white"))
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "Drag over the part of the screen to use as the thumbnail. Esc cancels.",
            )

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = self._end = event.position().toPoint()
            self.update()
        else:
            self.finish(None)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._start is not None:
            self._end = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._start is None:
            return
        self._end = event.position().toPoint()
        chosen = self.selection()
        self.finish(self.crop(chosen) if chosen.width() > 4 and chosen.height() > 4 else None)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.finish(None)

    def finish(self, image: QImage | None) -> None:
        self.chosen = image
        self.close()
        self.finished.emit()


def grab_region(window: QWidget | None = None) -> QImage | None:
    """TM4's screen region snapshot. The hub's window steps aside while the screen under
    the cursor is captured, then the artist drags over the frozen image."""
    if window is not None:
        window.hide()
    loop = QEventLoop()
    QTimer.singleShot(250, loop.quit)  # let the window manager redraw what was under it
    loop.exec()
    screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
    shot = screen.grabWindow(0)
    grabber = RegionGrabber(shot, screen.geometry())
    grabber.finished.connect(loop.quit)
    grabber.show()
    grabber.activateWindow()
    loop.exec()
    if window is not None:
        window.show()
        window.raise_()
    return grabber.chosen


class _View(QGraphicsView):
    """Wheel zooms, drag pans; a click without a drag closes the lightbox."""

    clicked = Signal()

    def __init__(self, scene: QGraphicsScene):
        super().__init__(scene)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet("background: #0b0b0d; border: none;")
        self.zoom = 1.0
        self._pressed: QPoint | None = None

    def wheelEvent(self, event) -> None:  # noqa: N802
        step = 1.2 if event.angleDelta().y() > 0 else 1 / 1.2
        self.zoom = max(0.1, min(20.0, self.zoom * step))
        self.scale(step, step)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._pressed = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        super().mouseReleaseEvent(event)
        if self._pressed is not None:
            moved = (event.position().toPoint() - self._pressed).manhattanLength()
            self._pressed = None
            if moved < 4:
                self.clicked.emit()


class Lightbox(QDialog):
    """The full view of one thumbnail among ``items`` (``{path, title}``); ``describe(item)``
    gives the caption (who captured it and when), read when an item is shown."""

    def __init__(
        self,
        items: list[dict[str, Any]],
        index: int = 0,
        describe: Callable[[dict[str, Any]], str] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Thumbnail")
        self.items = items
        self.index = max(0, min(index, len(items) - 1))
        self.describe = describe
        self.movie: QMovie | None = None
        self.resize(1100, 720)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.scene = QGraphicsScene(self)
        self.view = _View(self.scene)
        self.view.clicked.connect(self.accept)
        self.item = QGraphicsPixmapItem()
        self.item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.scene.addItem(self.item)
        layout.addWidget(self.view, 1)
        self.caption = QLabel("")
        self.caption.setWordWrap(True)
        self.caption.setContentsMargins(14, 8, 14, 10)
        set_role(self.caption, "muted")
        layout.addWidget(self.caption)
        self.show_item(self.index)

    def current(self) -> dict[str, Any]:
        return self.items[self.index]

    def show_item(self, index: int) -> None:
        self.index = max(0, min(index, len(self.items) - 1))
        item = self.items[self.index]
        if self.movie is not None:
            self.movie.stop()
            self.movie = None
        path = item.get("path") or ""
        pixmap = QPixmap()
        if is_animated(path):
            self.movie = QMovie(path, parent=self)
            self.movie.frameChanged.connect(
                lambda _n: self.item.setPixmap(self.movie.currentPixmap()) if self.movie else None
            )
            self.movie.start()
            pixmap = self.movie.currentPixmap()
        elif path:
            pixmap = QPixmap(path)
        self.item.setPixmap(pixmap)
        self.scene.setSceneRect(self.item.boundingRect())
        self.view.resetTransform()
        self.view.zoom = 1.0
        self._fit()
        title = str(item.get("title") or "")
        where = f"  ({self.index + 1} of {len(self.items)})" if len(self.items) > 1 else ""
        about = ""
        if self.describe is not None:
            try:
                about = self.describe(item)
            except Exception:  # a caption never stops the view
                about = ""
        if pixmap.isNull():
            about = "No thumbnail." + (f" {about}" if about else "")
        size = f"{pixmap.width()} x {pixmap.height()}" if not pixmap.isNull() else ""
        self.caption.setText("  ·  ".join(t for t in (title + where, about, size) if t))
        self.setWindowTitle(title or "Thumbnail")

    def _fit(self) -> None:
        if not self.item.pixmap().isNull():
            self.view.fitInView(self.item, Qt.AspectRatioMode.KeepAspectRatio)
            if self.view.transform().m11() > 1.0:  # never blow a small image up
                self.view.resetTransform()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.view.zoom == 1.0:
            self._fit()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        key = event.key()
        if key in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            self.show_item(self.index + 1)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self.show_item(self.index - 1)
        elif key in (Qt.Key.Key_Space, Qt.Key.Key_Escape):
            self.accept()
        else:
            super().keyPressEvent(event)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(1100, 720)
