"""Cinema 4D (new in TM5, TM5-98), through ``c4d``.

The scene is the active document. It saves as ``.c4d`` with ``SaveDocument`` and points
the document at its new name, so Cinema 4D's title, recent files and relative texture
paths follow it. Frame ranges are the document's animation range (``MinTime`` /
``MaxTime``) around its preview range (``LoopMinTime`` / ``LoopMaxTime``); fps and the
render resolution come from the document and its active render settings.

Exports go through Cinema 4D's own scene savers (Alembic, FBX, USD) with their settings
set first, and a copy of the scene is a clone of the document saved elsewhere, so the open
document keeps its name and its unsaved state.

Ingest:

- a published ``.c4d`` comes in as an XRef (Reference: the scene inventory points it at a
  newer publish in place) or merged under a Null named after it (Import);
- Alembic comes in as an Alembic generator (Reference) or merged (Import);
- FBX, USD and OBJ are merged under a Null.

Each top object carries its stamp in its own data container (``STAMP_ID``), saved with
the document, so the scene inventory lists it.

Python 3.9 syntax: this runs inside Cinema 4D (2023 runs Python 3.9). ``c4d`` is imported
inside methods, so the module imports anywhere.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Iterator, List, Mapping, Optional, Tuple

from tik_bridge.handlers.base import DccHandler, FrameRanges
from tik_bridge.native_window import process_main_window

__all__ = [
    "ALEMBIC_PATH_PARAM",
    "USD_EXTENSIONS",
    "Cinema4dHandler",
    "MERGE_EXTENSIONS",
    "STAMP_ID",
]

#: The data container id an input stamp is kept under on an object (a Tik Manager id).
STAMP_ID = 1066300
#: The parameter that holds an Alembic generator's file.
ALEMBIC_PATH_PARAM = "ALEMBIC_PATH"
#: The parameter that holds an XRef's file.
XREF_PATH_PARAM = "ID_CA_XREF_FILE"
#: USD extensions: Cinema 4D's USD saver writes ``.usdc`` or ``.usda`` whatever was asked.
USD_EXTENSIONS = (".usd", ".usda", ".usdc")
#: What ingest merges into the document.
MERGE_EXTENSIONS = (".c4d", ".abc", ".fbx", ".usd", ".usda", ".usdc", ".usdz", ".obj")
#: Scene savers, by extension: (``c4d`` format constant, selection-only setting).
EXPORTERS = {
    ".abc": ("FORMAT_ABCEXPORT", "ABCEXPORT_SELECTION_ONLY"),
    ".fbx": ("FORMAT_FBX_EXPORT", "FBXEXPORT_SELECTION_ONLY"),
    ".usd": ("FORMAT_USDEXPORT", "USDEXPORTER_SELECTION_ONLY"),
    ".usda": ("FORMAT_USDEXPORT", "USDEXPORTER_SELECTION_ONLY"),
    ".usdc": ("FORMAT_USDEXPORT", "USDEXPORTER_SELECTION_ONLY"),
    ".obj": ("FORMAT_OBJ2EXPORT", ""),
}


def _c4d():
    import c4d

    return c4d


def _const(name: str) -> Any:
    value = getattr(_c4d(), name, None)
    if value is None:
        raise RuntimeError("this Cinema 4D has no %s" % name)
    return value


def _walk(first) -> Iterator[Any]:
    """Every object from ``first`` on, depth first."""
    node = first
    while node is not None:
        yield node
        yield from _walk(node.GetDown())
        node = node.GetNext()


def _selectable(c4d, node) -> Any:
    """The object or material ``node`` belongs to: itself, a tag's object, or the owner a
    shader hangs under (``GetMain``); None when there is none."""
    for _ in range(64):  # shaders nest; never loop forever
        if node is None or isinstance(node, (c4d.BaseObject, c4d.BaseMaterial)):
            return node
        if isinstance(node, c4d.BaseTag):
            node = node.GetObject()
        elif hasattr(node, "GetMain"):
            node = node.GetMain()
        else:
            return None
    return None


class Cinema4dHandler(DccHandler):
    """The active Cinema 4D document."""

    name = "cinema4d"
    formats = [".c4d"]
    #: What it does (TM5-155; tests/bridge/test_capabilities.py keeps it true).
    CAPABILITIES = frozenset(
        {"save_selection", "thumbnail", "ingest", "fps", "ranges", "resolution"}
    )
    thumbnails_enabled = True

    # -- identity and the document ---------------------------------------------------------

    def get_dcc_version(self) -> str:
        number = int(_c4d().GetC4DVersion())
        return "%d.%d.%d" % (number // 1000, (number // 100) % 10, number % 100)

    def doc(self):
        doc = _c4d().documents.GetActiveDocument()
        if doc is None:
            raise RuntimeError("No Cinema 4D document is open.")
        return doc

    def current_scene(self) -> Optional[str]:
        doc = self.doc()
        folder, name = str(doc.GetDocumentPath() or ""), str(doc.GetDocumentName() or "")
        if not folder or not name:
            return None
        return os.path.normpath(os.path.join(folder, name))

    def is_modified(self) -> bool:
        return bool(self.doc().GetChanged())

    def _write(self, doc, abs_path: str, fmt: str, flags: str = "SAVEDOCUMENTFLAGS_NONE"):
        c4d = _c4d()
        if not c4d.documents.SaveDocument(doc, abs_path, _const(flags), _const(fmt)):
            raise RuntimeError("Cinema 4D could not write %s" % abs_path)

    def _save_as(self, abs_path: str) -> str:
        """Point the document at ``abs_path``, then save it: ``SaveDocument`` clears the
        changed flag, and renaming after it would set it again (``SetChanged`` takes no
        value in Cinema 4D 2025, it only marks the document changed)."""
        doc = self.doc()
        before = (doc.GetDocumentPath(), doc.GetDocumentName())
        doc.SetDocumentPath(os.path.dirname(abs_path))
        doc.SetDocumentName(os.path.basename(abs_path))
        try:
            self._write(doc, abs_path, "FORMAT_C4DEXPORT")
        except Exception:
            doc.SetDocumentPath(before[0])
            doc.SetDocumentName(before[1])
            raise
        _c4d().EventAdd()
        return abs_path

    def save_copy(self, abs_path: str) -> str:
        """The Source extract: a clone of the document written to ``abs_path``; the open
        document keeps its name and its unsaved state."""
        clone = self.doc().GetClone(_const("COPYFLAGS_NONE"))
        self._write(clone, abs_path, "FORMAT_C4DEXPORT", "SAVEDOCUMENTFLAGS_DONTADDTORECENTLIST")
        return abs_path

    def open(self, path, force: bool = True) -> None:
        """Open ``path`` as the active document. Without ``force`` unsaved changes stop it;
        with it the document that was open is closed without saving."""
        c4d = _c4d()
        previous = c4d.documents.GetActiveDocument()
        if not force and previous is not None and previous.GetChanged():
            raise RuntimeError("The open document has unsaved changes.")
        if not c4d.documents.LoadFile(os.fspath(path)):
            raise RuntimeError("Cinema 4D could not open %s" % path)
        # c4d hands out a new wrapper on every call, so the documents are compared with ==,
        # never is; Cinema 4D may already have closed a pristine "Untitled" one on load
        active = c4d.documents.GetActiveDocument()
        if previous is not None and previous.IsAlive() and not (previous == active):
            c4d.documents.KillDocument(previous)
        c4d.EventAdd()

    def _capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
        """A hardware preview render of the active view at ``width`` x ``height``."""
        c4d = _c4d()
        doc = self.doc()
        settings = doc.GetActiveRenderData().GetDataInstance().GetClone(_const("COPYFLAGS_NONE"))
        settings[c4d.RDATA_XRES] = float(width)
        settings[c4d.RDATA_YRES] = float(height)
        settings[c4d.RDATA_RENDERENGINE] = c4d.RDATA_RENDERENGINE_PREVIEWHARDWARE
        bitmap = c4d.bitmaps.BaseBitmap()
        bitmap.Init(int(width), int(height))
        done = c4d.documents.RenderDocument(doc, settings, bitmap, c4d.RENDERFLAGS_EXTERNAL)
        if done != c4d.RENDERRESULT_OK:
            return False
        return bitmap.Save(abs_path, c4d.FILTER_JPG) == c4d.IMAGERESULT_OK

    def main_window(self):
        """Cinema 4D has no Qt window; on Windows its own main window, so the hub stays in
        front of it."""
        return _main_window()

    # -- frames, fps and resolution ---------------------------------------------------------

    def get_fps(self) -> Optional[float]:
        return float(self.doc().GetFps())

    def set_fps(self, fps) -> None:
        self.doc().SetFps(int(round(float(fps))))
        _c4d().EventAdd()

    def get_ranges(self) -> Optional[FrameRanges]:
        doc = self.doc()
        fps = doc.GetFps()
        return FrameRanges(
            float(doc.GetMinTime().GetFrame(fps)),
            float(doc.GetLoopMinTime().GetFrame(fps)),
            float(doc.GetLoopMaxTime().GetFrame(fps)),
            float(doc.GetMaxTime().GetFrame(fps)),
        )

    def set_ranges(self, ranges) -> None:
        values = ranges.to_list() if hasattr(ranges, "to_list") else list(ranges)
        c4d = _c4d()
        doc = self.doc()
        fps = doc.GetFps()
        doc.SetMinTime(c4d.BaseTime(int(values[0]), fps))
        doc.SetMaxTime(c4d.BaseTime(int(values[3]), fps))
        doc.SetLoopMinTime(c4d.BaseTime(int(values[1]), fps))
        doc.SetLoopMaxTime(c4d.BaseTime(int(values[2]), fps))
        c4d.EventAdd()

    def get_current_frame(self) -> Optional[float]:
        doc = self.doc()
        return float(doc.GetTime().GetFrame(doc.GetFps()))

    def get_resolution(self) -> Optional[Tuple[int, int]]:
        c4d = _c4d()
        data = self.doc().GetActiveRenderData()
        return int(data[c4d.RDATA_XRES]), int(data[c4d.RDATA_YRES])

    def set_resolution(self, width: int, height: int) -> None:
        c4d = _c4d()
        data = self.doc().GetActiveRenderData()
        data[c4d.RDATA_XRES] = float(width)
        data[c4d.RDATA_YRES] = float(height)
        c4d.EventAdd()

    # -- exports ------------------------------------------------------------------------------

    def export(
        self,
        abs_path: str,
        selection_only: bool = False,
        frames: Optional[Tuple[float, float]] = None,
    ) -> str:
        """Write the document (or its selected objects) with Cinema 4D's saver for the
        extension of ``abs_path``; Alembic takes a frame range."""
        c4d = _c4d()
        ext = os.path.splitext(abs_path)[1].lower()
        if ext not in EXPORTERS:
            raise ValueError("Cinema 4D cannot export %s files" % ext)
        fmt, selection_key = EXPORTERS[ext]
        found = c4d.plugins.FindPlugin(_const(fmt), c4d.PLUGINTYPE_SCENESAVER)
        if found is None:
            raise RuntimeError("this Cinema 4D has no %s exporter" % ext)
        private: Dict[str, Any] = {}
        found.Message(c4d.MSG_RETRIEVEPRIVATEDATA, private)
        options = private.get("imexporter")
        if options is not None:
            if selection_key and getattr(c4d, selection_key, None) is not None:
                options[getattr(c4d, selection_key)] = bool(selection_only)
            if frames is not None and ext == ".abc":  # plain frame numbers, not BaseTime
                options[c4d.ABCEXPORT_FRAME_START] = int(frames[0])
                options[c4d.ABCEXPORT_FRAME_END] = int(frames[1])
            if ext in USD_EXTENSIONS:
                kind = "USDEXPORTER_FILEFORMAT_" + ("USDA" if ext == ".usda" else "USDC")
                if getattr(c4d, "USDEXPORTER_FILEFORMAT", None) is not None and hasattr(c4d, kind):
                    options[c4d.USDEXPORTER_FILEFORMAT] = getattr(c4d, kind)
        self._write(self.doc(), abs_path, fmt, "SAVEDOCUMENTFLAGS_DONTADDTORECENTLIST")
        if ext in USD_EXTENSIONS:
            _usd_written_as(abs_path)
        return abs_path

    def selection_count(self) -> Optional[int]:
        c4d = _c4d()
        return len(self.doc().GetActiveObjects(c4d.GETACTIVEOBJECTFLAGS_NONE))

    def _save_selection(self, abs_path: str) -> str:
        """Export Selection as Work: the selected objects isolated into a document of their
        own (with their materials) and saved; the open document is left as it was."""
        c4d = _c4d()
        doc = self.doc()
        picked = doc.GetActiveObjects(c4d.GETACTIVEOBJECTFLAGS_NONE)
        isolated = c4d.documents.IsolateObjects(doc, picked)
        self._write(isolated, abs_path, "FORMAT_C4DEXPORT", "SAVEDOCUMENTFLAGS_DONTADDTORECENTLIST")
        return abs_path

    # -- inputs --------------------------------------------------------------------------------

    def objects(self) -> List[Any]:
        return list(_walk(self.doc().GetFirstObject()))

    def _stamp(self, obj) -> Dict[str, Any]:
        text = str(obj.GetDataInstance().GetString(STAMP_ID) or "")
        if not text:
            return {}
        try:
            stamp = json.loads(text)
        except ValueError:
            return {}
        return stamp if isinstance(stamp, dict) else {}

    def _set_stamp(self, obj, stamp: Mapping[str, Any]) -> None:
        obj.GetDataInstance().SetString(STAMP_ID, json.dumps(dict(stamp), sort_keys=True))

    def iter_input_stamps(self):
        for obj in self.objects():
            stamp = self._stamp(obj)
            if not stamp.get("id"):
                continue
            try:
                number = int(stamp.get("number") or 0)
            except (TypeError, ValueError):
                number = 0
            yield str(stamp["id"]), number, obj

    def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
        stamp = self._stamp(node)
        stamp.update(id=str(publish_version_id), number=int(number))
        self._set_stamp(node, stamp)

    def write_ingest_info(self, node, info: Mapping[str, Any]) -> None:
        stamp = self._stamp(node)
        stamp["ingest"] = dict(info)
        self._set_stamp(node, stamp)

    def ingest_info(self, node) -> dict:
        info = self._stamp(node).get("ingest")
        return dict(info) if isinstance(info, dict) else {}

    def node_label(self, node) -> str:
        return str(node.GetName())

    def _file_param(self, obj) -> Optional[int]:
        """The parameter holding the file an XRef or an Alembic generator reads."""
        c4d = _c4d()
        for kind, param in (("Oxref", XREF_PATH_PARAM), ("Oalembicgenerator", ALEMBIC_PATH_PARAM)):
            if getattr(c4d, kind, None) is not None and obj.GetType() == getattr(c4d, kind):
                return getattr(c4d, param, None)
        return None

    def read_input_paths(self) -> List[str]:
        """The files the document's XRefs and Alembic generators read."""
        out = []
        for obj in self.objects():
            param = self._file_param(obj)
            if param is not None and obj[param]:
                out.append(os.path.normpath(str(obj[param])))
        return out

    def select_nodes(self, nodes) -> None:
        """Select objects and materials; a shader or a tag (an asset's owner) selects the
        material or object it belongs to."""
        c4d = _c4d()
        doc = self.doc()
        objects, materials = [], []
        for node in nodes:
            node = _selectable(c4d, node)
            picked = materials if isinstance(node, c4d.BaseMaterial) else objects
            if node is not None and not any(node == other for other in picked):
                picked.append(node)
        doc.SetActiveObject(None, c4d.SELECTION_NEW)
        for obj in objects:
            doc.SetActiveObject(obj, c4d.SELECTION_ADD)
        for material in doc.GetMaterials():  # no stale materials next to new objects
            material.DelBit(c4d.BIT_ACTIVE)
        for material in materials:
            doc.SetActiveMaterial(material, c4d.SELECTION_ADD)
        c4d.EventAdd()

    def remove_input(self, node) -> None:
        node.Remove()
        _c4d().EventAdd()

    def replace_input(self, node, abs_path: str) -> bool:
        """Point an XRef or an Alembic generator at ``abs_path``; a merged Null is brought
        in again by the inventory."""
        param = self._file_param(node)
        if param is None:
            return False
        node[param] = os.fspath(abs_path)
        _c4d().EventAdd()
        return True

    @staticmethod
    def _object_name(path: str) -> str:
        return os.path.splitext(os.path.basename(path))[0]

    def _reader(self, kind: str, param: str, path: str):
        c4d = _c4d()
        obj = c4d.BaseObject(_const(kind))
        obj.SetName(self._object_name(path))
        obj[_const(param)] = path
        self.doc().InsertObject(obj)
        return obj

    def _merge(self, path: str):
        """Merge ``path`` and gather what it added under a Null named after it."""
        c4d = _c4d()
        doc = self.doc()
        # c4d hands out a new wrapper on every call, so the old top objects are kept
        # (alive) and compared with ==, never by id()
        before = []
        node = doc.GetFirstObject()
        while node is not None:
            before.append(node)
            node = node.GetNext()
        flags = c4d.SCENEFILTER_OBJECTS | c4d.SCENEFILTER_MATERIALS | c4d.SCENEFILTER_MERGESCENE
        if not c4d.documents.MergeDocument(doc, path, flags):
            raise RuntimeError("Cinema 4D could not merge %s" % path)
        added = []
        node = doc.GetFirstObject()
        while node is not None:
            if not any(node == old for old in before):
                added.append(node)
            node = node.GetNext()
        group = c4d.BaseObject(c4d.Onull)
        group.SetName(self._object_name(path))
        doc.InsertObject(group)
        for obj in added:
            obj.Remove()
            obj.InsertUnderLast(group)
        return group

    def ingest(self, abs_path: str, publish_version_id: str, number: int, mode: str = "import"):
        """Bring a published scene or cache in and stamp its top object."""
        if mode not in ("reference", "import"):
            raise ValueError("mode must be 'reference' or 'import', not %r" % mode)
        path = os.fspath(abs_path)
        ext = os.path.splitext(path)[1].lower()
        if ext not in MERGE_EXTENSIONS:
            raise ValueError("Cinema 4D cannot ingest %s files" % ext)
        if mode == "reference" and ext == ".c4d":
            node = self._reader("Oxref", XREF_PATH_PARAM, path)
        elif mode == "reference" and ext == ".abc":
            node = self._reader("Oalembicgenerator", ALEMBIC_PATH_PARAM, path)
        else:
            node = self._merge(path)
        self.write_input_stamp(node, publish_version_id, number)
        _c4d().EventAdd()
        return node

    # -- missing assets --------------------------------------------------------------------------

    def assets(self) -> List[Dict[str, Any]]:
        """Every file the document uses (textures, caches, XRefs), as Cinema 4D lists them:
        ``{"filename", "exists", "owner"...}``."""
        c4d = _c4d()
        found: List[Dict[str, Any]] = []
        c4d.documents.GetAllAssetsNew(self.doc(), False, "", c4d.ASSETDATA_FLAG_NONE, found)
        return found


def _usd_written_as(abs_path: str) -> None:
    """Move what Cinema 4D's USD saver wrote (``<base>.usdc`` or ``<base>.usda``, by its
    file format setting) to ``abs_path``."""
    if os.path.isfile(abs_path):
        return
    base = os.path.splitext(abs_path)[0]
    for ext in (".usdc", ".usda", ".usd"):
        if os.path.isfile(base + ext):
            os.replace(base + ext, abs_path)
            return
    raise RuntimeError("Cinema 4D did not write %s" % abs_path)


def _main_window():
    """Cinema 4D's main window on Windows (its title names Cinema 4D), or None."""
    return process_main_window("cinema 4d")
