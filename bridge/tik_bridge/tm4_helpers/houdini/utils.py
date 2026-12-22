"""``tik_manager4.dcc.houdini.utils`` for TM4 plugins (see ``tik_bridge.tm4_helpers``).

One fix over TM4: ``resolve_extension`` knows the Indie license (``.hiplc``).

Python 3.9 syntax: this runs inside Houdini.
"""

from __future__ import annotations

from tik_bridge.handlers.houdini import HoudiniHandler, license_formats
from tik_bridge.plugins.houdini import _houdini

__all__ = [
    "get_ranges",
    "get_scene_fps",
    "resolve_extension",
    "set_environment_variable",
    "set_ranges",
    "set_scene_fps",
]


def get_ranges():
    """``[frame start, playback start, playback end, frame end]`` of the playbar, ints."""
    return [int(frame) for frame in _houdini.get_ranges()]


def set_ranges(range_list):
    """Set the playbar from ``[frame start, playback start, playback end, frame end]``."""
    HoudiniHandler().set_ranges(range_list)


def get_scene_fps():
    """The scene's fps."""
    return HoudiniHandler().get_fps()


def set_scene_fps(fps_value):
    """Set the scene's fps; the playbar's ranges stay as they are."""
    HoudiniHandler().set_fps(fps_value)


def set_environment_variable(var, value):
    """Set ``var`` in Houdini's environment and as a global variable (``$var``)."""
    hou = _houdini.hou()
    hou.allowEnvironmentToOverwriteVariable(var, True)
    hou.putenv(var, value)
    hou.hscript("set -g %s = '%s'" % (var, value.replace("\\", "/")))


def resolve_extension():
    """The extension this Houdini license saves: ``.hip``, ``.hiplc`` or ``.hipnc``."""
    return license_formats()[0]
