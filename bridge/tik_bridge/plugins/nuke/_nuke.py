"""Helpers Tik Manager's Nuke plugins share (TM4's ``dcc/nuke/utils.py``, ported).

``nuke`` is imported when a helper runs, so the plugin files import anywhere (the loader
skips this file: its name starts with ``_``).

Python 3.9 syntax: this runs inside Nuke.
"""

from __future__ import annotations

import contextlib
from typing import Any, Dict, Iterator, List, Optional

from tik_bridge.plugins import _frames
from tik_manager5.plugins.api import PluginContext


def nuke():
    import nuke as _nuke

    return _nuke


def handler(context: Optional[PluginContext] = None):
    """The run's Nuke handler, or a new one."""
    found = getattr(context, "dcc", None)
    if found is not None and getattr(found, "name", "") == "nuke":
        return found
    from tik_bridge.handlers.nuke import NukeHandler

    return NukeHandler()


def get_ranges() -> List[float]:
    """Nuke has one project range: ``[first, first, last, last]`` (TM4)."""
    root = nuke().root()
    first, last = float(root["first_frame"].value()), float(root["last_frame"].value())
    return [first, first, last, last]


def fill_frame_defaults(values: Dict[str, Any]) -> Dict[str, Any]:
    return _frames.fill_frame_defaults(values, get_ranges)


def category_settings(
    extractor: Any, context: PluginContext, group: Optional[str] = None
) -> Dict[str, Any]:
    return _frames.category_settings(extractor, context, group, get_ranges)


def enabled_writes() -> List[Any]:
    """Every Write node that is not disabled, in the script and its groups."""
    found = nuke().allNodes("Write", recurseGroups=True)
    return [n for n in found if not n["disable"].value()]


@contextlib.contextmanager
def keep_knobs(node, names) -> Iterator[None]:
    """Put ``node``'s knobs ``names`` back after the block, and the script's modified
    flag: a publish never leaves the artist's Write changed."""
    n = nuke()
    was_modified = n.modified()
    before = {name: node[name].value() for name in names if node.knob(name) is not None}
    try:
        yield
    finally:
        for name, value in before.items():
            node[name].setValue(value)
        n.root().setModified(was_modified)


def select(names) -> None:
    """Select the nodes called ``names`` (the validators' Select)."""
    from tik_bridge.handlers.nuke import NukeHandler

    NukeHandler().select_nodes([name for name in names])


def plural(count: int, word: str, many: str = "") -> str:
    return "%d %s" % (count, word if count == 1 else (many or word + "s"))
