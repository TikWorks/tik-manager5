"""Thumbnails beyond the list (TM5-151): grab a screen region, prepare an image file, and
the lightbox.

``grab_region`` is TM4's screen region snapshot: the screen under the cursor is frozen,
dimmed, and the artist drags a rectangle over it (Esc cancels). It grabs at the screen's
device pixel ratio, so a HiDPI screen gives a sharp image. ``prepare_image`` turns any
image Qt reads into what a thumbnail is: animated GIF and WebP stay as they are, the rest
becomes a real JPEG no larger than ``MAX_SIDE`` (TM4 wrote PNG bytes into ``.jpg`` files).

``Lightbox`` is the full view on Space or a click: borderless and full-frame as TM4's,
over the screen the hub is on, the image fitted with its aspect ratio kept. The mouse
wheel zooms, dragging pans, the arrow keys step through the versions, Esc or a click
closes it. GIF and WebP play. A caption says which version, who captured the image and
when.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEventLoop, QPoint, QRect, Qt, QTimer, Signal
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
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

__all__ = [
    "PICKABLE",
    "Lightbox",
    "RegionGrabber",
    "clipboard_file",
    "clipboard_image",
    "grab_region",
    "is_animated",
    "prepare_image",
]

#: Image files a thumbnail can be made from: anything else Qt reads becomes a JPEG.
PICKABLE = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".tga")
#: Animated formats kept as they are (the hub plays them on hover and in the lightbox).
ANIMATED = (".gif", ".webp")
#: A thumbnail made from a big image is scaled to fit this square.
MAX_SIDE = 1920


def is_animated(path: str | None) -> bool:
    if not path or not path.lower().endswith(ANIMATED):
        return False
    reader = QImageReader(path)
    return reader.supportsAnimation() and reader.imageCount() != 1


def clipboard_file() -> str:
    """The one image file copied to the clipboard (a GIF stays animated), else ""."""
    mime = QGuiApplication.clipboard().mimeData()
    files = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()] if mime else []
    if len(files) == 1 and files[0].lower().endswith(PICKABLE):
        return os.path.normpath(files[0])
    return ""


def clipboard_image() -> QImage:
    """The picture on the clipboard (a null image when there is none)."""
    return QGuiApplication.clipboard().image()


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
    """TM4's screen region snapshot, on every monitor: the hub's window steps aside, each
    screen is frozen and dimmed, and the artist drags over whichever one holds the shot.
    The hub comes back to the front afterwards."""
    if window is not None:
        window.hide()
    loop = QEventLoop()
    QTimer.singleShot(250, loop.quit)  # let the window manager redraw what was under it
    loop.exec()
    screens = QGuiApplication.screens() or [QGuiApplication.primaryScreen()]
    grabbers = [RegionGrabber(s.grabWindow(0), s.geometry()) for s in screens if s is not None]
    chosen: list[QImage | None] = [None]

    def done(grabber: RegionGrabber) -> None:
        chosen[0] = grabber.chosen
        loop.quit()

    for grabber in grabbers:
        grabber.finished.connect(lambda g=grabber: done(g))
        grabber.show()
    under = QGuiApplication.screenAt(QCursor.pos())
    first = next((g for g, s in zip(grabbers, screens) if s is under), grabbers[0])
    first.activateWindow()
    loop.exec()
    for grabber in grabbers:
        grabber.blockSignals(True)
        grabber.close()
        grabber.deleteLater()
    if window is not None:
        window.show()
        window.raise_()
        window.activateWindow()
    return chosen[0]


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
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        # The lightbox paints the backdrop; the view only draws the image over it.
        self.setStyleSheet("background: transparent; border: none;")
        self.viewport().setAutoFillBackground(False)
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


#: The share of the screen a fitted image fills, as TM4's lightbox.
FILL = 0.9
#: The dimmed backdrop behind the image.
BACKDROP = QColor(6, 7, 9, 232)


class Lightbox(QDialog):
    """The full view of one thumbnail among ``items`` (``{path, title}``); ``describe(item)``
    gives the caption (who captured it and when), read when an item is shown.

    Borderless and full-frame, as TM4's: it covers the screen the hub is on with a dimmed
    backdrop and the image fitted in the middle, scaled up when the thumbnail is small.
    It is a child of the hub's window, so it stays above the DCC the hub is parented to."""

    def __init__(
        self,
        items: list[dict[str, Any]],
        index: int = 0,
        describe: Callable[[dict[str, Any]], str] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setModal(True)
        self.setWindowTitle("Thumbnail")
        self.items = items
        self.index = max(0, min(index, len(items) - 1))
        self.describe = describe
        self.movie: QMovie | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 18, 28, 22)
        layout.setSpacing(10)
        top = QHBoxLayout()
        self.title = QLabel("")
        self.title.setStyleSheet("color: white; font-size: 15px; font-weight: 600;")
        top.addWidget(self.title)
        top.addStretch(1)
        self.hint = QLabel("")
        self.hint.setStyleSheet("color: rgba(255, 255, 255, 150);")
        top.addWidget(self.hint)
        layout.addLayout(top)
        self.scene = QGraphicsScene(self)
        self.view = _View(self.scene)
        self.view.clicked.connect(self.accept)
        self.item = QGraphicsPixmapItem()
        self.item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.scene.addItem(self.item)
        layout.addWidget(self.view, 1)
        self.caption = QLabel("")
        self.caption.setWordWrap(True)
        self.caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.caption.setStyleSheet("color: rgba(255, 255, 255, 190);")
        layout.addWidget(self.caption)
        self.setGeometry(self._screen_rect(parent))
        self.show_item(self.index)

    @staticmethod
    def _screen_rect(parent: QWidget | None) -> QRect:
        """The whole screen the hub is on (else the one under the cursor)."""
        screen = parent.window().screen() if parent is not None else None
        screen = screen or QGuiApplication.screenAt(QCursor.pos())
        screen = screen or QGuiApplication.primaryScreen()
        return screen.geometry() if screen is not None else QRect(0, 0, 1280, 800)

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt's name
        painter = QPainter(self)
        painter.fillRect(self.rect(), BACKDROP)

    def current(self) -> dict[str, Any]:
        return self.items[self.index]

    def show_item(self, index: int) -> None:
        self.index = max(0, min(index, len(self.items) - 1))
        item = self.items[self.index]
        self._drop_movie()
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
        self.view.zoom = 1.0
        self._fit()
        title = str(item.get("title") or "")
        where = f"  ({self.index + 1} of {len(self.items)})" if len(self.items) > 1 else ""
        self.title.setText(title + where)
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
        steps = "  ·  ← → versions" if len(self.items) > 1 else ""
        self.hint.setText(f"Click or Esc to close{steps}  ·  wheel zooms")
        self.setWindowTitle(title or "Thumbnail")

    def _drop_movie(self) -> None:
        """Stop and free the shown animation, so it decodes nothing and lets go of its file."""
        if self.movie is not None:
            self.movie.stop()
            self.movie.deleteLater()
            self.movie = None

    def done(self, result: int) -> None:
        self._drop_movie()  # a closed lightbox animates nothing
        super().done(result)

    def _fit(self) -> None:
        """The whole image in the middle, filling ``FILL`` of the view: a small thumbnail
        is scaled up, as TM4's lightbox did."""
        self.view.resetTransform()
        if self.item.pixmap().isNull():
            return
        size = self.item.boundingRect().size()
        room = self.view.viewport().size()
        if size.width() <= 0 or size.height() <= 0 or room.width() <= 1:
            return
        scale = FILL * min(room.width() / size.width(), room.height() / size.height())
        self.view.scale(scale, scale)
        self.view.centerOn(self.item)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.view.zoom == 1.0:
            self._fit()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.activateWindow()
        self.setFocus()
        self._fit()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - a click on the backdrop
        if event.button() == Qt.MouseButton.LeftButton:
            self.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        key = event.key()
        if key in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            self.show_item(self.index + 1)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self.show_item(self.index - 1)
        elif key in (Qt.Key.Key_Space, Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.accept()
        else:
            super().keyPressEvent(event)
