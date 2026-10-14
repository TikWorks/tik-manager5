"""Helpers Tik Manager's Maya extractors share (the loader skips this file: its name starts
with ``_``).

TM4 computed frame ranges once, when the extractor was built, and let task metadata with
the same key as a setting (``start_frame``...) override it. Here:

* ``start_frame``/``end_frame`` default to ``None`` in the declared settings, the timeline's
  animation range is filled in by :func:`fill_frame_defaults` when Maya runs, and a ``None``
  left over is read from the timeline when the extractor runs;
* :func:`category_settings` gives a category's settings with metadata applied to every key
  the artist or studio left at its default (TM4's metadata override, without overwriting a
  value somebody chose).

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

import contextlib
import copy
from pathlib import Path
from typing import Any, Dict, Iterator, Mapping, Optional, Tuple

from tik_bridge.plugins.maya import _maya
from tik_manager5.plugins.api import PluginContext, PluginFailure, PluginSkipped

#: Frame-range keys whose ``None`` default means "the timeline's animation range".
FRAME_KEYS = ("start_frame", "end_frame")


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


def fill_frame_defaults(values: Dict[str, Any]) -> Dict[str, Any]:
    """Replace ``None`` frame defaults (top level and per group) with the timeline's range.

    Outside Maya the values are returned unchanged.
    """
    try:
        ranges = _maya.get_ranges()
    except Exception:  # no Maya here: keep the declared defaults
        return values
    _fill(values, ranges)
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
    extractor: Any, context: PluginContext, group: Optional[str] = None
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
    for key in list(values):
        if key in metadata and values[key] == base.get(key):
            values[key] = metadata[key]
    if any(values.get(k, 0) is None for k in FRAME_KEYS):
        _fill(values, _maya.get_ranges())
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


# -- Maya state ----------------------------------------------------------------------


def ensure_plugin(plugin: str, label: str) -> None:
    """Load Maya plugin ``plugin`` or raise :class:`PluginSkipped`."""
    cmds = _maya.cmds()
    try:
        if cmds.pluginInfo(plugin, query=True, loaded=True):
            return
    except RuntimeError:
        pass  # not registered at all: try loading it
    try:
        cmds.loadPlugin(plugin, quiet=True)
    except RuntimeError as exc:
        raise PluginSkipped(
            "%s export needs Maya's %s plugin, which could not be loaded here." % (label, plugin),
            str(exc),
        ) from exc


@contextlib.contextmanager
def keep_time() -> Iterator[None]:
    """Put the current frame and the timeline ranges back after the block."""
    cmds = _maya.cmds()
    current = cmds.currentTime(query=True)
    ranges = _maya.get_ranges()
    try:
        yield
    finally:
        cmds.playbackOptions(
            animationStartTime=ranges[0],
            minTime=ranges[1],
            maxTime=ranges[2],
            animationEndTime=ranges[3],
        )
        cmds.currentTime(current, edit=True)


@contextlib.contextmanager
def keep_modified() -> Iterator[None]:
    """Put the scene's modified flag back after the block (a save clears it)."""
    cmds = _maya.cmds()
    modified = bool(cmds.file(query=True, modified=True))
    try:
        yield
    finally:
        cmds.file(modified=modified)


def failure(label: str, exc: BaseException) -> PluginFailure:
    """An artist-facing failure for a Maya command error, the error text as detail."""
    text = str(exc).strip() or type(exc).__name__
    return PluginFailure("%s export failed: %s" % (label, text.splitlines()[0]), text)


def mel_path(path: Path) -> str:
    """A path quoted for a MEL string: forward slashes, quotes escaped."""
    return '"%s"' % Path(path).as_posix().replace("\\", "/").replace('"', '\\"')
