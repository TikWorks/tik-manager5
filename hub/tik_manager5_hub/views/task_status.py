"""How a task's status and people look (TM5-176): one glyph per status, each its own shape
and colour (a ring, a dot, a diamond, a triangle pointing back, a dot with a tick), and
small initials avatars. Also the words a version's review state is shown with.

The tree, the task bar above the works and the menus all draw them from here, so a status
reads the same everywhere.
"""

from __future__ import annotations

import zlib
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap

from tik_manager5_hub import theme

__all__ = [
    "AVATAR_COLOURS",
    "STATUSES",
    "STATUS_LABELS",
    "avatar_colour",
    "paint_avatars",
    "paint_status",
    "review_words",
    "status_icon",
    "status_of",
]

#: The engine's ``TASK_STATUSES``, in order, and what the hub calls each.
STATUSES = ("not_started", "in_progress", "review", "retake", "done")
STATUS_LABELS = {
    "not_started": "Not started",
    "in_progress": "In progress",
    "review": "Review",
    "retake": "Retake",
    "done": "Done",
}
#: Light fills dark initials read on, in both themes.
AVATAR_COLOURS = ("#F2A65A", "#9AD1D4", "#C3B1E1", "#B5D99C", "#F4B6C2", "#E8D38A", "#A9C4F5")


def status_of(node: dict[str, Any] | None) -> str:
    value = (node or {}).get("task_status")
    return value if value in STATUSES else "not_started"


def review_words(summary: dict[str, Any] | None) -> tuple[str, str]:
    """A version's ``review`` summary in a few quiet words and the palette key they are
    drawn in: ``("↩ 2 notes", "task_retake")``; ``("", "")`` when there is nothing to say
    (never sent, or withdrawn)."""
    state = (summary or {}).get("state")
    if state == "in_review":
        return "In review", "task_review"
    if state == "approved":
        return "Approved", "task_done"
    if state == "retake":
        count = int(summary.get("open_notes") or 0)
        said = f"{count} note{'s' if count != 1 else ''}" if count else "answered"
        # Every note answered leaves nothing to do; without a note the decision's own line is.
        done = not count and summary.get("notes")
        return f"↩ {said}", "muted" if done else "task_retake"
    return "", ""


def in_review(version: dict[str, Any]) -> bool:
    """The version waits for its reviewers: it can be withdrawn, not sent again."""
    return (version.get("review") or {}).get("state") == "in_review"


def avatar_colour(person_id: str) -> str:
    """The same colour for a person everywhere (from their id, not their place in a list)."""
    return AVATAR_COLOURS[zlib.crc32(str(person_id).encode("utf-8")) % len(AVATAR_COLOURS)]


def paint_status(painter: QPainter, cx: float, cy: float, status: str, size: float = 10) -> None:
    """The status glyph centred on (cx, cy)."""
    palette = theme.current()
    colour = QColor(palette[f"task_{status}"] if status in STATUSES else palette.muted)
    r = size / 2
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if status == "not_started":
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(colour, 1.8))
        painter.drawEllipse(QPointF(cx, cy), r - 1, r - 1)
    elif status == "review":
        path = QPainterPath()
        path.moveTo(cx, cy - r)
        path.lineTo(cx + r, cy)
        path.lineTo(cx, cy + r)
        path.lineTo(cx - r, cy)
        path.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        painter.drawPath(path)
    elif status == "retake":
        path = QPainterPath()
        path.moveTo(cx - r, cy)
        path.lineTo(cx + r * 0.8, cy - r)
        path.lineTo(cx + r * 0.8, cy + r)
        path.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        painter.drawPath(path)
    else:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        painter.drawEllipse(QPointF(cx, cy), r, r)
        if status == "done":
            tick = QPainterPath()
            tick.moveTo(cx - r * 0.5, cy)
            tick.lineTo(cx - r * 0.1, cy + r * 0.4)
            tick.lineTo(cx + r * 0.55, cy - r * 0.4)
            painter.setPen(QPen(QColor(palette.surface), 1.6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(tick)
    painter.restore()


def status_icon(status: str, size: int = 14, ratio: float = 2.0) -> QIcon:
    """The glyph as an icon, for menus and buttons."""
    pixmap = QPixmap(round(size * ratio), round(size * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    paint_status(painter, size / 2, size / 2, status, size - 4)
    painter.end()
    return QIcon(pixmap)


def paint_avatars(
    painter: QPainter,
    right: float,
    cy: float,
    people: list[dict[str, Any]],
    me: str = "",
    *,
    size: float = 18,
    most: int = 3,
) -> float:
    """Overlapping initials avatars ending at ``right``, at most ``most`` (then "+N").
    The person acting gets a ring in the text colour. Returns the left edge drawn."""
    palette = theme.current()
    shown = list(people[:most])
    extra = len(people) - len(shown)
    step = size * 0.8
    count = len(shown) + (1 if extra else 0)
    if not count:
        return right
    left = right - size - step * (count - 1)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    font = QFont(painter.font())
    font.setPixelSize(max(8, round(size * 0.42)))
    font.setBold(True)
    painter.setFont(font)
    entries = [
        (p.get("initials") or "?", avatar_colour(p.get("id", "")), p.get("id")) for p in shown
    ]
    if extra:
        entries.append((f"+{extra}", palette.hover, None))
    for i, (text, fill, pid) in enumerate(entries):
        rect = QRectF(left + step * i, cy - size / 2, size, size)
        ring = QColor(palette.text) if me and pid == me else QColor(palette.surface)
        painter.setPen(QPen(ring, 1.6))
        painter.setBrush(QColor(fill))
        painter.drawEllipse(rect)
        painter.setPen(QColor(palette.text if pid is None else "#10131A"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(text)[:3])
    painter.restore()
    return left


def avatar_pixmap(person: dict[str, Any], me: str = "", size: int = 20, ratio: float = 2.0):
    """One person's initials avatar as a pixmap (the task bar's chips, the picker)."""
    pixmap = QPixmap(round(size * ratio), round(size * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    paint_avatars(painter, size - 1, size / 2, [person], me, size=size - 2)
    painter.end()
    return pixmap
