"""Subproject icons: Tik Manager 4's asset, sequence, episode, shot and global icons, redrawn
as vector shapes so they stay sharp at any size and screen scale.

Each icon is drawn on a 32 x 32 grid in TM4's colour for its type. The dark details (the
cube's edges, the film's holes, the TV screen, the reel's holes, the infinity sign) are cut
out, so the panel behind shows through as it did in TM4's PNGs. A deleted subproject gets
TM4's ghost in the same colour.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

__all__ = ["ICON_COLORS", "icon_kind", "subproject_pixmap"]

#: TM4's colour for each icon.
ICON_COLORS = {
    "asset": "#00BBB8",
    "sequence": "#00FF5A",
    "episode": "#AF51FF",
    "shot": "#0073FF",
    "global": "#FF8D1C",
}

# Subproject types that share an icon; anything else is "global", as in TM4.
_KINDS = {
    "asset": "asset",
    "character": "asset",
    "prop": "asset",
    "sequence": "sequence",
    "episode": "episode",
    "season": "episode",
    "show": "episode",
    "shot": "shot",
}

_cache: dict[tuple[str, bool, int, float, str], QPixmap] = {}


def icon_kind(subproject_type: str | None) -> str:
    """The icon a subproject type gets: asset, sequence, episode, shot or global."""
    return _KINDS.get((subproject_type or "").strip().lower(), "global")


def subproject_pixmap(
    subproject_type: str | None,
    size: int,
    deleted: bool = False,
    ratio: float = 1.0,
    color: str = "",
) -> QPixmap:
    """The icon for ``subproject_type`` at ``size`` logical pixels (``ratio`` is the screen's
    device pixel ratio), in ``color`` (the tree's one muted colour) or else TM4's colour."""
    kind = icon_kind(subproject_type)
    key = (kind, deleted, size, ratio, color)
    pixmap = _cache.get(key)
    if pixmap is None:
        pixels = max(1, round(size * ratio))
        pixmap = QPixmap(pixels, pixels)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(pixels / 32.0, pixels / 32.0)
        color = QColor(color or ICON_COLORS[kind])
        (_ghost if deleted else _DRAW[kind])(painter, color)
        painter.end()
        pixmap.setDevicePixelRatio(ratio)
        _cache[key] = pixmap
    return pixmap


def _cut(painter: QPainter) -> None:
    """Switch to erasing: what is drawn next becomes transparent."""
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
    painter.setBrush(Qt.GlobalColor.black)
    painter.setPen(Qt.PenStyle.NoPen)


def _fill(painter: QPainter, color: QColor) -> None:
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    painter.setBrush(color)
    painter.setPen(Qt.PenStyle.NoPen)


def _polygon(*points: tuple[float, float]) -> QPolygonF:
    return QPolygonF([QPointF(x, y) for x, y in points])


def _asset(painter: QPainter, color: QColor) -> None:
    """A cube seen from above a corner: three faces with gaps for edges."""
    _fill(painter, color)
    painter.drawPolygon(_polygon((16, 1.5), (29.5, 8.5), (16, 15.5), (2.5, 8.5)))
    painter.drawPolygon(_polygon((2.5, 10.5), (15, 17.3), (15, 30.5), (2.5, 23.7)))
    painter.drawPolygon(_polygon((17, 17.3), (29.5, 10.5), (29.5, 23.7), (17, 30.5)))


def _sequence(painter: QPainter, color: QColor) -> None:
    """Two film frames joined by a splice bar."""
    _fill(painter, color)
    painter.drawRoundedRect(QRectF(1.5, 8, 13, 16), 1.5, 1.5)
    painter.drawRoundedRect(QRectF(19.5, 8, 11, 16), 1.5, 1.5)
    painter.drawRect(QRectF(15.5, 4, 3, 24))
    painter.drawRoundedRect(QRectF(13.5, 1.5, 7, 3.5), 1.2, 1.2)
    painter.drawRoundedRect(QRectF(13.5, 27, 7, 3.5), 1.2, 1.2)
    _cut(painter)
    for x in (3.5, 7.5, 11):
        painter.drawRect(QRectF(x, 10, 2, 2))
        painter.drawRect(QRectF(x, 20, 2, 2))
    for x in (22, 26):
        painter.drawRect(QRectF(x, 10, 2, 2))
        painter.drawRect(QRectF(x, 20, 2, 2))


def _episode(painter: QPainter, color: QColor) -> None:
    """A television with two antennas."""
    _fill(painter, color)
    painter.setPen(QPen(color, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(QPointF(16, 9), QPointF(10, 2))
    painter.drawLine(QPointF(16, 9), QPointF(22, 2))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(QRectF(1, 9, 30, 22), 3, 3)
    _cut(painter)
    painter.drawRoundedRect(QRectF(4.5, 12.5, 16.5, 15), 2, 2)
    painter.drawRect(QRectF(23.5, 13.5, 5, 1.6))
    painter.drawRect(QRectF(23.5, 16.5, 5, 1.6))
    painter.drawEllipse(QPointF(26, 24), 2.1, 2.1)


def _shot(painter: QPainter, color: QColor) -> None:
    """A film reel with its tail of film."""
    _fill(painter, color)
    painter.drawEllipse(QPointF(15, 15), 14.2, 14.2)
    painter.drawRect(QRectF(15, 28, 16.5, 3))
    _cut(painter)
    for x, y in ((15, 5.8), (23.8, 12.2), (20.4, 22.6), (9.6, 22.6), (6.2, 12.2)):
        painter.drawEllipse(QPointF(x, y), 3.4, 3.4)
    painter.drawEllipse(QPointF(15, 15), 1.1, 1.1)


def _global(painter: QPainter, color: QColor) -> None:
    """A disc with an infinity sign."""
    _fill(painter, color)
    painter.drawEllipse(QPointF(16, 16), 14.5, 14.5)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(Qt.GlobalColor.black, 2.3))
    path = QPainterPath(QPointF(16, 16))
    path.cubicTo(QPointF(19.5, 11), QPointF(26, 10.5), QPointF(26, 16))
    path.cubicTo(QPointF(26, 21.5), QPointF(19.5, 21), QPointF(16, 16))
    path.cubicTo(QPointF(12.5, 11), QPointF(6, 10.5), QPointF(6, 16))
    path.cubicTo(QPointF(6, 21.5), QPointF(12.5, 21), QPointF(16, 16))
    painter.drawPath(path)


def _ghost(painter: QPainter, color: QColor) -> None:
    """TM4's ghost, for a deleted subproject."""
    _fill(painter, color)
    path = QPainterPath(QPointF(3, 30))
    path.lineTo(3, 15)
    path.arcTo(QRectF(3, 2, 26, 26), 180, -180)
    path.lineTo(29, 30)
    for x, y in ((25.5, 26.5), (22, 30), (19, 26.5), (16, 30), (13, 26.5), (10, 30)):
        path.lineTo(x, y)
    path.lineTo(6.5, 26.5)
    path.closeSubpath()
    painter.drawPath(path)
    _cut(painter)
    painter.drawEllipse(QPointF(11.5, 14), 3, 3)
    painter.drawEllipse(QPointF(20.5, 14), 3, 3)


_DRAW: dict[str, Callable[[QPainter, QColor], None]] = {
    "asset": _asset,
    "sequence": _sequence,
    "episode": _episode,
    "shot": _shot,
    "global": _global,
}
