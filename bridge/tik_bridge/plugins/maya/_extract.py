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
from pathlib import Path
from typing import Any, Dict, Iterator, Optional

from tik_bridge.plugins import _frames
from tik_bridge.plugins.maya import _maya
from tik_manager5.plugins.api import PluginContext, PluginFailure, PluginSkipped

FRAME_KEYS = _frames.FRAME_KEYS


# -- naming and settings (shared: ``tik_bridge.plugins._frames``) --------------------

base_name = _frames.base_name
output_file = _frames.output_file
output_folder = _frames.output_folder
frame_range = _frames.frame_range
sub_steps = _frames.sub_steps
_fill = _frames._fill


def fill_frame_defaults(values: Dict[str, Any]) -> Dict[str, Any]:
    """Replace ``None`` frame defaults with Maya's timeline range (unchanged outside Maya)."""
    return _frames.fill_frame_defaults(values, _maya.get_ranges)


def category_settings(
    extractor: Any, context: PluginContext, group: Optional[str] = None
) -> Dict[str, Any]:
    """The settings of ``group`` (top level when None), metadata applied, ranges resolved."""
    return _frames.category_settings(extractor, context, group, _maya.get_ranges)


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
