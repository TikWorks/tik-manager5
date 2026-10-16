"""Mandatory notes (TM5-158): a project or studio may require notes on publishes, or on
publishes and every saved work version, with a minimum length.

``publish.notes_required`` is ``off`` (the default, as TM4), ``publish`` or ``always``;
``publish.notes_min_length`` is the shortest note accepted when they are required. The
engine checks every publish and save path here, so the hub, the DCC prompts, the CLI and
an ingest are held to the same rule.
"""

from __future__ import annotations

from typing import Any

from tik_manager5.engine.errors import NotesRequired

__all__ = ["NOTES_MODES", "check_notes", "notes_rule"]

#: ``off``: notes are optional; ``publish``: publishes need them; ``always``: work
#: versions too (Save New Work, Increment Version, Ingest Version, files copied in).
NOTES_MODES = ("off", "publish", "always")


def notes_rule(ctx: Any, what: str) -> int:
    """The shortest note ``what`` (``publish`` or ``work_version``) needs; 0 when notes are
    optional. A settings value that cannot be read leaves notes optional."""
    try:
        mode = ctx.shared_setting("publish", "notes_required")
        shortest = ctx.shared_setting("publish", "notes_min_length")
    except Exception:  # noqa: BLE001 - unreadable settings never block a save
        return 0
    if mode not in ("publish", "always") or (mode == "publish" and what != "publish"):
        return 0
    try:
        return max(1, int(shortest or 1))
    except (TypeError, ValueError):
        return 1


def check_notes(ctx: Any, notes: Any, what: str) -> None:
    """Raise ``NotesRequired`` when the project requires notes on ``what`` and ``notes``
    is shorter than the rule."""
    shortest = notes_rule(ctx, what)
    if not shortest:
        return
    text = notes.strip() if isinstance(notes, str) else ""
    if len(text) >= shortest:
        return
    thing = "a publish" if what == "publish" else "a new version"
    if shortest == 1:
        raise NotesRequired(f"this project requires notes on {thing}: say what changed")
    raise NotesRequired(
        f"this project requires notes of at least {shortest} characters on {thing}: say "
        "what changed"
    )
