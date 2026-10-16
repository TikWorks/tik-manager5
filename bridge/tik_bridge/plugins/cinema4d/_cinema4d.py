"""Helpers Tik Manager's Cinema 4D plugins share. The loader skips this file: its name
starts with ``_``.

Python 3.9 syntax: this runs inside Cinema 4D.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from tik_bridge.plugins import _frames
from tik_manager5.plugins.api import ExtractedElement, PluginContext, PluginFailure
from tik_manager5.plugins.settings import Setting


def handler(context: Optional[PluginContext] = None):
    """The run's Cinema 4D handler, or a new one."""
    found = getattr(context, "dcc", None)
    if found is not None and getattr(found, "name", "") == "cinema4d":
        return found
    from tik_bridge.handlers.cinema4d import Cinema4dHandler

    return Cinema4dHandler()


def get_ranges() -> List[float]:
    return handler().get_ranges().to_list()


def range_group() -> Dict[str, Any]:
    return {
        "start_frame": Setting(
            None,
            type="float",
            label="Start Frame",
            help="Empty: the document's start.",
            from_metadata="start_frame",
        ),
        "end_frame": Setting(
            None,
            type="float",
            label="End Frame",
            help="Empty: the document's end.",
            from_metadata="end_frame",
        ),
    }


def selection_setting() -> Setting:
    return Setting(
        False,
        type="bool",
        label="Selected Objects Only",
        help="Off: the whole document.",
    )


def run(label: str, action: Callable[[], Any]) -> Any:
    """Run an export; Cinema 4D's error becomes a :class:`PluginFailure`."""
    try:
        return action()
    except (RuntimeError, ValueError, OSError) as exc:
        text = str(exc).strip() or type(exc).__name__
        raise PluginFailure("%s failed: %s" % (label, text.splitlines()[0]), text) from exc


def export(
    extractor: Any,
    output_dir: Path,
    context: PluginContext,
    extension: str,
    groups: Optional[Dict[str, Any]] = None,
) -> List[ExtractedElement]:
    """Write the document with Cinema 4D's saver for ``extension``; ``groups`` names the
    categories that write a frame range (the others write the current frame)."""
    values = _frames.category_settings(extractor, context, None, get_ranges)
    frames = None
    if groups and context.category in groups:
        ranged = _frames.category_settings(extractor, context, context.category, get_ranges)
        frames = _frames.frame_range(ranged)
    elif groups:
        frame = handler(context).get_current_frame() or 0.0
        frames = (frame, frame)
    target = _frames.output_file(extractor, output_dir, context, extension)
    dcc = handler(context)
    selected = bool(values.get("selected_only"))
    run(extractor.label, lambda: dcc.export(str(target), selected, frames))
    return [extractor.element(target)]


def plural(count: int, word: str, many: str = "") -> str:
    return "%d %s" % (count, word if count == 1 else (many or word + "s"))
