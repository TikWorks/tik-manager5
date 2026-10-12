"""Small display helpers shared by the panes: times, sizes, DCC badges, presence lines."""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QPixmap

from tik_manager5_hub.dccs import display_name

__all__ = [
    "dcc_badge",
    "human_size",
    "initials",
    "local_time",
    "open_by_text",
    "resized",
    "thumbnail",
    "version_meta",
]

_BADGES = {"maya": "Ma", "houdini": "Hou", "nuke": "Nk", "blender": "Bl", "standalone": "File"}


def resized(font: QFont, delta_px: int = 0, bold: bool | None = None) -> QFont:
    """A copy of ``font`` ``delta_px`` pixels larger (the style sheet sizes fonts in pixels)."""
    out = QFont(font)
    if delta_px:
        if out.pixelSize() > 0:
            out.setPixelSize(max(9, out.pixelSize() + delta_px))
        else:
            out.setPointSizeF(max(7.0, out.pointSizeF() + delta_px * 0.75))
    if bold is not None:
        out.setBold(bold)
    return out


def dcc_badge(dcc: str | None) -> str:
    name = (dcc or "").lower()
    for key, badge in _BADGES.items():
        if name.startswith(key):
            return badge
    return (dcc or "?")[:2].title()


def local_time(iso: str | None, *, now: datetime | None = None) -> str:
    """``21:49`` today, ``12 Oct 21:49`` this year, else ``12 Oct 2025``."""
    if not iso:
        return ""
    try:
        when = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return ""
    now = now or datetime.now().astimezone()
    if when.date() == now.date():
        return when.strftime("%H:%M")
    if when.year == now.year:
        return when.strftime("%d %b %H:%M").lstrip("0")
    return when.strftime("%d %b %Y").lstrip("0")


def human_size(size: Any) -> str:
    try:
        value = float(size)
    except (TypeError, ValueError):
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return ""


def initials(name: str) -> str:
    parts = [p for p in (name or "").replace("_", " ").split() if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def open_by_text(people: list[dict[str, Any]]) -> str:
    """``Open by Anil Demir +1`` for a work's presence notes, or ""."""
    if not people:
        return ""
    first = people[0].get("name") or people[0].get("user") or "someone"
    more = len(people) - 1
    return f"Open by {first}" + (f" +{more}" if more else "")


def version_meta(record: dict[str, Any], dcc: str | None = None) -> str:
    """``anil · 21:49 · .ma 2025``."""
    body = record.get("body") or {}
    parts = [str(body.get("author") or record.get("created_by") or "")]
    parts.append(local_time(record.get("created_at")))
    fmt = str(body.get("file_format") or "")
    version = str(body.get("dcc_version") or "")
    if not fmt and dcc:
        fmt = display_name(dcc)
    tail = " ".join(p for p in (fmt, version) if p)
    parts.append(tail)
    return "  ·  ".join(p for p in parts if p)


_PIXMAPS: dict[tuple[str, float, int, int], QPixmap] = {}


def thumbnail(path: str | None, width: int, height: int) -> QPixmap | None:
    """``path`` scaled to fill ``width`` x ``height`` (cropped), cached; None without one."""
    if not path:
        return None
    try:
        stamp = os.path.getmtime(path)
    except OSError:
        return None
    key = (path, stamp, width, height)
    cached = _PIXMAPS.get(key)
    if cached is not None:
        return cached
    source = QPixmap(path)
    if source.isNull():
        return None
    scaled = source.scaled(
        width,
        height,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    x = max(0, (scaled.width() - width) // 2)
    y = max(0, (scaled.height() - height) // 2)
    cropped = scaled.copy(x, y, width, height)
    if len(_PIXMAPS) > 400:
        _PIXMAPS.clear()
    _PIXMAPS[key] = cropped
    return cropped
