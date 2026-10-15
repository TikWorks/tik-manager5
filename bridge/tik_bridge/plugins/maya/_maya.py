"""Helpers Tik Manager's Maya plugins share (TM4's ``dcc/maya/utils.py``, ported).

``maya.cmds`` and ``maya.mel`` are imported when a helper runs, so the plugin files import
anywhere (the loader skips this file: its name starts with ``_``).

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

import contextlib
from typing import Iterator, List, Optional, Sequence


def cmds():
    from maya import cmds as _cmds

    return _cmds


def mel():
    from maya import mel as _mel

    return _mel


def get_ranges() -> List[float]:
    """``[animation start, min, max, animation end]`` of the timeline."""
    c = cmds()
    return [
        c.playbackOptions(query=True, animationStartTime=True),
        c.playbackOptions(query=True, minTime=True),
        c.playbackOptions(query=True, maxTime=True),
        c.playbackOptions(query=True, animationEndTime=True),
    ]


def get_scene_fps() -> float:
    return float(mel().eval("currentTimeUnitToFPS"))


def set_scene_fps(fps: float) -> None:
    """Maya takes its preset rates as ints (``24fps``) or floats (``23.976fps``)."""
    value = int(fps) if int(fps) == fps else fps
    try:
        mel().eval("currentUnit -time %sfps;" % value)
    except RuntimeError as exc:
        raise RuntimeError("Maya has no %s fps time unit." % value) from exc


@contextlib.contextmanager
def keep_selection() -> Iterator[None]:
    """Put the selection and select mode back after the block."""
    c = cmds()
    selection = c.ls(selection=True)
    component = c.selectMode(query=True, component=True)
    obj = c.selectMode(query=True, object=True)
    try:
        yield
    finally:
        c.selectMode(object=obj, component=component)
        if selection:
            c.select(selection, replace=True)
        else:
            c.select(clear=True)


def unique_name(name: str, suffix: str = "") -> str:
    """``name``, or ``name1``, ``name2``... (before ``suffix``) when it is taken."""
    c = cmds()
    base = name[: -len(suffix)] if suffix and name.endswith(suffix) else name
    if not (suffix and name.endswith(suffix)):
        suffix = ""
    found, counter = name, 0
    while c.objExists(found):
        counter += 1
        found = "%s%d%s" % (base, counter, suffix)
    return found


def meshes(selection: Optional[Sequence[str]] = None) -> List[str]:
    """Every mesh shape in the scene (or under ``selection``), intermediate shapes left out."""
    c = cmds()
    if selection:
        found = c.listRelatives(list(selection), allDescendents=True, type="mesh", fullPath=True)
    else:
        found = c.ls(type="mesh", long=True)
    return [m for m in found or [] if not c.getAttr(m + ".intermediateObject")]


def transform_of(shape: str) -> str:
    parents = cmds().listRelatives(shape, parent=True, fullPath=True)
    return parents[0] if parents else shape


# -- ingest helpers (TM4's dcc/maya/ingest/*.py, shared) ------------------------------------


def require_plugin(plugin: str, label: str = "") -> None:
    """Load the Maya plug-in ``plugin``, or raise ``PluginSkipped`` saying it is unavailable."""
    from tik_manager5.plugins.api import PluginSkipped

    c = cmds()
    try:
        if c.pluginInfo(plugin, query=True, loaded=True):
            return
    except RuntimeError:
        pass  # not even registered: try to load it
    try:
        c.loadPlugin(plugin, quiet=True)
        loaded = c.pluginInfo(plugin, query=True, loaded=True)
    except RuntimeError as exc:
        loaded, detail = False, str(exc)
    else:
        detail = ""
    if not loaded:
        raise PluginSkipped(
            "%s needs the Maya plug-in %s, which cannot be loaded here."
            % (label or plugin, plugin),
            detail,
        )


def namespace_from(name: str) -> str:
    """``name`` as a legal Maya namespace: letters, digits, ``_``; no leading digit."""
    chars = [ch if (ch.isalnum() and ch.isascii()) or ch == "_" else "_" for ch in name.strip(":")]
    found = "".join(chars).strip("_") or "ingest"
    return "_" + found if found[0].isdigit() else found


def unique_namespace(name: str) -> str:
    """``name`` (made legal) as a root namespace nothing uses yet: ``hero``, ``hero1``..."""
    c = cmds()
    base = namespace_from(name)
    found, counter = base, 0
    while c.namespace(exists=":" + found) or c.objExists(found):
        counter += 1
        found = "%s%d" % (base, counter)
    return found


@contextlib.contextmanager
def in_namespace(namespace: str) -> Iterator[None]:
    """Create root namespace ``namespace`` if needed and make it current for the block."""
    c = cmds()
    previous = c.namespaceInfo(currentNamespace=True, absoluteName=True) or ":"
    if not c.namespace(exists=":" + namespace):
        c.namespace(addNamespace=namespace, parent=":")
    c.namespace(setNamespace=":" + namespace)
    try:
        yield
    finally:
        c.namespace(setNamespace=previous)


@contextlib.contextmanager
def undo_chunk(name: str = "tikIngest") -> Iterator[None]:
    """One undo step for everything the block does."""
    c = cmds()
    c.undoInfo(openChunk=True, chunkName=name)
    try:
        yield
    finally:
        c.undoInfo(closeChunk=True)


def assemblies() -> List[str]:
    """The scene's top (assembly) nodes, long names."""
    return list(cmds().ls(assemblies=True, long=True) or [])


def top_reference_nodes() -> List[str]:
    """Reference nodes of this scene's own references (not ones nested in referenced files)."""
    c = cmds()
    return [
        node
        for node in c.ls(type="reference") or []
        if "sharedReferenceNode" not in node and not c.referenceQuery(node, isNodeReferenced=True)
    ]


def for_category(settings: dict, category: str) -> dict:
    """Top-level settings with the group named ``category`` (any case) laid over them.

    TM4 ingestors switch behaviour per category (``Model``, ``Animation``...); TM5 declares
    the defaults at the top and one settings group per category.
    """
    values = {k: v for k, v in settings.items() if not isinstance(v, dict)}
    wanted = (category or "").lower()
    for key, group in settings.items():
        if isinstance(group, dict) and wanted and key.lower() == wanted:
            values.update(group)
    return values


def write_stamps(context, nodes: Sequence[str], request) -> None:
    """Stamp ``nodes`` with ``request``'s publish version, through ``context.dcc`` if it can."""
    writer = getattr(getattr(context, "dcc", None), "write_input_stamp", None)
    if writer is None:
        from tik_bridge.handlers.maya import MayaHandler

        writer = MayaHandler().write_input_stamp
    for node in nodes:
        writer(node, request.publish_version_id, request.number)


def require_file(label: str, path) -> str:
    """``path``'s file name, or a ``PluginFailure`` when the file is not there."""
    import os

    from tik_manager5.plugins.api import PluginFailure

    name = os.path.basename(str(path))
    if not os.path.isfile(str(path)):
        raise PluginFailure("%s cannot find %s." % (label, name), str(path))
    return name


def bring_in(label: str, path, action) -> List[str]:
    """Run ``action()`` in one undo step with the selection kept; return the new top nodes.

    A missing file or a Maya error becomes a ``PluginFailure`` for the artist, as does
    bringing in nothing.
    """
    from tik_manager5.plugins.api import PluginFailure

    name = require_file(label, path)
    with keep_selection(), undo_chunk():
        before = set(assemblies())
        try:
            action()
        except RuntimeError as exc:
            raise PluginFailure(
                "%s could not bring in %s: %s" % (label, name, str(exc).strip()), repr(exc)
            ) from exc
        tops = [node for node in assemblies() if node not in before]
    if not tops:
        raise PluginFailure("%s found nothing to bring in from %s." % (label, name))
    return tops


def reference_file(label: str, path, namespace: str, file_type: str = "") -> str:
    """Reference ``path`` under ``namespace``; return the new reference node."""
    from tik_manager5.plugins.api import PluginFailure

    c = cmds()
    name = require_file(label, path)
    flags = dict(
        reference=True,
        groupLocator=True,
        mergeNamespacesOnClash=False,
        namespace=namespace,
    )
    if file_type:
        flags["type"] = file_type
    with keep_selection():
        before = set(top_reference_nodes())
        try:
            c.file(str(path).replace("\\", "/"), **flags)
        except RuntimeError as exc:
            raise PluginFailure(
                "%s could not reference %s: %s" % (label, name, str(exc).strip()), repr(exc)
            ) from exc
        new = [node for node in top_reference_nodes() if node not in before]
    if not new:
        raise PluginFailure("%s could not reference %s: Maya made no reference." % (label, name))
    return new[0]
