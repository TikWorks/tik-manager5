"""DCC scene handlers. Each module imports without its DCC; DCC modules load lazily."""

from __future__ import annotations

import importlib
from typing import Callable, Dict

from tik_bridge.handlers.base import (
    STAMP_ID_ATTR,
    STAMP_NUMBER_ATTR,
    DccHandler,
    FrameRanges,
)

__all__ = [
    "DccHandler",
    "FrameRanges",
    "STAMP_ID_ATTR",
    "STAMP_NUMBER_ATTR",
    "ENTRY_POINT_GROUP",
    "handler_for",
    "register_handler",
]


#: Handlers a studio added (``register_handler``), by DCC id.
_REGISTERED: Dict[str, Callable[[], DccHandler]] = {}
#: The entry point group a package names its handlers in (``my_dcc = pkg.mod:Handler``).
ENTRY_POINT_GROUP = "tik_manager5.dcc_handlers"


def register_handler(dcc: str, factory: Callable[[], DccHandler]) -> None:
    """Add (or replace) the handler for ``dcc``: a studio's own DCC, or its own take on
    one Tik Manager ships (TM5-155)."""
    _REGISTERED[dcc.strip().lower()] = factory


def _entry_point(key: str):
    try:
        from importlib import metadata
    except ImportError:  # pragma: no cover - Python 3.8 and older
        return None
    try:
        found = metadata.entry_points()
        group = (
            found.select(group=ENTRY_POINT_GROUP)
            if hasattr(found, "select")
            else found.get(ENTRY_POINT_GROUP, ())
        )
    except Exception:  # a broken install never stops the built-in handlers
        return None
    for entry in group:
        if entry.name.strip().lower() == key:
            return entry.load()
    return None


def handler_for(dcc: str) -> DccHandler:
    """A handler instance for ``dcc``: one ``register_handler`` added, else one a package
    names in the ``tik_manager5.dcc_handlers`` entry points, else the built-in one the DCC
    table names (``tik_manager5.core.dccs``: maya, houdini, nuke, blender, 3dsmax, krita,
    photoshop, substance, mari, katana, gaffer, cinema4d, zbrush, affinity, trigger3), or
    ``standalone``."""
    key = dcc.strip().lower()
    if key in _REGISTERED:
        return _REGISTERED[key]()
    if key == "standalone":
        from tik_bridge.handlers.standalone import StandaloneHandler

        return StandaloneHandler()
    from tik_manager5.core.dccs import spec_for

    spec = spec_for(key)
    found = _entry_point(spec.id if spec is not None else key)
    if found is not None:
        return found()
    if spec is None or not spec.handler:
        raise ValueError("no Tik Manager handler for DCC %r yet" % dcc)
    module, _, name = spec.handler.partition(":")
    return getattr(importlib.import_module(module), name)()
