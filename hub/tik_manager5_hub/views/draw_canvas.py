"""The picture a reviewer draws on (TM5-200).

It shows one picture, letterboxed, and the strokes drawn on it. A stroke is the engine's
``{id, tool, colour, width, points}`` (``engine.reviews.add_note``): its points run from 0 to
1 across the picture, not across the widget, and its width is a fraction of the picture's
height, so a drawing fits the same frame at any size. A text stroke has one point, its top
left corner, its ``text``, and its letters' height as ``width``.

Two layers are shown. The reviewer's own drawing is what ``strokes`` gives, what the pen,
the eraser, ``undo`` and ``clear`` change and what ``burned`` paints. Strokes set with
``editable=False`` (a saved note's drawing) are shown under it and never change.

``review_window`` imports this, and only once a review is opened.
"""

from __future__ import annotations

import copy
import math
import uuid
from collections.abc import Collection
from typing import Any

from PySide6.QtCore import QEvent, QPointF, QRectF, QSizeF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
)
from PySide6.QtWidgets import QLineEdit, QWidget

from tik_manager5.engine.reviews import MAX_POINTS, MAX_STROKES
from tik_manager5.engine.reviews import TOOLS as ENGINE_TOOLS
from tik_manager5_hub import theme

__all__ = ["DrawCanvas", "paint_strokes"]

#: A line's width and a text's height, as fractions of the picture's height.
LINE_WIDTH = 0.006
TEXT_HEIGHT = 0.04
#: How near the eraser must come to a stroke, in pixels of the widget.
REACH = 6.0
#: A pen point is kept once it is this many pixels from the one before.
STEP = 1.5
#: The two corners of each.
_SHAPES = ("arrow", "box", "circle")


def _at(point: Any, rect: QRectF) -> QPointF:
    return QPointF(rect.left() + point[0] * rect.width(), rect.top() + point[1] * rect.height())


def _text_font(stroke: dict[str, Any], rect: QRectF, base: QFont) -> QFont:
    font = QFont(base)
    font.setPixelSize(max(6, round(stroke["width"] * rect.height())))
    font.setBold(True)
    return font


def _text_rect(stroke: dict[str, Any], rect: QRectF, base: QFont) -> QRectF:
    """Where a text stroke's letters are, in ``rect``'s coordinates."""
    metrics = QFontMetricsF(_text_font(stroke, rect, base))
    size = QSizeF(metrics.horizontalAdvance(stroke["text"]), metrics.height())
    return QRectF(_at(stroke["points"][0], rect), size)


def _path(stroke: dict[str, Any], rect: QRectF) -> QPainterPath:
    """The line of a stroke that is not text, in ``rect``'s coordinates."""
    points = [_at(point, rect) for point in stroke["points"]]
    path = QPainterPath()
    tool = stroke["tool"]
    if tool in ("box", "circle") and len(points) > 1:
        box = QRectF(points[0], points[-1]).normalized()
        path.addRect(box) if tool == "box" else path.addEllipse(box)
        return path
    path.moveTo(points[0])
    if len(points) == 1:  # a dot: a line too short to see, for its round ends
        path.lineTo(points[0] + QPointF(0.01, 0))
        return path
    for point in points[1:]:
        path.lineTo(point)
    if tool == "arrow":
        tip, tail = points[-1], points[0]
        angle = math.atan2(tail.y() - tip.y(), tail.x() - tip.x())
        length = max(4 * stroke["width"], 0.03) * rect.height()
        for side in (-0.45, 0.45):
            path.moveTo(tip)
            path.lineTo(
                tip.x() + length * math.cos(angle + side), tip.y() + length * math.sin(angle + side)
            )
    return path


def paint_strokes(painter: QPainter, strokes: list[dict[str, Any]], rect: QRectF) -> None:
    """Paint ``strokes`` over a picture that fills ``rect``."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    base = painter.font()
    for stroke in strokes:
        colour = QColor(stroke["colour"])
        if stroke["tool"] == "text":
            painter.setFont(_text_font(stroke, rect, base))
            painter.setPen(colour)
            flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
            painter.drawText(_text_rect(stroke, rect, base), flags, stroke["text"])
            continue
        width = max(1.0, stroke["width"] * rect.height())
        cap, join = Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin
        painter.setPen(QPen(colour, width, Qt.PenStyle.SolidLine, cap, join))
        painter.drawPath(_path(stroke, rect))
    painter.restore()


class DrawCanvas(QWidget):
    #: None orange, cyan or yellow, which mean works, publish and "filtered" in the hub.
    COLOURS = ("#e5484d", "#f2f2f2", "#46a758", "#3e63dd", "#111111")
    TOOLS = (*ENGINE_TOOLS, "eraser")
    #: The reviewer's own drawing changed.
    changed = Signal()
    #: The picture was pressed: something is about to be drawn, typed or erased on it.
    pressed = Signal()
    #: The stroke, the erasing or the text that was going on ended (``is_drawing``).
    settled = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumSize(160, 90)
        self._image: QImage | None = None
        self._message = ""
        self._tool = "pen"
        self._colour = self.COLOURS[0]
        #: The reviewer's own drawing, and the states ``undo`` goes back to.
        self._strokes: list[dict[str, Any]] = []
        self._history: list[list[dict[str, Any]]] = []
        #: Shown under it and never changed here: a saved note's drawing.
        self._fixed: list[dict[str, Any]] = []
        #: The stroke under the mouse button, not one of ``_strokes`` yet.
        self._drawing: dict[str, Any] | None = None
        self._erasing = False
        #: Where a text is being typed.
        self._field: QLineEdit | None = None
        self._field_at: list[float] = []

    # -- what it shows -------------------------------------------------------------------

    def set_image(self, image: QImage | None) -> None:
        """Show ``image`` (None: nothing). The strokes stay: they are the caller's to set."""
        self._image = image if image is not None and not image.isNull() else None
        self._drop_field()
        if self._image is None:
            self._drawing = None
        self.setCursor(
            Qt.CursorShape.CrossCursor if self._image is not None else Qt.CursorShape.ArrowCursor
        )
        self.update()

    def has_image(self) -> bool:
        return self._image is not None

    def set_message(self, text: str) -> None:
        """What to say in place of a picture."""
        self._message = text
        self.update()

    def message(self) -> str:
        return self._message

    def picture_rect(self) -> QRectF:
        """Where the picture is in the widget: as large as fits, its ratio kept, centred."""
        if self._image is None:
            return QRectF()
        size = QSizeF(self._image.size()).scaled(
            QSizeF(self.size()), Qt.AspectRatioMode.KeepAspectRatio
        )
        left, top = (self.width() - size.width()) / 2, (self.height() - size.height()) / 2
        return QRectF(left, top, size.width(), size.height())

    def set_tool(self, name: str) -> None:
        if name not in self.TOOLS:
            raise ValueError(f"tool must be one of {', '.join(self.TOOLS)}, not {name!r}")
        self.keep_text()
        self._tool = name

    def tool(self) -> str:
        return self._tool

    def set_colour(self, hex: str) -> None:  # noqa: A002 - the interface's name
        if hex not in self.COLOURS:
            raise ValueError(f"colour must be one of {', '.join(self.COLOURS)}, not {hex!r}")
        self._colour = hex

    def colour(self) -> str:
        return self._colour

    # -- the strokes ---------------------------------------------------------------------

    def strokes(self) -> list[dict[str, Any]]:
        """The reviewer's own drawing, in the engine's shape."""
        return copy.deepcopy(self._strokes)

    def shown_strokes(self) -> list[dict[str, Any]]:
        """Every stroke shown: the read-only ones, then the reviewer's own."""
        return copy.deepcopy([*self._fixed, *self._strokes])

    def set_strokes(self, strokes: list[dict[str, Any]], *, editable: bool) -> None:
        """Replace the reviewer's own drawing (``editable``), or the read-only strokes shown
        under it, which leaves what is being drawn alone."""
        if editable:
            self._drop_field()
            self._drawing = None
            self._strokes, self._history = copy.deepcopy(list(strokes)), []
        else:
            self._fixed = copy.deepcopy(list(strokes))
        self.update()

    def clear(self) -> None:
        """Remove the reviewer's own drawing."""
        self._drop_field()
        if self._strokes:
            self._change([])

    def remove_strokes(self, ids: Collection[str]) -> None:
        """Take the strokes with these ids out of the reviewer's own drawing, for ``undo``
        too: they are saved. The others, and what is being drawn, stay."""
        states = [[s for s in state if s["id"] not in ids] for state in self._history]
        self._strokes = [s for s in self._strokes if s["id"] not in ids]
        after = [*states[1:], self._strokes]
        self._history = [state for state, then in zip(states, after) if state != then]
        self.update()

    def undo(self) -> None:
        """Take back the last stroke drawn, erased or cleared."""
        if self._history:
            self._strokes = self._history.pop()
            self.update()
            self.changed.emit()

    def burned(self) -> QImage:
        """The picture at its own size with the reviewer's own drawing painted on it; a
        null image when there is no picture."""
        if self._image is None:
            return QImage()
        out = self._image.convertToFormat(QImage.Format.Format_RGB32)
        painter = QPainter(out)
        paint_strokes(painter, self._strokes, QRectF(out.rect()))
        painter.end()
        return out

    def _change(self, strokes: list[dict[str, Any]]) -> None:
        self._history.append(self._strokes)
        self._strokes = strokes
        self.update()
        self.changed.emit()

    # -- drawing -------------------------------------------------------------------------

    def is_drawing(self) -> bool:
        """Whether a stroke or an erasing is under the mouse button, or a text is typed."""
        return self._drawing is not None or self._erasing or self._field is not None

    def finish(self) -> None:
        """End what is being drawn or typed here and now, and keep it."""
        self.keep_text()
        self._end_stroke()

    def _point(self, position: QPointF) -> list[float]:
        """``position`` in the widget as x, y from 0 to 1 across the picture."""
        rect = self.picture_rect()
        x = (position.x() - rect.left()) / rect.width()
        y = (position.y() - rect.top()) / rect.height()
        return [round(min(1.0, max(0.0, x)), 5), round(min(1.0, max(0.0, y)), 5)]

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt's name
        position = event.position()
        if event.button() != Qt.MouseButton.LeftButton or self._image is None:
            return
        if not self.picture_rect().contains(position):
            return
        self.pressed.emit()
        if self._tool == "eraser":
            self._erasing = True
            self._erase(position)
        elif self._tool == "text":
            self._ask_text(position)
        elif len(self._strokes) < MAX_STROKES:
            point = self._point(position)
            self._drawing = {
                "id": uuid.uuid4().hex,
                "tool": self._tool,
                "colour": self._colour,
                "width": LINE_WIDTH,
                "points": [point, list(point)] if self._tool in _SHAPES else [point],
            }
            self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if self._erasing:
            self._erase(event.position())
        elif self._drawing is not None:
            self._extend(event.position())

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._drawing is not None:
            self._extend(event.position())
        self._end_stroke()

    def _end_stroke(self) -> None:
        if self._drawing is None and not self._erasing:
            return
        self._erasing = False
        stroke, self._drawing = self._drawing, None
        if stroke is not None:
            points = stroke["points"]
            if stroke["tool"] in _SHAPES and points[0] == points[1]:
                self.update()  # a click: no shape
            else:
                self._change([*self._strokes, stroke])
        self.settled.emit()

    def _extend(self, position: QPointF) -> None:
        """Take the stroke being drawn to ``position``."""
        stroke = self._drawing
        points, point = stroke["points"], self._point(position)
        if stroke["tool"] in _SHAPES:
            points[1] = point
        else:
            rect = self.picture_rect()
            last = _at(points[-1], rect) - _at(point, rect)
            if math.hypot(last.x(), last.y()) < STEP:
                return
            if len(points) >= MAX_POINTS:  # a very long line keeps every other point
                del points[1::2]
            points.append(point)
        self.update()

    def _erase(self, position: QPointF) -> None:
        """Remove each of the reviewer's own strokes under ``position``, whole."""
        rect = self.picture_rect()
        kept = [s for s in self._strokes if not self._hit(s, rect, position)]
        if len(kept) != len(self._strokes):
            self._change(kept)

    def _hit(self, stroke: dict[str, Any], rect: QRectF, position: QPointF) -> bool:
        if stroke["tool"] == "text":
            box = _text_rect(stroke, rect, self.font())
            return box.adjusted(-REACH, -REACH, REACH, REACH).contains(position)
        near = QPainterPathStroker()
        near.setWidth(stroke["width"] * rect.height() + 2 * REACH)
        near.setCapStyle(Qt.PenCapStyle.RoundCap)
        near.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        return near.createStroke(_path(stroke, rect)).contains(position)

    # -- text ----------------------------------------------------------------------------

    def _ask_text(self, position: QPointF) -> None:
        """A field at ``position``: Enter keeps what was typed as a stroke, Escape not."""
        self.keep_text()
        field = QLineEdit(self)
        field.setObjectName("draw_text")
        field.setPlaceholderText("Text")
        field.installEventFilter(self)
        field.editingFinished.connect(self.keep_text)
        width = max(60, min(240, self.width() - round(position.x()) - 4))
        field.setGeometry(
            round(position.x()), round(position.y()), width, field.sizeHint().height()
        )
        self._field, self._field_at = field, self._point(position)
        field.show()
        field.setFocus()

    def keep_text(self) -> None:
        """Keep the text being typed, if any, as a stroke."""
        field, self._field = self._field, None
        if field is None:
            return
        text = field.text().strip()
        field.hide()
        field.deleteLater()
        if text and len(self._strokes) < MAX_STROKES:
            stroke = {
                "id": uuid.uuid4().hex,
                "tool": "text",
                "colour": self._colour,
                "width": TEXT_HEIGHT,
                "points": [self._field_at],
                "text": text,
            }
            self._change([*self._strokes, stroke])
        self.settled.emit()

    def _drop_field(self) -> None:
        field, self._field = self._field, None
        if field is not None:
            field.hide()
            field.deleteLater()
            self.settled.emit()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt's name
        escape = event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape
        if watched is self._field and escape:
            self._drop_field()
            self.setFocus()
            return True
        return super().eventFilter(watched, event)

    # -- painting ------------------------------------------------------------------------

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt's name
        palette = theme.current()
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(palette.background))
        rect = self.picture_rect()
        if rect.isEmpty():
            painter.setPen(QColor(palette.muted))
            flags = Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap
            painter.drawText(self.rect().adjusted(16, 16, -16, -16), flags, self._message)
            return
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(rect, self._image)
        shown = [*self._fixed, *self._strokes]
        if self._drawing is not None:
            shown.append(self._drawing)
        paint_strokes(painter, shown, rect)
