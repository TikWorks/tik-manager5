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
    """A handler instance for ``dcc`` (maya, houdini, nuke, blender, 3dsmax, krita,
    photoshop, substance, mari, katana,
    gaffer, standalone)."""
    key = dcc.strip().lower()
    if key == "maya":
        from tik_bridge.handlers.maya import MayaHandler

        return MayaHandler()
    if key == "houdini":
        from tik_bridge.handlers.houdini import HoudiniHandler

        return HoudiniHandler()
    if key == "nuke":
        from tik_bridge.handlers.nuke import NukeHandler

        return NukeHandler()
    if key == "blender":
        from tik_bridge.handlers.blender import BlenderHandler

        return BlenderHandler()
    if key in ("3dsmax", "max"):
        from tik_bridge.handlers.max import MaxHandler

        return MaxHandler()
    if key == "krita":
        from tik_bridge.handlers.krita import KritaHandler

        return KritaHandler()
    if key == "photoshop":
        from tik_bridge.handlers.photoshop import PhotoshopHandler

        return PhotoshopHandler()
    if key in ("substance", "substance_painter"):
        from tik_bridge.handlers.substance import SubstanceHandler

        return SubstanceHandler()
    if key == "mari":
        from tik_bridge.handlers.mari import MariHandler

        return MariHandler()
    if key == "katana":
        from tik_bridge.handlers.katana import KatanaHandler

        return KatanaHandler()
    if key == "gaffer":
        from tik_bridge.handlers.gaffer import GafferHandler

        return GafferHandler()
    if key == "standalone":
        from tik_bridge.handlers.standalone import StandaloneHandler

        return StandaloneHandler()
    raise ValueError("no Tik Manager handler for DCC %r yet" % dcc)
