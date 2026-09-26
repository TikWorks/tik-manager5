"""DCC scene handlers. Each module imports without its DCC; DCC modules load lazily."""

from __future__ import annotations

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
    "handler_for",
]


def handler_for(dcc: str) -> DccHandler:
    """A handler instance for ``dcc`` (``"maya"``, ``"standalone"``)."""
    key = dcc.strip().lower()
    if key == "maya":
        from tik_bridge.handlers.maya import MayaHandler

        return MayaHandler()
    if key == "standalone":
        from tik_bridge.handlers.standalone import StandaloneHandler

        return StandaloneHandler()
    raise ValueError("no Tik Manager handler for DCC %r yet" % dcc)
