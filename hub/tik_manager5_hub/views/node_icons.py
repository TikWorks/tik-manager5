"""The project tree's icons for a row of any tree of it (Save New Work, the version
pickers), as the main window's tree draws them: a subproject's TM4 icon in its TM4 colour,
a category's ring in the accent colour, and a work's DCC logo."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap

from tik_manager5_hub import theme
from tik_manager5_hub.views.dcc_icons import dcc_icon
from tik_manager5_hub.views.icons import subproject_pixmap

__all__ = ["ICON_SIZE", "category_pixmap", "node_icon"]

#: The icons' size in a tree, in logical pixels (the main tree's).
ICON_SIZE = 16


def category_pixmap(color: str, size: int = ICON_SIZE, ratio: float = 1.0) -> QPixmap:
    """A category's ring, as the main tree draws it: 8 px across, 1.4 px wide."""
    pixels = max(1, round(size * ratio))
    pixmap = QPixmap(pixels, pixels)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(pixels / size, pixels / size)
    painter.setPen(QPen(QColor(color), 1.4))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    middle = size / 2
    painter.drawEllipse(round(middle - 4), round(middle - 4), 8, 8)
    painter.end()
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def node_icon(node: dict[str, Any], ratio: float = 1.0) -> QIcon | None:
    """The icon of a ``project.tree`` node's row, or None (a project, a task)."""
    kind = node.get("kind")
    deleted = bool(node.get("deleted"))
    if kind == "subproject":
        return QIcon(subproject_pixmap(node.get("type"), ICON_SIZE, deleted, ratio))
    if kind == "category":
        palette = theme.current()
        return QIcon(category_pixmap(palette.stale if deleted else palette.accent, ratio=ratio))
    if kind == "work":
        return dcc_icon(node.get("type"))
    return None
