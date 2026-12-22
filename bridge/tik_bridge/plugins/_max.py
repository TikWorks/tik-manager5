"""Helpers Tik Manager's 3ds Max plugins share (TM4's ``dcc/max/utils.py``, ported). They
live here because the plugin folder, ``3dsmax``, is not a Python name (the loader skips
this file: its name starts with ``_``).

``pymxs`` is imported when a helper runs, so the plugin files import anywhere.
Differences between 3ds Max versions stay in the handler (``tik_bridge.handlers.max``).

Better than TM4's extractors: they export the objects a category chooses (``objects``:
object or layer names, or patterns), or every visible object, instead of the whole
scene; the artist's selection is put back; a failed export is a clear failure.

Python 3.9 syntax: this runs inside 3ds Max.
"""

from __future__ import annotations

import fnmatch
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from tik_bridge.plugins import _frames
from tik_manager5.plugins.api import IngestRequest, PluginContext, PluginFailure, PluginSkipped
from tik_manager5.plugins.settings import Setting


def rt():
    from pymxs import runtime

    return runtime


def handler(context: Optional[PluginContext] = None):
    """The run's 3ds Max handler, or a new one."""
    found = getattr(context, "dcc", None)
    if found is not None and getattr(found, "name", "") == "3dsmax":
        return found
    from tik_bridge.handlers.max import MaxHandler

    return MaxHandler()


def get_ranges() -> List[float]:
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
        help="Objects or layers to export: names or patterns, space-separated "
        "(hero_* props). Empty: every visible object.",
    )


def up_axis_setting() -> Setting:
    return Setting("y", type="str", label="Up Axis", choices=("y", "z"), from_metadata="up_axis")


def up_axis_of(request: IngestRequest, context: PluginContext) -> str:
    """The up axis a cache was written with: what its publish recorded, else (as TM4) the
    ``up_axis`` metadata of the work it came from, then of the receiving task, else "y"."""
    for value in (
        request.up_axis,
        context.source_metadata.get("up_axis"),
        context.metadata.get("up_axis"),
    ):
        axis = str(value or "").strip().lower()[:1]
        if axis in ("y", "z"):
            return axis
    return "y"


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


def export_nodes(values: Mapping[str, Any]) -> List[Any]:
    """The nodes the settings name (``objects``: objects or layers), or every visible
    object."""
    r = rt()
    patterns = str(values.get("objects") or "").split()
    nodes = list(r.objects)
    if patterns:

        def matches(name: str) -> bool:
            return any(fnmatch.fnmatchcase(str(name), p) for p in patterns)

        picked = [n for n in nodes if matches(n.name) or matches(n.layer.name)]
        if not picked:
            raise PluginFailure("No object or layer matches %s." % " ".join(patterns))
        return picked
    picked = [n for n in nodes if not n.isHidden]
    if not picked:
        raise PluginSkipped("There is no visible object to export.")
    return picked


def run(label: str, action: Callable[[], Any]) -> Any:
    """Run an export; a 3ds Max error becomes a :class:`PluginFailure`."""
    try:
        return action()
    except (RuntimeError, ValueError) as exc:
        text = str(exc).strip() or type(exc).__name__
        raise PluginFailure("%s export failed: %s" % (label, text.splitlines()[0]), text) from exc


def select(names) -> None:
    """Select the nodes called ``names`` (the validators' Select)."""
    r = rt()
    nodes = [n for n in (r.getNodeByName(name) for name in names) if n is not None]
    r.clearSelection()
    if nodes:
        r.select(nodes)


def plural(count: int, word: str, many: str = "") -> str:
    return "%d %s" % (count, word if count == 1 else (many or word + "s"))
