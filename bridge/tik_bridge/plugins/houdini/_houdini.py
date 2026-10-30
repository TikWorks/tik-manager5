"""Helpers Tik Manager's Houdini plugins share (TM4's ``dcc/houdini/utils.py``, ported).

``hou`` is imported when a helper runs, so the plugin files import anywhere (the loader
skips this file: its name starts with ``_``).

Better than TM4's extractors:

* they export the objects a category chooses (``objects``: paths or patterns), or every
  displayed geometry object under ``/obj``, instead of every child of ``/obj`` (cameras,
  lights and null objects included);
* the temporary export network is always named ``__tik_export_<role>`` and always
  destroyed, also when the export fails;
* a ROP error becomes a clear failure for the artist, with Houdini's text as detail.

Python 3.9 syntax: this runs inside Houdini.
"""

from __future__ import annotations

import contextlib
import fnmatch
from typing import Any, Dict, Iterator, List, Mapping, Optional, Tuple

from tik_bridge.plugins import _frames
from tik_manager5.plugins.api import PluginContext, PluginFailure, PluginSkipped
from tik_manager5.plugins.settings import Setting

#: Every temporary node Tik Manager makes starts with this.
EXPORT_PREFIX = "__tik_export_"
#: Object types that hold geometry.
GEOMETRY_TYPES = ("geo",)


def hou():
    import hou as _hou

    return _hou


def handler(context: Optional[PluginContext] = None):
    """The run's Houdini handler, or a new one."""
    found = getattr(context, "dcc", None)
    if found is not None and getattr(found, "name", "") == "houdini":
        return found
    from tik_bridge.handlers.houdini import HoudiniHandler

    return HoudiniHandler()


def get_ranges() -> List[float]:
    """``[animation start, min, max, animation end]`` of the playbar."""
    from tik_bridge.handlers.houdini import pair

    playbar = hou().playbar
    start, end = pair(playbar.frameRange())
    low, high = pair(playbar.playbackRange())
    return [start, low, high, end]


def fill_frame_defaults(values: Dict[str, Any]) -> Dict[str, Any]:
    return _frames.fill_frame_defaults(values, get_ranges)


def category_settings(
    extractor: Any, context: PluginContext, group: Optional[str] = None
) -> Dict[str, Any]:
    return _frames.category_settings(extractor, context, group, get_ranges)


def objects_setting() -> Setting:
    return Setting(
        "",
        type="str",
        label="Objects",
        help="Objects to export: paths or patterns, space-separated (/obj/hero*). "
        "Empty: every displayed geometry object under /obj.",
    )


def is_apprentice() -> bool:
    h = hou()
    kinds = h.licenseCategoryType
    names = ("Apprentice", "ApprenticeHD", "Education")
    return bool(h.isApprentice()) or h.licenseCategory() in [
        getattr(kinds, n) for n in names if hasattr(kinds, n)
    ]


def license_suffix(commercial: str) -> str:
    """``.usd`` -> ``.usdnc`` (Apprentice, Education) or ``.usdlc`` (Indie), as hip files."""
    from tik_bridge.handlers.houdini import license_formats

    preferred = license_formats()[0]
    return commercial + {".hipnc": "nc", ".hiplc": "lc"}.get(preferred, "")


# -- what to export --------------------------------------------------------------------


def _objects() -> List[Any]:
    root = hou().node("/obj")
    found = root.allSubChildren(recurse_in_locked_nodes=False) if root is not None else []
    # Objects only (also inside subnets): never the SOPs inside a geometry object,
    # which a pattern like /obj/hero* would match too.
    return [
        n
        for n in found
        if not n.name().startswith(EXPORT_PREFIX) and n.type().category().name() == "Object"
    ]


def export_objects(values: Mapping[str, Any]) -> List[Any]:
    """The objects the settings name (``objects``), or the displayed geometry objects."""
    patterns = str(values.get("objects") or "").split()
    if patterns:
        picked = [
            n
            for n in _objects()
            if any(fnmatch.fnmatchcase(n.path(), p) or n.name() == p for p in patterns)
        ]
        if not picked:
            raise PluginFailure("No object matches %s." % " ".join(patterns))
        return picked
    picked = [n for n in _objects() if n.type().name() in GEOMETRY_TYPES and n.isDisplayFlagSet()]
    if not picked:
        raise PluginSkipped("There is no displayed geometry under /obj to export.")
    return picked


# -- the temporary export network --------------------------------------------------------


@contextlib.contextmanager
def export_network(role: str) -> Iterator[Any]:
    """An empty ``/obj/__tik_export_<role>`` geometry object, destroyed after the block."""
    obj = hou().node("/obj")
    name = EXPORT_PREFIX + role
    stale = obj.node(name)
    if stale is not None:
        stale.destroy()
    geo = obj.createNode("geo", node_name=name)
    for child in list(geo.children()):
        child.destroy()
    try:
        yield geo
    finally:
        try:
            geo.destroy()
        except Exception:  # already gone with a failed cook: nothing left to clean
            pass


def merge(geo, objects: List[Any], pack: bool = True, name: str = ""):
    """An Object Merge in ``geo`` bringing ``objects`` in, in world space."""
    node = geo.createNode("object_merge", node_name=name or None)
    node.parm("numobj").set(len(objects))
    node.parm("xformtype").set("local")
    node.parm("pack").set(bool(pack))
    for i, found in enumerate(objects, 1):
        node.parm("objpath%d" % i).set(found.path())
    return node


def set_frames(rop, frames: Optional[Mapping[str, float]]) -> None:
    """``frames`` (``start``, ``end``, ``step``) on a ROP, or the current frame only."""
    if frames is None:
        rop.parm("trange").set("off")
        return
    rop.parm("trange").set("normal")
    for parm, key in (("f1", "start"), ("f2", "end"), ("f3", "step")):
        rop.parm(parm).deleteAllKeyframes()  # $FSTART / $FEND expressions
        rop.parm(parm).set(frames[key])


def render(rop, label: str) -> None:
    """Run ``rop``; a Houdini error becomes a :class:`PluginFailure`. A ROP that lives in
    SOPs (``usdexport``) is a ``hou.SopNode`` with no ``render()``: its Execute button
    runs it."""
    try:
        if hasattr(rop, "render"):
            rop.render()
        else:
            rop.parm("execute").pressButton()
    except Exception as exc:  # hou.OperationFailed and friends
        text = str(exc).strip() or type(exc).__name__
        raise PluginFailure("%s export failed: %s" % (label, text.splitlines()[0]), text) from exc
    errors = [e for e in (rop.errors() or ()) if e]
    if errors:
        raise PluginFailure("%s export failed: %s" % (label, errors[0]), "\n".join(errors))


def frames_for(extractor: Any, context: PluginContext, groups: Mapping[str, Any]):
    """``{"start", "end", "step"}`` from the category's group, or None (one frame)."""
    if context.category not in groups:
        return None
    values = category_settings(extractor, context, context.category)
    start, end = _frames.frame_range(values)
    steps = _frames.sub_steps(values) if "sub_steps" in values else 1
    return {"start": start, "end": end, "step": 1.0 / steps}


def range_group(with_sub_steps: bool) -> Dict[str, Any]:
    group: Dict[str, Any] = {
        "start_frame": Setting(
            None,
            type="float",
            label="Start Frame",
            help="Empty: the playbar's start.",
            from_metadata="start_frame",
        ),
        "end_frame": Setting(
            None,
            type="float",
            label="End Frame",
            help="Empty: the playbar's end.",
            from_metadata="end_frame",
        ),
    }
    if with_sub_steps:
        group["sub_steps"] = Setting(
            1, type="int", label="Sub Steps", help="Samples per frame.", minimum=1
        )
    return group


def select(paths) -> None:
    """Select the nodes at ``paths`` (the validators' Select)."""
    h = hou()
    nodes = [h.node(p) for p in paths]
    nodes = [n for n in nodes if n is not None]
    h.clearAllSelected()
    for node in nodes:
        node.setSelected(True)


def plural(count: int, word: str, many: str = "") -> str:
    return "%d %s" % (count, word if count == 1 else (many or word + "s"))


# -- files the scene reads (the file validators) -----------------------------------------
#
# ``hou.fileReferences()`` lists every file parameter, outputs included; a parameter whose
# file chooser writes (a ROP's output) is not a file the scene reads, and nothing inside a
# locked asset or Tik Manager's own export network is the artist's to change.

#: References that are not files on disk.
NOT_FILES = ("op:", "opdef:", "oplib:", "http:", "https:", "temp:")
#: Parameters naming files Houdini makes for itself when needed, never inputs: every new
#: scene's ``/stage`` render gallery database.
HOUDINI_OWN_FILES = ("rendergallerysource",)


def read_references() -> Iterator[Tuple[object, str, str]]:
    """``(parm, raw string, expanded path)`` for every file the scene reads."""
    for parm, raw in hou().fileReferences():
        if parm is None or not raw or raw.strip().lower().startswith(NOT_FILES):
            continue
        if parm.name() in HOUDINI_OWN_FILES:
            continue
        node = parm.node()
        if node.isInsideLockedHDA() or EXPORT_PREFIX in node.path():
            continue
        if parm.parmTemplate().tags().get("filechooser_mode") == "write":
            continue
        expanded = str(parm.eval() or "")
        if expanded:
            yield parm, raw, expanded
