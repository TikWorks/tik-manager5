"""Who may change what (decision 0013): the chip every client shows.

The hub, the DCC panel and the CLI show the same line from the same engine: who acts, their
role here, the studio and the access mode.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from tik_manager5.engine import Engine

__all__ = ["studio_chip", "chip_text"]


def studio_chip(status: dict[str, Any] | None) -> str:
    """The studio part of the chip: ``Studio X · 3f9a1c``, with its state when it is not
    simply online."""
    if not status or not status.get("exists"):
        if status and not status.get("reachable"):
            return "Studio offline"
        return "No studio"
    text = f"{status.get('name') or 'Studio'} · {status.get('short_uid', '')}"
    if not status.get("reachable"):
        return text + " · offline"
    if not status.get("writable"):
        return text + " · read-only"
    return text


def chip_text(engine: Engine) -> str:
    """The line the DCC panel shows above its context (the hub shows the same parts)."""
    studio = engine.studio()
    status = None
    if studio is not None:
        try:
            status = studio.status()
        except Exception:  # noqa: BLE001 - the chip never breaks a panel
            status = None
    return f"{engine.principal.display_name} · {studio_chip(status)}"
