"""The project tree's icons for a row of any tree of it (the main window's, Save New
Work's, the version pickers'): a subproject's TM4 icon in its TM4 colour, a task's box in
its type's colour (checked once it is done), a category's ring in the accent colour, and
a work's DCC logo."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer

from tik_manager5_hub import icons, theme
from tik_manager5_hub.views.dcc_icons import dcc_icon
from tik_manager5_hub.views.icons import ICON_COLORS, icon_kind, subproject_pixmap
from tik_manager5_hub.views.task_status import status_of

__all__ = ["ICON_SIZE", "category_pixmap", "node_icon", "task_pixmap"]

#: The task box's files in the one icon folder (``tik_bridge.icons``), drawn white.
TASK_ICON = "tik_task.svg"
TASK_DONE_ICON = "tik_task_done.svg"

_tasks: dict[tuple[bool, str, int, float], QPixmap | None] = {}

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


def task_colour(node: dict[str, Any]) -> str:
    """A task's colour: its type's (asset, shot, global), as its subproject's icon."""
    return ICON_COLORS[icon_kind(str(node.get("task_kind") or "global"))]


def task_pixmap(
    color: str, done: bool = False, size: int = ICON_SIZE, ratio: float = 1.0
) -> QPixmap | None:
    """The task box (checked when ``done``) in ``color``: the white SVG in the icon
    folder, tinted. None when the folder has no such file."""
    key = (done, color, size, ratio)
    if key not in _tasks:
        found = icons.path(TASK_DONE_ICON if done else TASK_ICON)
        renderer = QSvgRenderer(found) if found else None
        if renderer is None or not renderer.isValid():
            _tasks[key] = None
            return None
        pixels = max(1, round(size * ratio))
        pixmap = QPixmap(pixels, pixels)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(painter, QRectF(0, 0, pixels, pixels))
        # White on transparent: keep its shape, take the colour.
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(pixmap.rect(), QColor(color))
        painter.end()
        pixmap.setDevicePixelRatio(ratio)
        _tasks[key] = pixmap
    return _tasks[key]


def task_icon_of(node: dict[str, Any], ratio: float = 1.0, dimmed: bool = False):
    """A task node's box pixmap, or None."""
    color = theme.current().stale if dimmed else task_colour(node)
    return task_pixmap(color, status_of(node) == "done", ratio=ratio)


def node_icon(node: dict[str, Any], ratio: float = 1.0) -> QIcon | None:
    """The icon of a ``project.tree`` node's row, or None (a project)."""
    kind = node.get("kind")
    deleted = bool(node.get("deleted"))
    if kind == "subproject":
        return QIcon(subproject_pixmap(node.get("type"), ICON_SIZE, deleted, ratio))
    if kind == "task":
        pixmap = task_icon_of(node, ratio, deleted)
        return QIcon(pixmap) if pixmap is not None else None
    if kind == "category":
        palette = theme.current()
        return QIcon(category_pixmap(palette.stale if deleted else palette.accent, ratio=ratio))
    if kind == "work":
        return dcc_icon(node.get("type"))
    return None
