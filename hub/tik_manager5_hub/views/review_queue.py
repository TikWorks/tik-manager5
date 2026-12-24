"""How the tree shows To review (TM5-200): ``reviews.queue``'s rows under a heading per day,
the reader's own, in the order they came.

``tree_panel`` imports this only once To review is shown.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QPainter

from tik_manager5_hub import theme
from tik_manager5_hub.views.display import day_words, local_day, resized
from tik_manager5_hub.views.thumbs import thumbnails

__all__ = ["by_day", "paint_row", "row_lines", "row_size", "row_tip"]

#: The thumbnail's box: comfortable, compact.
_THUMB = (QSize(56, 32), QSize(32, 18))


def by_day(rows: list[dict[str, Any]], today: date | None = None) -> list[tuple[str, list]]:
    """``(heading, that day's rows)`` for each day here that ``rows`` were sent on, the
    newest first; inside a day in their order."""
    days: dict[str, list] = {}
    for row in rows:
        days.setdefault(local_day(row["at"]), []).append(row)
    return [(day_words(day, today), days[day]) for day in sorted(days, reverse=True)]


def _number(row: dict[str, Any]) -> str:
    number = f"v{row['number']:03d}"
    return f"publish {number}" if row["kind"] == "publish_version" else number


def row_lines(row: dict[str, Any], compact: bool = False) -> tuple[str, str, str]:
    """``(the work, its version, the muted rest)`` of a row."""
    if compact:
        return row["work"], _number(row), f"· {row['sender']}"
    note = " ".join(row["note"].split())
    return row["work"], _number(row), f"{row['sender']} · {note}" if note else row["sender"]


def row_tip(row: dict[str, Any]) -> str:
    """What a row says in full, and where in the project it is."""
    lines = (f"{row['work']}  {_number(row)}", row["path"], row["sender"], row["note"].strip())
    return "\n".join(line for line in lines if line)


def row_size(compact: bool) -> QSize:
    return QSize(200, _THUMB[compact].height() + (6 if compact else 12))


def paint_row(painter: QPainter, option, row: dict[str, Any], compact: bool) -> None:
    """The row's thumbnail and text (the tree has drawn the selection behind them)."""
    palette = theme.current()
    rect, size = option.rect, _THUMB[compact]
    box = QRect(rect.left() + 2, rect.center().y() - size.height() // 2, *size.toTuple())
    painter.fillRect(box, QColor(palette.thumb))
    pixmap = thumbnails().get(row["thumbnail"], size.width(), size.height(), fit=True)
    if pixmap is not None:
        target = QRect(0, 0, *pixmap.deviceIndependentSize().toSize().toTuple())
        target.moveCenter(box.center())
        painter.drawPixmap(target, pixmap)
    what, number, rest = row_lines(row, compact)
    left, end = box.right() + 9, rect.right() - 6
    high = rect.height() if compact else rect.height() // 2

    def draw(x: int, until: int, text: str, colour: str, *, cut_middle=False, down=0) -> int:
        """Draw ``text`` from ``x``, cut to end before ``until``; returns where it ends."""
        metrics = painter.fontMetrics()
        mode = Qt.TextElideMode.ElideMiddle if cut_middle else Qt.TextElideMode.ElideRight
        if metrics.horizontalAdvance(text) > until - x:  # elidedText cuts an exact fit too
            text = metrics.elidedText(text, mode, max(0, until - x))
        width = metrics.horizontalAdvance(text)
        painter.setPen(QColor(colour))
        painter.drawText(
            QRect(x, rect.top() + down, width, high), Qt.AlignmentFlag.AlignVCenter, text
        )
        return x + width

    painter.setFont(option.font)
    # The version is never cut; the sender and a long name give way to it.
    number_wide = painter.fontMetrics().horizontalAdvance(number)
    gap = 5 if compact else 8
    at = draw(left, end - number_wide - gap, what, palette.text, cut_middle=True) + gap
    at = draw(at, end, number, palette.text) + gap
    painter.setFont(resized(option.font, -1))
    if compact:
        draw(at, end, rest, palette.muted)
    else:
        draw(left, end, rest, palette.muted, down=high)
