"""Helpers every DCC's built-in extractors share: output names and category settings
(the loader skips this file: its name starts with ``_``).

TM4 computed frame ranges once, when the extractor was built, and let task metadata with
the same key as a setting (``start_frame``...) override it. Here:

* ``start_frame``/``end_frame`` default to ``None`` in the declared settings, and a ``None``
  is read from the DCC's timeline (the ``ranges`` callable each DCC passes in:
  ``[animation start, min, max, animation end]``) when the extractor runs;
* :func:`category_settings` gives a category's settings with metadata applied to every
  setting bound to a metadata key (``Setting(from_metadata="start_frame")``, TM5-169) that
  nobody set. TM4 applied any metadata key with a setting's name; only declared bindings
  apply here. The publish runner has usually applied them already (with their sources);
  this covers a context built without it.

Python 3.9 syntax: this runs inside DCCs.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Tuple

from tik_manager5.plugins.api import PluginContext, PluginFailure
from tik_manager5.plugins.settings import Setting

#: Frame-range keys whose ``None`` default means "the timeline's animation range".
FRAME_KEYS = ("start_frame", "end_frame")

Ranges = Callable[[], Sequence[float]]


# -- naming --------------------------------------------------------------------------


def base_name(extractor: Any, context: PluginContext) -> str:
    """``<work name>`` or ``<work name>_v003`` when the output depends on the number."""
    name = context.name or extractor.name
    if extractor.uses_publish_version and context.publish_version is not None:
        name = "%s_v%03d" % (name, int(context.publish_version))
    return name


def output_file(extractor: Any, output_dir: Path, context: PluginContext, extension: str) -> Path:
    """``<output_dir>/<base name><extension>``."""
    return Path(output_dir) / (base_name(extractor, context) + extension)


def output_folder(extractor: Any, output_dir: Path, context: PluginContext) -> Path:
    """``<output_dir>/<base name>_<role>/`` for bundles (one folder of files), created."""
    folder = Path(output_dir) / ("%s_%s" % (base_name(extractor, context), extractor.role))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# -- settings ------------------------------------------------------------------------


def fill_frame_defaults(values: Dict[str, Any], ranges: Ranges) -> Dict[str, Any]:
    """Replace ``None`` frame defaults (top level and per group) with the timeline's range.

    Outside the DCC the values are returned unchanged.
    """
    try:
        found = ranges()
    except Exception:  # no DCC here: keep the declared defaults
        return values
    _fill(values, found)
    return values


def _fill(values: Dict[str, Any], ranges) -> None:
    if values.get("start_frame", 0) is None:
        values["start_frame"] = ranges[0]
    if values.get("end_frame", 0) is None:
        values["end_frame"] = ranges[3]
    for value in values.values():
        if isinstance(value, dict):
            _fill(value, ranges)


def category_settings(
    extractor: Any, context: PluginContext, group: Optional[str], ranges: Ranges
) -> Dict[str, Any]:
    """The settings of ``group`` (top level when None), metadata applied, ranges resolved.

    Starts from the extractor's defaults so a context without settings still works.
    """
    defaults = extractor.default_settings()
    merged = copy.deepcopy(defaults)
    given = context.settings or {}
    for key, value in given.items():
        if isinstance(merged.get(key), dict) and isinstance(value, Mapping):
            merged[key].update(copy.deepcopy(dict(value)))
        else:
            merged[key] = copy.deepcopy(value)
    if group is None:
        values = {k: v for k, v in merged.items() if not isinstance(v, dict)}
        base = {k: v for k, v in defaults.items() if not isinstance(v, dict)}
    else:
        values = dict(merged.get(group) or {})
        base = dict(defaults.get(group) or {})
    metadata = context.metadata or {}
    schema = extractor.settings_schema()
    if group is not None:
        schema = schema.get(group) if isinstance(schema.get(group), Mapping) else {}
    for key in list(values):
        spec = schema.get(key)
        bound = getattr(spec, "from_metadata", "") if isinstance(spec, Setting) else ""
        if bound and metadata.get(bound) is not None and values[key] == base.get(key):
            values[key] = metadata[bound]
    if any(values.get(k, 0) is None for k in FRAME_KEYS):
        _fill(values, ranges())
    return values


def frame_range(values: Mapping[str, Any]) -> Tuple[float, float]:
    """``(start, end)`` from resolved settings; fails clearly when it is backwards."""
    start, end = float(values["start_frame"]), float(values["end_frame"])
    if start > end:
        raise PluginFailure(
            "The start frame (%g) is after the end frame (%g)." % (start, end),
        )
    return start, end


def sub_steps(values: Mapping[str, Any], key: str = "sub_steps") -> int:
    """The samples per frame (1 when the category has none); at least 1."""
    steps = values.get(key, 1)
    try:
        steps = int(steps)
    except (TypeError, ValueError):
        steps = 0
    if steps < 1:
        raise PluginFailure(
            "%s must be 1 or more, not %r." % (key.replace("_", " ").title(), steps)
        )
    return steps
