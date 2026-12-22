"""3ds Max handler, ported from TM4's ``dcc/max/main.py``, ``utils.py``, ``extract/`` and
``ingest/``.

``pymxs`` is imported inside each call, so this module imports outside 3ds Max (tests
inject a fake ``pymxs``).

Fixed from TM4: ``get_ranges`` returns the range (TM4's returned None, and its
``set_ranges`` called ``get_ranges``); the version is the release year (2025), not
MAXScript's internal number (27000); changing the frame rate keeps the range in frames.

Input stamps are user properties (``tik_publish_version_id``,
``tik_publish_version_number``, ``tik_ingest``) on the top nodes an ingest made: the
merged or imported hierarchy's roots, or the XRef objects of a referenced ``.max``. Every
ingest also gathers its nodes in a layer named after the file.

Exporters and importers change their options between 3ds Max versions; ``set_options``
sets only the options the running 3ds Max has, so the plugins work from 2024 on.

Python 3.9 syntax: this file runs inside 3ds Max.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
from typing import Any, Dict, Iterator, List, Mapping, Optional, Tuple

from tik_bridge.handlers.base import DccHandler, FrameRanges

__all__ = [
    "MAX_FORMATS",
    "MaxHandler",
    "STAMP_ID_PROP",
    "STAMP_INGEST_PROP",
    "STAMP_NUMBER_PROP",
    "USD_EXTENSIONS",
    "max_year",
    "selected",
    "set_options",
]

STAMP_ID_PROP = "tik_publish_version_id"
STAMP_NUMBER_PROP = "tik_publish_version_number"
STAMP_INGEST_PROP = "tik_ingest"

MAX_FORMATS = [".max"]
USD_EXTENSIONS = (".usd", ".usda", ".usdc", ".usdz")


def _rt():
    from pymxs import runtime

    return runtime


def max_year() -> int:
    """The release year: MAXScript's ``maxVersion()`` says 27000 for 3ds Max 2025."""
    return 1998 + int(_rt().maxVersion()[0]) // 1000


def _frame(value) -> float:
    """A MAXScript time as frames."""
    return float(getattr(value, "frame", value))


def _batch_mode() -> bool:
    """True in 3dsmaxbatch and other quiet runs, where ``getSaveRequired()`` never turns
    true."""
    try:
        return bool(_rt().GetQuietMode())
    except Exception:
        return False


def _batch_state() -> str:
    """What a batch run can tell a change by: the animation range, frame rate, render
    size, and every node with its class, parent, transform, layer and keys."""
    rt = _rt()
    parts = []  # type: List[Any]
    for read in (
        lambda: (str(rt.animationRange.start), str(rt.animationRange.end)),
        lambda: rt.frameRate,
        lambda: (rt.renderWidth, rt.renderHeight),
    ):
        try:
            parts.append(read())
        except Exception:
            parts.append(None)
    for node in list(rt.objects):
        item = [str(node.name)]
        for read in _NODE_STATE:
            try:
                item.append(read(rt, node))
            except Exception:
                item.append(None)
        parts.append(tuple(item))
    return repr(parts)


_NODE_STATE = (
    lambda rt, node: str(rt.classOf(node)),
    lambda rt, node: str(node.parent.name) if node.parent is not None else None,
    lambda rt, node: str(node.transform),
    lambda rt, node: str(node.layer.name),
    lambda rt, node: str(rt.getPolygonCount(node)),
    lambda rt, node: _transform_at_end(rt, node),  # animation edits
)


def _transform_at_end(rt, node) -> str:
    import pymxs  # type: ignore[import-not-found]

    with pymxs.attime(rt.animationRange.end):
        return str(node.transform)


def set_options(target, values: Mapping[str, Any]) -> List[str]:
    """Set ``values`` on an exporter or importer (``AlembicExport``, a USD options
    object), skipping the ones this 3ds Max does not have. Returns the skipped names."""
    rt = _rt()
    skipped = []
    for key, value in values.items():
        try:
            setattr(target, key, rt.Name(value[1:]) if _is_name(value) else value)
        except (AttributeError, RuntimeError):  # not in this version
            skipped.append(key)
    return skipped


def _is_name(value) -> bool:
    """``"#ogawa"``: a MAXScript name."""
    return isinstance(value, str) and value.startswith("#")


@contextlib.contextmanager
def selected(nodes) -> Iterator[None]:
    """Select ``nodes`` for the block, then put the artist's selection back."""
    rt = _rt()
    before = list(rt.selection)
    rt.clearSelection()
    if nodes:
        rt.select(list(nodes))
    try:
        yield
    finally:
        rt.clearSelection()
        if before:
            rt.select(before)


def _descendants(node) -> list:
    found = [node]
    for child in list(node.children):
        found.extend(_descendants(child))
    return found


class MaxHandler(DccHandler):
    name = "3dsmax"
    formats = list(MAX_FORMATS)
    #: What it does (TM5-155; tests/bridge/test_capabilities.py keeps it true).
    CAPABILITIES = frozenset(
        {
            "save_selection",
            "thumbnail",
            "ingest",
            "fps",
            "ranges",
            "resolution",
            "project",
            "cameras",
        }
    )
    thumbnails_enabled = True
    single_range = True

    def get_dcc_version(self) -> str:
        return str(max_year())

    # -- save / open -----------------------------------------------------------------

    #: 3dsmaxbatch only: (file, state) when this handler last saved or opened the scene.
    _saved_state = None  # type: Optional[tuple]

    def _mark_saved(self) -> None:
        if _batch_mode():
            self._saved_state = (self.current_scene(), _batch_state())

    def _save_as(self, abs_path: str) -> str:
        if not _rt().saveMaxFile(str(abs_path), quiet=True):
            raise RuntimeError("3ds Max could not save %s" % abs_path)
        self._mark_saved()
        return abs_path

    def _save(self, abs_path: str) -> None:
        self._save_as(abs_path)

    def selection_count(self) -> int:
        return len(list(_rt().selection))

    def _save_selection(self, abs_path: str) -> str:
        rt = _rt()
        if rt.saveNodes(list(rt.selection), str(abs_path), quiet=True) is False:
            raise RuntimeError("3ds Max could not save the selection to %s" % abs_path)
        return abs_path

    def open(self, abs_path: str, force: bool = True) -> None:
        # From Python, 3ds Max never prompts: "not force" means refuse.
        if not force and self.is_modified():
            raise RuntimeError("the open scene has unsaved changes")
        if not _rt().loadMaxFile(str(abs_path), useFileUnits=True, quiet=True):
            raise RuntimeError("3ds Max could not open %s" % abs_path)
        self._mark_saved()

    def is_modified(self) -> bool:
        """``getSaveRequired()``, except in 3dsmaxbatch (headless publish), where it stays
        false whatever changes: there the scene is compared with what it was when this
        handler last saved or opened it, so a publish never copies a stale file as its
        source. A scene it did not open counts as changed."""
        if not _batch_mode():
            return bool(_rt().getSaveRequired())
        saved = self._saved_state
        if saved is None or saved[0] != self.current_scene():
            return True
        return _batch_state() != saved[1]

    def current_scene(self) -> Optional[str]:
        rt = _rt()
        if rt.maxFilePath and rt.maxFileName:
            return os.path.abspath(os.path.join(str(rt.maxFilePath), str(rt.maxFileName)))
        return None

    def save_copy(self, abs_path: str) -> None:
        """A copy of the open scene at ``abs_path``; the open scene keeps its name and its
        unsaved changes (a saved, unchanged scene is copied byte for byte)."""
        rt = _rt()
        current = self.current_scene()
        if current and os.path.isfile(current) and not self.is_modified():
            shutil.copyfile(current, str(abs_path))
            return
        if not rt.saveMaxFile(str(abs_path), clearNeedSaveFlag=False, useNewFile=False, quiet=True):
            raise RuntimeError("3ds Max could not save a copy to %s" % abs_path)

    # -- thumbnail (TM4's generate_thumbnail) -----------------------------------------------

    def _capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
        if _rt().isNetServer():
            return False  # rendering on the farm: no viewport
        with clean_viewport():
            fit_viewport(abs_path, width, height, fill=True)
        return True

    # -- timeline --------------------------------------------------------------------------

    def get_ranges(self) -> Optional[FrameRanges]:
        span = _rt().animationRange
        start, end = _frame(span.start), _frame(span.end)
        return FrameRanges(start, start, end, end)

    def set_ranges(self, ranges) -> None:
        if not isinstance(ranges, FrameRanges):
            ranges = FrameRanges.from_list(ranges)
        rt = _rt()
        rt.animationRange = rt.interval(int(ranges.start), int(ranges.end))

    def get_fps(self) -> Optional[float]:
        return float(_rt().frameRate)

    def set_fps(self, fps: float) -> None:
        """3ds Max keeps the range in time, so a new rate moves it; TM4 put it back, as
        this does."""
        ranges = self.get_ranges()
        _rt().frameRate = int(round(float(fps)))
        self.set_ranges(ranges)

    def get_resolution(self) -> Optional[Tuple[int, int]]:
        rt = _rt()
        return int(rt.renderWidth), int(rt.renderHeight)

    def set_resolution(self, width: int, height: int) -> None:
        rt = _rt()
        rt.renderWidth, rt.renderHeight = int(width), int(height)

    def get_current_frame(self) -> Optional[float]:
        return _frame(_rt().sliderTime)

    def _set_project_context(self, root: str, remap: Mapping[str, str], done: List[str]):
        """TM4's set project: the project folder."""
        config = _rt().pathConfig
        current = str(config.getCurrentProjectFolder() or "")
        if current.replace("\\", "/").rstrip("/").lower() != root.rstrip("/").lower():
            config.setCurrentProjectFolder(root)
            done.append("Set the 3ds Max project to %s" % root)

    def main_window(self):
        try:
            import qtmax

            return qtmax.GetQMaxMainWindow()
        except Exception:  # no Qt here: the hub opens as a free window
            return None

    # -- cameras and previews ---------------------------------------------------------------

    def cameras(self) -> List[str]:
        rt = _rt()
        return [n.name for n in rt.cameras if not rt.isKindOf(n, rt.TargetObject)]

    def playblast(self, folder: str, stem: str, camera: str, frames, size, ext: str) -> None:
        """Capture the active viewport through ``camera``, one image per frame, to
        ``<folder>/<stem>.<frame>.<ext>`` at ``size``. The viewport's view, the time slider
        and the selection are put back afterwards, also when a capture fails."""
        rt = _rt()
        node = rt.getNodeByName(camera)
        if node is None:
            raise RuntimeError("there is no camera %s" % camera)
        view = rt.viewport
        before_camera = view.getCamera()
        before_type = view.getType()
        before_tm = None if before_camera is not None else view.getTM()
        before_time = rt.sliderTime
        before_selection = list(rt.selection)
        rt.clearSelection()  # TM4: no selection highlight in previews
        try:
            view.setCamera(node)
            with clean_viewport():
                for frame in range(int(frames[0]), int(frames[1]) + 1):
                    rt.sliderTime = frame
                    rt.completeRedraw()
                    path = os.path.join(folder, "%s.%04d.%s" % (stem, frame, ext))
                    # The viewport rarely has the preview's aspect: never stretch or cut it.
                    fit_viewport(path, int(size[0]), int(size[1]), fill=False)
        finally:
            if before_camera is not None:
                view.setCamera(before_camera)
            else:
                view.setType(before_type)
                if before_tm is not None:
                    view.setTM(before_tm)
            rt.sliderTime = before_time
            if before_selection:
                rt.select(before_selection)

    # -- input stamps ----------------------------------------------------------------------------

    def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
        rt = _rt()
        rt.setUserProp(node, STAMP_ID_PROP, str(publish_version_id))
        rt.setUserProp(node, STAMP_NUMBER_PROP, str(int(number)))

    def iter_input_stamps(self):
        rt = _rt()
        for node in list(rt.objects):
            found = rt.getUserProp(node, STAMP_ID_PROP)
            if not found:
                continue
            try:
                number = int(float(rt.getUserProp(node, STAMP_NUMBER_PROP) or 0))
            except (TypeError, ValueError):
                number = 0
            yield str(found), number, node

    # -- the scene inventory ---------------------------------------------------------------------

    def read_input_paths(self) -> List[str]:
        """The files this scene reads from outside itself: XRef scenes and objects, and
        Alembic caches."""
        rt = _rt()
        paths: List[str] = []

        def add(path) -> None:
            if path:
                found = os.path.abspath(_resolve(path))
                if found not in paths:
                    paths.append(found)

        for index in range(1, int(rt.xrefs.getXRefFileCount()) + 1):
            add(rt.xrefs.getXRefFile(index).filename)
        for node in list(rt.objects):
            add(_source_of(node.baseObject))
        return paths

    def write_ingest_info(self, node, info: Mapping[str, Any]) -> None:
        _rt().setUserProp(node, STAMP_INGEST_PROP, json.dumps(dict(info)))

    def ingest_info(self, node) -> dict:
        try:
            info = json.loads(str(_rt().getUserProp(node, STAMP_INGEST_PROP) or "{}"))
        except (TypeError, ValueError):
            return {}
        return info if isinstance(info, dict) else {}

    def select_nodes(self, nodes) -> None:
        rt = _rt()
        rt.clearSelection()
        found = []
        seen = set()
        for node in nodes:
            for n in _descendants(node):
                if n.handle not in seen:
                    seen.add(n.handle)
                    found.append(n)
        if found:
            rt.select(found)

    def remove_input(self, node) -> None:
        """Delete a stamped node and everything under it."""
        _rt().delete(_descendants(node))

    def replace_input(self, node, abs_path: str) -> bool:
        """Point an XRef object, or an Alembic object, at ``abs_path`` in place (its
        transform and modifiers stay); merged and imported nodes cannot be repathed. The
        stamp and the objects under it that read the same file as the stamp move (an
        XRef'd hierarchy, an Alembic import's shapes); XRef or Alembic objects from other
        files parented under it, or held in a merged ``.max``, keep reading their own."""
        rt = _rt()
        ext = os.path.splitext(str(abs_path))[1].lower()
        if ext not in (".max", ".abc"):
            return False
        if ext == ".max":
            # Only an XRef object stamp (xref_max stamps each XRef object) repaths; a
            # merged .max is removed and merged again.
            merged = self.ingest_info(node).get("mode") == "import"
            current = _source_of(node.baseObject)
            if merged or not current.lower().endswith(".max"):
                return False
        else:
            # An Alembic import's stamp is its container; its first shape names the file.
            sources = [_source_of(n.baseObject) for n in _descendants(node)]
            current = next((s for s in sources if s.lower().endswith(".abc")), "")
            if not current:
                return False
        targets = [
            n.baseObject
            for n in _descendants(node)
            if _same_file(_source_of(n.baseObject), current)
        ]
        path = str(abs_path).replace("\\", "/")
        for target in targets:
            if rt.isProperty(target, "filename"):
                target.filename = path
            else:
                target.source = path
        try:
            rt.objXRefMgr.UpdateAllRecords()
        except Exception:  # no XRef objects among them
            pass
        return True

    # -- ingest (TM4's ingest/) ---------------------------------------------------------------

    def _new_nodes(self, action) -> list:
        """Run ``action``; the top nodes it added (their parents existed before or none)."""
        rt = _rt()
        before = {n.handle for n in rt.objects}
        action()
        made = [n for n in rt.objects if n.handle not in before]
        handles = {n.handle for n in made}
        return [n for n in made if n.parent is None or n.parent.handle not in handles]

    def _gather(self, abs_path: str, tops: list) -> None:
        """Put what an ingest made in a layer named after the file."""
        rt = _rt()
        name = os.path.splitext(os.path.basename(str(abs_path)))[0]
        layer = rt.LayerManager.getLayerFromName(name) or rt.LayerManager.newLayerFromName(name)
        for top in tops:
            for node in _descendants(top):
                layer.addNode(node)

    def _import(self, abs_path: str, using) -> None:
        rt = _rt()
        if not rt.importFile(str(abs_path), rt.Name("noPrompt"), using=using):
            raise RuntimeError("3ds Max could not import %s" % abs_path)

    def merge_max(self, abs_path: str) -> list:
        """Merge a ``.max`` (TM4's Import), duplicate names renamed."""
        rt = _rt()

        def merge():
            if not rt.mergeMaxFile(
                str(abs_path), rt.Name("autoRenameDups"), rt.Name("renameMtlDups"), quiet=True
            ):
                raise RuntimeError("3ds Max could not merge %s" % abs_path)

        return self._new_nodes(merge)

    def xref_max(self, abs_path: str) -> list:
        """XRef every object of a ``.max`` (TM4's Reference)."""
        rt = _rt()
        names = rt.getMAXFileObjectNames(str(abs_path), quiet=True)
        return self._new_nodes(lambda: rt.xrefs.addNewXRefObject(str(abs_path), names))

    def import_alembic(self, abs_path: str, up_axis: str = "y") -> list:
        """Import an Alembic as TM4's Model import: no time range change."""
        rt = _rt()
        set_options(
            rt.AlembicImport,
            {
                "CoordinateSystem": "#zup" if up_axis == "z" else "#yup",
                "ImportToRoot": False,
                "FitTimeRange": False,
                "SetStartTime": False,
                "UVs": True,
                "Normals": True,
                "VertexColors": True,
                "ExtraChannels": True,
                "Velocity": False,
                "MaterialIDs": True,
                "Visibility": True,
                "ShapeSuffix": False,
            },
        )
        return self._new_nodes(lambda: self._import(abs_path, rt.Alembic_Import))

    def import_fbx(self, abs_path: str, animation: bool = True) -> list:
        """Import an FBX as new nodes (TM4's Animation import merged into existing nodes
        by name, which silently changed the artist's objects)."""
        rt = _rt()
        rt.FBXImporterSetParam(rt.Name("ResetImport"))
        rt.FBXImporterSetParam(rt.Name("Mode"), rt.Name("create"))
        rt.FBXImporterSetParam(rt.Name("Animation"), bool(animation))
        return self._new_nodes(lambda: self._import(abs_path, rt.FBXIMP))

    def import_usd(self, abs_path: str) -> list:
        rt = _rt()
        options = rt.USDImporter.createOptions()
        # The importer's TimeMode stays AllRange: #current is an exporter value, and the
        # importer logs it as a MAXScript error (3dsmaxbatch then exits with errors).
        set_options(options, {"Materials": True})
        return self._new_nodes(
            lambda: rt.USDImporter.ImportFile(str(abs_path), importOptions=options)
        )

    def import_stl(self, abs_path: str) -> list:
        return self._new_nodes(lambda: self._import(abs_path, _rt().STL_Import))

    def ingest(
        self,
        abs_path: str,
        publish_version_id: str,
        number: int,
        mode: str = "reference",
        up_axis: str = "y",
        animation: bool = True,
    ):
        """Bring a published file in and stamp its top nodes. Returns them.

        ``.max``: XRef objects (``mode="reference"``) or merged (``"import"``, as TM4).
        Alembic, FBX, USD and STL are imported: an Alembic as written with ``up_axis``
        ("y" or "z"), an FBX with its ``animation`` or without.
        """
        if mode not in ("reference", "import"):
            raise ValueError("mode must be 'reference' or 'import', not %r" % mode)
        ext = os.path.splitext(str(abs_path))[1].lower()
        if ext == ".max":
            tops = self.xref_max(abs_path) if mode == "reference" else self.merge_max(abs_path)
        elif ext == ".abc":
            tops = self.import_alembic(abs_path, up_axis)
        elif ext == ".fbx":
            tops = self.import_fbx(abs_path, animation)
        elif ext in USD_EXTENSIONS:
            tops = self.import_usd(abs_path)
        elif ext == ".stl":
            tops = self.import_stl(abs_path)
        else:
            raise ValueError("3ds Max cannot ingest %r files" % ext)
        if not tops:
            raise RuntimeError("Bringing in %s added nothing to the scene" % abs_path)
        self._gather(abs_path, tops)
        for node in tops:
            self.write_input_stamp(node, publish_version_id, number)
        return tops

    # -- export (the extractors call these) ---------------------------------------------------

    def _export(self, abs_path: str, nodes, using, selected_only: bool = True) -> None:
        rt = _rt()
        flags = {"selectedOnly": True} if selected_only else {}
        with selected(nodes):
            done = rt.exportFile(str(abs_path), rt.Name("noPrompt"), using=using, **flags)
        if not done:
            raise RuntimeError("3ds Max could not export %s" % os.path.basename(str(abs_path)))

    def export_alembic(self, abs_path: str, nodes, frames=None, up_axis: str = "y", **extra):
        """``frames`` is ``(start, end, samples)``, or None for the current frame."""
        rt = _rt()
        values: Dict[str, Any] = {
            "CoordinateSystem": "#zup" if up_axis == "z" else "#yup",
            "ArchiveType": "#ogawa",
            "ParticleAsMesh": True,
            "ShapeSuffix": False,
            "Hidden": True,
            "Normals": True,
            "VertexColors": True,
            "ExtraChannels": True,
            "Velocity": frames is not None,
            "MaterialIDs": True,
            "Visibility": True,
            "LayerName": True,
            "MaterialName": True,
            "ObjectID": True,
            "CustomAttributes": True,
        }
        if frames is None:
            values["AnimTimeRange"] = "#currentFrame"
        else:
            values.update(
                AnimTimeRange="#startEnd",
                StartFrame=int(frames[0]),
                EndFrame=int(frames[1]),
                SamplesPerFrame=int(frames[2]),
            )
        values.update(extra)
        set_options(rt.AlembicExport, values)
        self._export(abs_path, nodes, rt.Alembic_Export)

    def export_fbx(self, abs_path: str, nodes, frames=None, **params) -> None:
        """``frames`` is ``(start, end, step)`` to bake, or None for no animation.
        ``params`` are FBXExporterSetParam names (``Cameras=False``)."""
        rt = _rt()
        values: Dict[str, Any] = {
            "Animation": frames is not None,
            "Skin": True,
            "Shape": True,
            "Cameras": True,
            "Lights": True,
        }
        if frames is not None:
            values.update(
                BakeAnimation=True,
                BakeFrameStart=float(frames[0]),
                BakeFrameEnd=float(frames[1]),
                BakeFrameStep=int(frames[2]),
                BakeResampleAnimation=True,
            )
        values.update(params)
        rt.FBXExporterSetParam(rt.Name("ResetExport"))
        for key, value in values.items():
            rt.FBXExporterSetParam(rt.Name(key), value)
        self._export(abs_path, nodes, rt.FBXEXP)

    def export_usd(self, abs_path: str, nodes, frames=None, up_axis: str = "y", **extra):
        """``frames`` is ``(start, end, samples)``, or None for the current frame."""
        rt = _rt()
        options = rt.USDExporter.createOptions()
        values: Dict[str, Any] = {
            "Meshes": True,
            "Shapes": True,
            "Lights": True,
            "Cameras": True,
            "Skin": True,
            "Morpher": True,
            "Materials": True,
            "ShadingMode": "#useRegistry",
            "AllMaterialTargets": "#UsdPreviewSurface",
            "HiddenObjects": True,
            "UseUSDVisibility": True,
            "FileFormat": "#binary",
            "Normals": "#asPrimvar",
            "UpAxis": "#" + up_axis,
            "BakeObjectOffsetTransform": True,
            "PreserveEdgeOrientation": True,
            "RootPrimPath": "/",
        }
        if frames is None:
            values["TimeMode"] = "#current"
        else:
            values.update(
                TimeMode="#frameRange",
                StartFrame=float(frames[0]),
                EndFrame=float(frames[1]),
                SamplesPerFrame=int(frames[2]),
            )
        values.update(extra)
        set_options(options, values)
        with selected(nodes):
            done = rt.USDExporter.ExportFile(
                str(abs_path), exportOptions=options, contentSource=rt.Name("selected")
            )
        if not done:
            raise RuntimeError("3ds Max could not export %s" % os.path.basename(str(abs_path)))

    def export_stl(self, abs_path: str, node) -> None:
        # The STL exporter refuses selectedOnly (it returns false and writes nothing) and
        # writes the selection on its own.
        self._export(abs_path, [node], _rt().STL_Export, selected_only=False)


def _same_file(a: str, b: str) -> bool:
    """True when two paths 3ds Max holds name one file (slashes and case aside)."""

    def norm(path: str) -> str:
        return os.path.normcase(os.path.normpath(str(path).replace("\\", "/"))).lower()

    return bool(a) and bool(b) and norm(a) == norm(b)


def _resolve(path) -> str:
    """``path`` as 3ds Max reads it: a relative asset path is under the project folder,
    never under Python's working directory. ``""`` stays ``""``."""
    path = str(path or "")
    if not path:
        return ""
    config = _rt().pathConfig
    try:
        if not config.isAbsolutePath(path):
            path = str(config.convertPathToAbsolute(path))
    except Exception:  # a pathConfig without them: leave the path as 3ds Max gave it
        pass
    return path


def _source_of(base) -> str:
    """The file an XRef object or an Alembic object reads, or ``""``."""
    rt = _rt()
    for name in ("filename", "source"):
        if rt.isProperty(base, name):
            value = getattr(base, name)
            if value and str(value).lower().endswith((".max", ".abc")):
                return str(value)
    return ""


@contextlib.contextmanager
def clean_viewport() -> Iterator[None]:
    """The viewports without their label ("[+] [Perspective]...") and ViewCube, which a
    grab would show; the artist's own settings are put back afterwards."""
    rt = _rt()
    before = []
    for owner, name in ((rt.ViewportButtonMgr, "EnableButtons"), (rt.ViewCubeOps, "Visibility")):
        before.append((owner, name, getattr(owner, name)))
    try:
        for owner, name, _shown in before:
            setattr(owner, name, False)
        # Without this redraw the label stays in the grab when the cube was off already.
        rt.completeRedraw()
        yield
    finally:
        for owner, name, shown in before:
            setattr(owner, name, shown)
        rt.completeRedraw()


def fit_viewport(path: str, width: int, height: int, fill: bool) -> None:
    """Save the active viewport as an image of ``width`` x ``height`` at ``path``, at its
    own aspect: ``fill`` covers the image and cuts what is over (thumbnails), else the
    whole view shows on black (preview frames, whose framing must not change)."""
    rt = _rt()
    raw = "%s.grab.png" % os.path.splitext(str(path))[0]
    grab = rt.gw.getViewportDib()
    try:
        grab.filename = raw
        rt.save(grab)
    finally:
        rt.close(grab)
    try:
        fit_image(raw, str(path), width, height, fill)
    finally:
        with contextlib.suppress(OSError):
            os.remove(raw)


def fit_image(source: str, path: str, width: int, height: int, fill: bool) -> None:
    """``source`` scaled into ``path`` (see ``fit_viewport``). With Qt: 3ds Max's own bitmap
    copy neither smooths nor keeps the colours (the result is too bright)."""
    from tik_bridge.qt import QtCore, QtGui, qt_enum

    image = QtGui.QImage(source)
    if image.isNull():
        raise RuntimeError("the viewport could not be captured")
    aspect = "KeepAspectRatioByExpanding" if fill else "KeepAspectRatio"
    image = image.scaled(
        QtCore.QSize(width, height),
        qt_enum("AspectRatioMode", aspect),
        qt_enum("TransformationMode", "SmoothTransformation"),
    )
    left, top = (width - image.width()) // 2, (height - image.height()) // 2
    frame = QtGui.QImage(width, height, QtGui.QImage.Format_RGB32)
    frame.fill(QtGui.QColor(0, 0, 0))
    painter = QtGui.QPainter(frame)
    painter.drawImage(left, top, image)
    painter.end()
    if not frame.save(path, None, 92):
        raise RuntimeError("could not write %s" % path)
