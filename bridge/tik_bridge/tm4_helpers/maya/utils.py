"""``tik_manager4.dcc.maya.utils`` for TM4 plugins (see ``tik_bridge.tm4_helpers``).

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from functools import wraps

from tik_bridge.plugins.maya import _maya

__all__ = [
    "get_ranges",
    "get_scene_fps",
    "keepselection",
    "set_ranges",
    "set_scene_fps",
    "unique_name",
]


def get_ranges():
    """``[animation start, user min, user max, animation end]`` of the timeline."""
    return _maya.get_ranges()


def set_ranges(range_list):
    """Set the timeline from ``[animation start, user min, user max, animation end]``."""
    from tik_bridge.handlers.maya import MayaHandler

    MayaHandler().set_ranges(range_list)


def get_scene_fps():
    """The scene's fps."""
    return _maya.get_scene_fps()


def set_scene_fps(fps_value):
    """Set the scene's fps. ``RuntimeError`` for a rate Maya has no time unit for."""
    _maya.set_scene_fps(fps_value)


def keepselection(func):
    """Decorator: the selection and the select mode are put back after ``func``."""

    @wraps(func)
    def _keepfunc(*args, **kwargs):
        with _maya.keep_selection():
            return func(*args, **kwargs)

    return _keepfunc


def unique_name(name, return_counter=False, suffix=None):
    """``name``, or ``name1``, ``name2``... when it is taken; the number goes before
    ``suffix`` when ``name`` ends with it. ``return_counter``: that number (0: ``name`` is
    free) instead of the name."""
    if not (suffix and name.endswith(suffix)):
        suffix = ""
    base = name[: len(name) - len(suffix)]
    exists = _maya.cmds().objExists
    found, counter = name, 0
    while exists(found):
        counter += 1
        found = "%s%d%s" % (base, counter, suffix)
    return counter if return_counter else found
