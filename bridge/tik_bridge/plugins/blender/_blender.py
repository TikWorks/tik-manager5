"""Helpers Tik Manager's Blender plugins share (TM4's ``dcc/blender/utils.py``, ported).

``bpy`` is imported when a helper runs, so the plugin files import anywhere (the loader
skips this file: its name starts with ``_``). Differences between Blender versions stay
in the handler (``tik_bridge.handlers.blender``): the plugins ask it to export or import.

Better than TM4's extractors:

* they export the objects a category chooses (``objects``: object or collection names, or
  patterns), or every object visible in the view layer, instead of the whole file, and
  the artist's selection is put back afterwards;
* Layout and Lighting read their own frame range (TM4 read Animation's);
* a Blender error becomes a clear failure for the artist, with Blender's text as detail.

Python 3.9 syntax: this runs inside Blender.
"""

from __future__ import annotations

import fnmatch
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from tik_bridge.plugins import _frames
from tik_manager5.plugins.api import PluginContext, PluginFailure, PluginSkipped
from tik_manager5.plugins.settings import Setting


def bpy():
    import bpy as _bpy

    return _bpy


def handler(context: Optional[PluginContext] = None):
    """The run's Blender handler, or a new one."""
    found = getattr(context, "dcc", None)
    if found is not None and getattr(found, "name", "") == "blender":
        return found
    from tik_bridge.handlers.blender import BlenderHandler

    return BlenderHandler()


def get_ranges() -> List[float]:
    """``[start, min, max, end]``: the scene range, the preview range inside it."""
    return handler().get_ranges().to_list()


def fill_frame_defaults(values: Dict[str, Any]) -> Dict[str, Any]:
    return _frames.fill_frame_defaults(values, get_ranges)


def category_settings(
    extractor: Any, context: PluginContext, group: Optional[str] = None
) -> Dict[str, Any]:
    return _frames.category_settings(extractor, context, group, get_ranges)


def range_group(with_sub_steps: bool = False) -> Dict[str, Any]:
    group: Dict[str, Any] = {
        "start_frame": Setting(
            None,
            type="float",
            label="Start Frame",
            help="Empty: the scene's start.",
            from_metadata="start_frame",
        ),
        "end_frame": Setting(
            None,
            type="float",
            label="End Frame",
            help="Empty: the scene's end.",
            from_metadata="end_frame",
        ),
    }
    if with_sub_steps:
        group["sub_steps"] = Setting(
            1, type="int", label="Sub Steps", help="Samples per frame.", minimum=1
        )
    return group


def objects_setting() -> Setting:
    return Setting(
        "",
        type="str",
        label="Objects",
        help="Objects or collections to export: names or patterns, space-separated "
        "(hero_* props). Empty: every object visible in the view layer.",
    )


def frames_for(
    extractor: Any, context: PluginContext, groups: Mapping[str, Any]
) -> Optional[Tuple[float, float, int]]:
    """``(start, end, samples)`` from the category's group, or None (the current frame)."""
    if context.category not in groups:
        return None
    values = category_settings(extractor, context, context.category)
    start, end = _frames.frame_range(values)
    steps = _frames.sub_steps(values) if "sub_steps" in values else 1
    return start, end, steps


# -- what to export --------------------------------------------------------------------


def _layer_objects() -> List[Any]:
    from tik_bridge.handlers.blender import _view_layer_objects

    return _view_layer_objects()


def export_objects(values: Mapping[str, Any]) -> List[Any]:
    """The objects the settings name (``objects``: objects or collections), or every
    object visible in the view layer."""
    data = bpy().data
    patterns = str(values.get("objects") or "").split()
    in_layer = _layer_objects()
    if patterns:
        picked: List[Any] = []
        seen = set()

        def matches(name: str) -> bool:
            return any(fnmatch.fnmatchcase(name, p) for p in patterns)

        def add(o: Any) -> None:
            if o not in seen:
                seen.add(o)
                picked.append(o)

        for collection in data.collections:
            if matches(collection.name):
                for o in collection.all_objects:
                    add(o)
        for o in data.objects:
            if matches(o.name):
                add(o)
        layer_set = set(in_layer)
        picked = [o for o in picked if o in layer_set]
        if not picked:
            raise PluginFailure(
                "No object or collection in the view layer matches %s." % (" ".join(patterns))
            )
        return picked
    picked = [o for o in in_layer if o.visible_get()]
    if not picked:
        raise PluginSkipped("There is no visible object to export.")
    return picked


def run(label: str, action: Callable[[], Any]) -> Any:
    """Run an export; a Blender error becomes a :class:`PluginFailure`."""
    try:
        return action()
    except (RuntimeError, TypeError) as exc:
        text = str(exc).strip() or type(exc).__name__
        raise PluginFailure("%s export failed: %s" % (label, text.splitlines()[0]), text) from exc


def select(names) -> None:
    """Select the objects called ``names`` (the validators' Select)."""
    from tik_bridge.handlers.blender import select_objects

    data = bpy().data
    select_objects([data.objects[n] for n in names if n in data.objects])


def plural(count: int, word: str, many: str = "") -> str:
    return "%d %s" % (count, word if count == 1 else (many or word + "s"))
