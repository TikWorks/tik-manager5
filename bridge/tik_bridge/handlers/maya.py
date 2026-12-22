"""Maya handler, ported from TM4's ``dcc/maya/main.py`` and ``dcc/maya/utils.py``.

``maya.cmds`` and ``maya.mel`` are imported inside each method, so this module
imports outside Maya (tests inject a fake ``maya.cmds``).

Input stamps are two locked string attributes, ``tikPublishVersionId`` and
``tikPublishVersionNumber``, on the reference node of a referenced publish version or on the
top (assembly) nodes of an imported one. ``read_input_stamps`` finds them with
an attribute-pattern ``ls`` and skips stamps that live inside referenced files:
those are the inputs of the upstream publish version, not of this scene.

Python 3.9 syntax: this file runs inside Maya.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, List, Mapping, Optional, Tuple

from tik_bridge.handlers.base import (
    STAMP_ID_ATTR,
    STAMP_INGEST_ATTR,
    STAMP_NUMBER_ATTR,
    DccHandler,
    FrameRanges,
)

__all__ = ["MayaHandler", "MAYA_FILE_TYPES"]

LOG = logging.getLogger(__name__)

#: Extension -> ``cmds.file(type=...)``.
MAYA_FILE_TYPES = {".ma": "mayaAscii", ".mb": "mayaBinary"}

#: A fresh scene's DAG. TM4 treats a scene holding only these as unmodified.
DEFAULT_DAG_NODES = [
    "persp",
    "perspShape",
    "top",
    "topShape",
    "front",
    "frontShape",
    "side",
    "sideShape",
]

#: ``defaultRenderGlobals.imageFormat`` value for JPEG.
_JPEG_IMAGE_FORMAT = 8


#: What a thumbnail's JPEG is saved at. Maya always writes about 98, whatever playblast's
#: ``quality`` says: 528 KB at 960 x 540 for a wireframe view, 226 KB at 85 and no
#: difference to the eye (Maya 2027, TM5-195). The versions list reads these off the share.
_THUMBNAIL_QUALITY = 85


def _lighten_jpeg(path: str) -> None:
    """Save the JPEG at ``path`` again at ``_THUMBNAIL_QUALITY`` when that is smaller.
    Maya's own stays when anything goes wrong: a big thumbnail beats none."""
    from tik_bridge.qt import QtCore, QtGui

    try:
        image = QtGui.QImage(path)
        data = QtCore.QByteArray()
        buffer = QtCore.QBuffer(data)
        buffer.open(QtCore.QIODevice.WriteOnly)
        if image.isNull() or not image.save(buffer, "JPG", _THUMBNAIL_QUALITY):
            return
        buffer.close()
        if 0 < data.size() < os.path.getsize(path):
            lighter = path + ".tmp"
            try:
                with open(lighter, "wb") as stream:
                    stream.write(data.data())
                os.replace(lighter, path)
            finally:
                if os.path.exists(lighter):
                    os.remove(lighter)
    except Exception as exc:
        LOG.debug("kept Maya's own thumbnail file: %s", exc)


def _cmds():
    from maya import cmds

    return cmds


def _mel():
    from maya import mel

    return mel


def nodes_of_type(kind: str, **flags) -> List[str]:
    """``cmds.ls(type=kind)``; none for a type Maya does not know. Asked for a type whose
    plug-in is not loaded, ``ls`` raises nothing but prints "Unknown object type", and the
    checks that run after every save would show it to the artist each time."""
    cmds = _cmds()
    # An abstract type (shape, dagNode) is listed as "shape (abstract)".
    known = {entry.split(" ")[0] for entry in cmds.allNodeTypes(includeAbstract=True) or []}
    return list(cmds.ls(type=kind, **flags) or []) if kind in known else []


def file_type_for(path: str) -> str:
    ext = os.path.splitext(str(path))[1].lower()
    try:
        return MAYA_FILE_TYPES[ext]
    except KeyError:
        raise ValueError("Maya saves .ma or .mb, not %r" % ext) from None


class MayaHandler(DccHandler):
    name = "maya"
    #: New works save as Maya Binary; an .ma work keeps saving as .ma.
    formats = [".mb", ".ma"]
    #: What it does (TM5-155; tests/bridge/test_capabilities.py keeps it true).
    CAPABILITIES = frozenset(
        {
            "save_selection",
            "thumbnail",
            "import",
            "reference",
            "ingest",
            "fps",
            "ranges",
            "resolution",
            "project",
            "reload",
        }
    )
    thumbnails_enabled = True

    def get_dcc_version(self) -> str:
        return str(_cmds().about(query=True, majorVersion=True))

    # -- save / open ----------------------------------------------------------------

    def _save_as(self, abs_path: str) -> str:
        cmds = _cmds()
        file_type = file_type_for(abs_path)
        cmds.file(rename=abs_path)
        cmds.file(save=True, type=file_type)
        return abs_path

    def _save(self, abs_path: str) -> None:
        _cmds().file(save=True, type=file_type_for(abs_path))

    def selection_count(self) -> int:
        return len(_cmds().ls(selection=True) or [])

    def _save_selection(self, abs_path: str) -> str:
        # Export Selection keeps references as references, as Maya's own default.
        _cmds().file(
            abs_path,
            force=True,
            options="v=0;",
            type=file_type_for(abs_path),
            exportSelected=True,
            preserveReferences=True,
        )
        return abs_path

    def open(self, path, force: bool = True) -> None:
        _cmds().file(os.fspath(path), open=True, force=force)

    def is_modified(self) -> bool:
        cmds = _cmds()
        # TM4: a never-saved scene holding only the default cameras is not modified.
        if not self.current_scene() and list(cmds.ls(dag=True) or []) == DEFAULT_DAG_NODES:
            return False
        return bool(cmds.file(query=True, modified=True))

    def current_scene(self) -> Optional[str]:
        # ``sceneName`` is empty for an untitled scene. TM4 also cross-checks
        # OpenMaya.MFileIO.currentFile(); Tik Manager only needs saved scenes.
        name = _cmds().file(query=True, sceneName=True)
        return os.path.abspath(name) if name else None

    # -- thumbnail -------------------------------------------------------------------

    def _capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
        """Playblast the current frame to a JPEG, as TM4's ``generate_thumbnail``."""
        cmds = _cmds()
        if cmds.about(batch=True):
            return False  # no viewport to playblast in batch mode
        frame = cmds.currentTime(query=True)
        # The thumbnail follows a save; setting the image format (even back to what it
        # was) dirties the scene, so a scene that was clean is marked clean again.
        was_modified = bool(cmds.file(query=True, modified=True))
        stored = cmds.getAttr("defaultRenderGlobals.imageFormat")
        cmds.setAttr("defaultRenderGlobals.imageFormat", _JPEG_IMAGE_FORMAT)
        try:
            cmds.playblast(
                completeFilename=abs_path,
                forceOverwrite=True,
                format="image",
                width=width,
                height=height,
                showOrnaments=False,
                frame=[frame],
                viewer=False,
                percent=100,
            )
        finally:
            cmds.setAttr("defaultRenderGlobals.imageFormat", stored)
            if not was_modified:
                cmds.file(modified=False)
        _lighten_jpeg(abs_path)
        return True

    # -- timeline ---------------------------------------------------------------------

    def get_ranges(self) -> Optional[FrameRanges]:
        cmds = _cmds()
        return FrameRanges(
            float(cmds.playbackOptions(query=True, animationStartTime=True)),
            float(cmds.playbackOptions(query=True, minTime=True)),
            float(cmds.playbackOptions(query=True, maxTime=True)),
            float(cmds.playbackOptions(query=True, animationEndTime=True)),
        )

    def set_ranges(self, ranges) -> None:
        if not isinstance(ranges, FrameRanges):
            ranges = FrameRanges.from_list(ranges)
        _cmds().playbackOptions(
            animationStartTime=ranges.start,
            minTime=ranges.min,
            maxTime=ranges.max,
            animationEndTime=ranges.end,
        )

    def get_fps(self) -> Optional[float]:
        return float(_mel().eval("currentTimeUnitToFPS"))

    def set_fps(self, fps: float) -> None:
        # Maya's time units are a fixed list; whole-number ones reject "24.0fps".
        value = int(fps) if int(fps) == fps else fps
        try:
            _mel().eval("currentUnit -time %sfps;" % value)
        except RuntimeError as exc:
            raise ValueError("Maya has no %s fps time unit" % value) from exc

    def get_resolution(self) -> Optional[Tuple[int, int]]:
        cmds = _cmds()
        return (
            int(cmds.getAttr("defaultResolution.width")),
            int(cmds.getAttr("defaultResolution.height")),
        )

    def set_resolution(self, width: int, height: int) -> None:
        cmds = _cmds()
        cmds.setAttr("defaultResolution.width", int(width))
        cmds.setAttr("defaultResolution.height", int(height))
        # Square pixels: the device aspect follows the new size.
        cmds.setAttr("defaultResolution.deviceAspectRatio", float(width) / float(height))

    def get_current_frame(self) -> Optional[float]:
        return float(_cmds().currentTime(query=True))

    def _set_project_context(self, root: str, remap: Mapping[str, str], done: List[str]):
        """TM4's set project: the workspace, plus a ``dirmap`` from every other mount of
        the projects root, so references saved on another OS load here."""
        cmds = _cmds()
        current = str(cmds.workspace(query=True, rootDirectory=True) or "")
        if current.replace("\\", "/").rstrip("/").lower() != root.rstrip("/").lower():
            cmds.workspace(root, openWorkspace=True)
            done.append("Set the Maya project to %s" % root)
        if remap:
            cmds.dirmap(enable=True)
            for alias, local in sorted(remap.items()):
                cmds.dirmap(mapDirectory=(alias, local))

    def main_window(self):
        from maya import OpenMayaUI as omui

        from tik_bridge import qt

        try:
            pointer = omui.MQtUtil_mainWindow()
        except AttributeError:  # Maya 2025+
            pointer = omui.MQtUtil.mainWindow()
        return qt.wrap_instance(pointer, qt.QtWidgets.QMainWindow) if pointer else None

    # -- input stamps -------------------------------------------------------------------

    def _set_locked_string(self, node: str, attr: str, value: str) -> None:
        cmds = _cmds()
        plug = "%s.%s" % (node, attr)
        # Maya creates a reference node locked: no attribute can be added to it until it
        # is unlocked. Unlock it for the stamp and lock it again as it was.
        node_locked = bool((cmds.lockNode(node, query=True, lock=True) or [False])[0])
        if node_locked:
            cmds.lockNode(node, lock=False)
        try:
            if not cmds.attributeQuery(attr, node=node, exists=True):
                cmds.addAttr(node, longName=attr, dataType="string")
            cmds.setAttr(plug, lock=False)
            cmds.setAttr(plug, value, type="string")
            cmds.setAttr(plug, lock=True)
        finally:
            if node_locked:
                cmds.lockNode(node, lock=True)

    def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
        self._set_locked_string(node, STAMP_ID_ATTR, str(publish_version_id))
        self._set_locked_string(node, STAMP_NUMBER_ATTR, str(int(number)))

    def iter_input_stamps(self):
        cmds = _cmds()
        nodes = cmds.ls("*." + STAMP_ID_ATTR, recursive=True, objectsOnly=True) or []
        for node in nodes:
            # A stamp inside a referenced file (a nested reference node too) is an input
            # of that file, not of ours. Our own reference nodes are not referenced.
            if cmds.referenceQuery(node, isNodeReferenced=True):
                continue
            publish_version_id = cmds.getAttr("%s.%s" % (node, STAMP_ID_ATTR)) or ""
            number = 0
            if cmds.attributeQuery(STAMP_NUMBER_ATTR, node=node, exists=True):
                try:
                    number = int(cmds.getAttr("%s.%s" % (node, STAMP_NUMBER_ATTR)) or 0)
                except (TypeError, ValueError):
                    number = 0
            yield publish_version_id, number, node

    def read_input_paths(self) -> List[str]:
        """This scene's own references, gpuCaches and Alembic nodes: what is inside a
        referenced file is that file's input, not this scene's."""
        cmds = _cmds()
        paths = []
        for path in cmds.file(query=True, reference=True) or []:
            paths.append(path.split("{")[0])  # "rig.ma{2}": the second copy of rig.ma
        for node_type, attr in (("gpuCache", "cacheFileName"), ("AlembicNode", "abc_File")):
            for node in nodes_of_type(node_type):
                if cmds.referenceQuery(node, isNodeReferenced=True):
                    continue
                paths.append(cmds.getAttr("%s.%s" % (node, attr)) or "")
        return [p for p in paths if p]

    def write_ingest_info(self, node, info: Mapping[str, Any]) -> None:
        self._set_locked_string(node, STAMP_INGEST_ATTR, json.dumps(dict(info), sort_keys=True))

    def ingest_info(self, node) -> dict:
        cmds = _cmds()
        if not cmds.attributeQuery(STAMP_INGEST_ATTR, node=node, exists=True):
            return {}
        try:
            info = json.loads(cmds.getAttr("%s.%s" % (node, STAMP_INGEST_ATTR)) or "{}")
        except (TypeError, ValueError):
            return {}
        return info if isinstance(info, dict) else {}

    def select_nodes(self, nodes: List[Any]) -> None:
        cmds = _cmds()
        picked = []
        for node in nodes:
            if cmds.nodeType(node) == "reference":
                # A reference node is not in the outliner: select what it brought in.
                picked.extend(cmds.referenceQuery(node, nodes=True, dagPath=True) or [])
            else:
                picked.append(node)
        cmds.select(picked, replace=True)

    def remove_input(self, node) -> None:
        cmds = _cmds()
        if cmds.nodeType(node) == "reference":
            path = cmds.referenceQuery(node, filename=True)
            cmds.file(path, removeReference=True)
        else:
            cmds.delete(node)

    def replace_input(self, node, abs_path: str) -> bool:
        """Reload a reference from ``abs_path`` (its edits stay), or point a gpuCache at
        it; anything else cannot be repathed."""
        cmds = _cmds()
        path = str(abs_path).replace("\\", "/")
        if cmds.nodeType(node) == "reference":
            file_type = MAYA_FILE_TYPES.get(os.path.splitext(path)[1].lower())
            options = {"type": file_type} if file_type else {}
            cmds.file(path, loadReference=node, **options)
            return True
        shapes = cmds.listRelatives(node, shapes=True, type="gpuCache", fullPath=True) or []
        if not shapes:
            return False
        for shape in shapes:
            cmds.setAttr(shape + ".cacheFileName", path, type="string")
        return True

    def reload_input(self, node) -> bool:
        """Reload a reference from its file, or refresh a gpuCache (TM4's Reload All
        References)."""
        cmds = _cmds()
        if cmds.nodeType(node) == "reference":
            cmds.file(loadReference=node)
            return True
        shapes = cmds.listRelatives(node, shapes=True, type="gpuCache", fullPath=True) or []
        if cmds.nodeType(node) == "gpuCache":
            shapes = [node]
        if not shapes:
            return False
        cmds.gpuCache(shapes, edit=True, refresh=True)
        return True

    # -- ingest (TM4's ingest/source.py) ---------------------------------------------------

    def reference_scene(self, abs_path: str, namespace: str = "") -> str:
        """Reference a Maya scene and return its reference node."""
        cmds = _cmds()
        namespace = namespace or os.path.splitext(os.path.basename(abs_path))[0]
        new_nodes = cmds.file(
            abs_path,
            reference=True,
            groupLocator=True,
            mergeNamespacesOnClash=False,
            namespace=namespace,
            returnNewNodes=True,
        )
        # Ask through a new node: the path alone is ambiguous when referenced twice.
        anchor = new_nodes[0] if new_nodes else abs_path
        return cmds.referenceQuery(anchor, referenceNode=True)

    def import_scene(self, abs_path: str) -> List[str]:
        """Import a Maya scene and return its new top (assembly) nodes."""
        cmds = _cmds()
        new_nodes = cmds.file(abs_path, i=True, returnNewNodes=True) or []
        assemblies = set(cmds.ls(assemblies=True, long=True) or [])
        tops = [n for n in cmds.ls(new_nodes, long=True) or [] if n in assemblies]
        return tops

    def ingest(
        self,
        abs_path: str,
        publish_version_id: str,
        number: int,
        mode: str = "reference",
        namespace="",
    ) -> List[str]:
        """Bring a published Maya scene in and stamp it. Returns the stamped nodes."""
        if mode == "reference":
            nodes = [self.reference_scene(abs_path, namespace)]
        elif mode == "import":
            nodes = self.import_scene(abs_path)
        else:
            raise ValueError("mode must be 'reference' or 'import', not %r" % mode)
        for node in nodes:
            self.write_input_stamp(node, publish_version_id, number)
        return nodes
