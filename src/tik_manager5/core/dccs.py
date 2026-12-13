"""The DCCs Tik Manager knows: one table every part reads (TM5-155).

TM4 kept DCC names, scene extensions and licence formats in several places that drifted
apart (Nuke Indie's ``.nkind`` was missing from some). Here each DCC is one ``DccSpec``:
its id (what a work's ``dcc`` holds), the name people read, the scene extensions it saves
(preferred first), the licence variants of them (``.hipnc``, ``.nknc``, ``.nkind``),
other names works carry for it (TM4 wrote "Max"), and the bridge handler that drives it.
The engine (``works.dcc_for_file``), the hub (``tik_manager5_hub.dccs``), the
installer's detection and the bridge's ``handler_for`` all read this table.

Standard library only, Python 3.9 syntax: the bridge imports it inside DCCs.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "DCC_SPECS",
    "TOOL_SPECS",
    "DccSpec",
    "dcc_ids",
    "display_name",
    "extensions",
    "normalise",
    "spec_for",
    "spec_for_file",
]


@dataclass(frozen=True)
class DccSpec:
    id: str
    display: str
    #: Scene extensions it saves, preferred first; the licence variants come after them.
    extensions: tuple[str, ...]
    #: Extensions a learning or indie licence writes instead (TM4's ``.nknc`` handling).
    licence_extensions: tuple[str, ...] = ()
    #: Other names a work's ``dcc`` carries for it, lower case.
    aliases: tuple[str, ...] = ()
    #: ``module:Class`` of the bridge handler.
    handler: str = ""

    @property
    def all_extensions(self) -> tuple[str, ...]:
        return self.extensions + self.licence_extensions


DCC_SPECS: tuple[DccSpec, ...] = (
    DccSpec(
        "maya",
        "Maya",
        (".mb", ".ma"),
        handler="tik_bridge.handlers.maya:MayaHandler",
    ),
    DccSpec(
        "houdini",
        "Houdini",
        (".hip",),
        (".hipnc", ".hiplc"),
        aliases=("houdini_fx", "houdinifx"),
        handler="tik_bridge.handlers.houdini:HoudiniHandler",
    ),
    DccSpec(
        "nuke",
        "Nuke",
        (".nk",),
        (".nknc", ".nkind"),
        handler="tik_bridge.handlers.nuke:NukeHandler",
    ),
    DccSpec(
        "blender",
        "Blender",
        (".blend",),
        handler="tik_bridge.handlers.blender:BlenderHandler",
    ),
    DccSpec(
        "3dsmax",
        "3ds Max",
        (".max",),
        aliases=("max", "3ds max", "3ds_max"),
        handler="tik_bridge.handlers.max:MaxHandler",
    ),
    DccSpec(
        "krita",
        "Krita",
        (".kra",),
        handler="tik_bridge.handlers.krita:KritaHandler",
    ),
    DccSpec(
        "photoshop",
        "Photoshop",
        (".psd", ".psb"),
        handler="tik_bridge.handlers.photoshop:PhotoshopHandler",
    ),
    DccSpec(
        "substance",
        "Substance 3D Painter",
        (".spp",),
        aliases=("substance_painter", "substance painter"),
        handler="tik_bridge.handlers.substance:SubstanceHandler",
    ),
    DccSpec(
        "mari",
        "Mari",
        (".mri", ".mra"),
        handler="tik_bridge.handlers.mari:MariHandler",
    ),
    DccSpec(
        "katana",
        "Katana",
        (".katana",),
        handler="tik_bridge.handlers.katana:KatanaHandler",
    ),
    DccSpec(
        "gaffer",
        "Gaffer",
        (".gfr",),
        handler="tik_bridge.handlers.gaffer:GafferHandler",
    ),
    DccSpec(
        "cinema4d",
        "Cinema 4D",
        (".c4d",),
        aliases=("c4d", "cinema 4d", "cinema_4d", "cinema4d"),
        handler="tik_bridge.handlers.cinema4d:Cinema4dHandler",
    ),
    DccSpec(
        "zbrush",
        "ZBrush",
        (".zpr", ".ztl"),
        handler="tik_bridge.handlers.zbrush:ZBrushHandler",
    ),
    # Affinity runs no Python: its handler runs in Tik Manager's own (TM5-98).
    DccSpec(
        "affinity",
        "Affinity",
        (".af", ".afphoto", ".afdesign", ".afpub"),
        aliases=("affinity photo", "affinity designer", "affinity publisher"),
        handler="tik_bridge.handlers.affinity:AffinityHandler",
    ),
    # Trigger3 (``tik.trigger``) runs inside Maya; a work is a Trigger session (TM5-168).
    # Trigger v1 is retired: works that say "trigger" are Trigger3's.
    DccSpec(
        "trigger3",
        "Trigger",
        (".tr",),
        aliases=("trigger", "tik.trigger"),
        handler="tik_bridge.handlers.trigger3:Trigger3Handler",
    ),
)

#: Tik tools whose documents are works of their own (a work's ``dcc`` is the tool): a
#: Shape Author working file is a ``.usda`` work, a Face Designer scheme a ``.trf`` one.
#: Each version is the tool's own file, saved by the tool. They are not applications:
#: nothing detects or installs them, and they claim no extension (a ``.usda`` brought
#: in from elsewhere is not a Shape Author file), so only the tool makes their works.
TOOL_SPECS: tuple[DccSpec, ...] = (
    DccSpec("shape_author", "Shape Author", (".usda",)),
    DccSpec("face_designer", "Face Designer", (".trf",)),
)

_BY_ID: dict[str, DccSpec] = {s.id: s for s in DCC_SPECS + TOOL_SPECS}
_BY_NAME: dict[str, DccSpec] = dict(_BY_ID)
for _spec in DCC_SPECS:
    for _alias in _spec.aliases:
        _BY_NAME[_alias] = _spec
_BY_EXTENSION: dict[str, DccSpec] = {ext: spec for spec in DCC_SPECS for ext in spec.all_extensions}


def dcc_ids() -> tuple[str, ...]:
    """The applications' ids (never a tool's: :data:`TOOL_SPECS`)."""
    return tuple(spec.id for spec in DCC_SPECS)


def spec_for(name: str | None) -> DccSpec | None:
    """The spec for a DCC id or alias (case-insensitive); None when unknown."""
    return _BY_NAME.get(str(name or "").strip().lower())


def normalise(name: str | None) -> str | None:
    """A work's ``dcc`` as a known id (``"Maya"`` -> ``maya``, ``"Max"`` -> ``3dsmax``,
    ``"houdini_fx"`` -> ``houdini``); None when it names none of them."""
    key = str(name or "").strip().lower()
    found = _BY_NAME.get(key)
    if found is not None:
        return found.id
    for spec in DCC_SPECS:
        if key.startswith(spec.id):
            return spec.id
    return None


def spec_for_file(path: str) -> DccSpec | None:
    """The DCC that opens ``path``, from its extension."""
    name = str(path)
    dot = name.rfind(".")
    if dot < 0 or dot < max(name.rfind("/"), name.rfind("\\")):
        return None
    return _BY_EXTENSION.get(name[dot:].lower())


def extensions() -> dict[str, tuple[str, ...]]:
    """``{dcc id: every scene extension it opens}``."""
    return {spec.id: spec.all_extensions for spec in DCC_SPECS}


def display_name(name: str | None) -> str:
    """``"3ds Max"`` for ``3dsmax``; an unknown name with its first letter upper-cased."""
    found = spec_for(name)
    if found is not None:
        return found.display
    text = str(name or "").strip()
    return text[:1].upper() + text[1:]
