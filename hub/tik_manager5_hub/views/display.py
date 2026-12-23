"""Small display helpers shared by the panes: times, sizes, DCC badges, presence lines."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from PySide6.QtGui import QFont

from tik_manager5_hub.dccs import display_name

__all__ = [
    "day_words",
    "dcc_badge",
    "human_size",
    "initials",
    "local_day",
    "local_time",
    "omitted_text",
    "deleted_text",
    "open_by_initials",
    "open_by_names",
    "open_by_text",
    "resized",
    "set_author_names",
    "author_name",
    "version_meta",
]

#: How to show each author id of the open project (``access.whoami``'s ``names``): studio
#: people by name, TM4 users no person claims as "unknown (TM4: Generic)" (TM5-126).
_AUTHOR_NAMES: dict[str, str] = {}


def set_author_names(names: dict[str, str] | None) -> bool:
    """Keep the studio people's names by id; True when they are not the ones kept before,
    so what already shows an author needs drawing again."""
    names = dict(names or {})
    if names == _AUTHOR_NAMES:
        return False
    _AUTHOR_NAMES.clear()
    _AUTHOR_NAMES.update(names)
    return True


def author_name(author: str) -> str:
    """How to show an author: a studio person's name for their id, else the author as is."""
    return _AUTHOR_NAMES.get(author, author)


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


def local_day(iso: str) -> str:
    """The day of a UTC time on this machine: ``2026-12-23``."""
    try:
        return str(datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().date())
    except ValueError:
        return iso[:10]


def day_words(day: str, today: date | None = None) -> str:
    """``Today``, ``Yesterday``, ``12 Oct`` this year, else ``12 Oct 2025``, for a
    ``YYYY-MM-DD``: the days as ``local_time`` writes them."""
    try:
        when = date.fromisoformat(day)
    except ValueError:
        return day
    today = today or date.today()
    if when == today:
        return "Today"
    if when == today - timedelta(days=1):
        return "Yesterday"
    return when.strftime("%d %b" if when.year == today.year else "%d %b %Y").lstrip("0")


def omitted_text(info: dict[str, Any] | None, verb: str = "Omitted") -> str:
    """Who omitted it, when and why ("Omitted by adam on 12 Oct 21:49: cut from the
    edit"), or "" when not omitted."""
    if not info:
        return ""
    text = f"{verb} by {info.get('by') or '?'}"
    when = local_time(info.get("at"))
    if when:
        text += f" today at {when}" if " " not in when else f" on {when}"
    reason = str(info.get("reason") or "")
    return f"{text}: {reason}" if reason else text


def deleted_text(info: dict[str, Any] | None) -> str:
    """Who deleted it, when and why, and whether its files were purged."""
    text = omitted_text(info, "Deleted")
    if text and (info or {}).get("purged"):
        text += f"\nIts files were purged by {info['purged'].get('by') or '?'}."
    return text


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
    """``Open by Adam Davis +1`` for a work's presence notes, or ""."""
    if not people:
        return ""
    first = author_name(str(people[0].get("name") or people[0].get("user") or "")) or "someone"
    more = len(people) - 1
    return f"Open by {first}" + (f" +{more}" if more else "")


def open_by_initials(people: list[dict[str, Any]]) -> str:
    """``AD +1`` for a work's presence notes (the row's short form of open_by_text), or ""."""
    if not people:
        return ""
    first = author_name(str(people[0].get("name") or people[0].get("user") or ""))
    more = len(people) - 1
    return initials(first) + (f" +{more}" if more else "")


def open_by_names(people: list[dict[str, Any]]) -> str:
    """``Open by Adam Davis, Leo`` (every name, for a tooltip), or ""."""
    names = [
        author_name(str(p.get("name") or p.get("user") or "")) or "someone" for p in people or []
    ]
    return ("Open by " + ", ".join(names)) if names else ""


def version_meta(record: dict[str, Any], dcc: str | None = None) -> str:
    """``adam    21:49    .ma 2025``: spaced, no separators."""
    body = record.get("body") or {}
    author = str(body.get("author") or record.get("created_by") or "")
    parts = [author_name(author)]
    parts.append(local_time(record.get("created_at")))
    fmt = str(body.get("file_format") or "")
    version = str(body.get("dcc_version") or "")
    if not fmt and dcc:
        fmt = display_name(dcc)
    tail = " ".join(p for p in (fmt, version) if p)
    parts.append(tail)
    return "    ".join(p for p in parts if p)
