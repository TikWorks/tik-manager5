"""Krita (TM4's ``dcc/krita/main.py``), through Krita's own Python API (``krita``).

Saves the active document as ``.kra``, thumbnails from Krita's own document thumbnail,
reads and sets the animation's frame rate and clip range, exports images, PSD and SVG
for the extracts.

Ingest is new. TM4 opened a published image as a separate document, untracked. Here:

- Reference adds a **file layer**. Krita reloads it from disk, and the scene inventory
  points it at a new version in place.
- Import copies the image's pixels into a new paint layer, converted to the document's
  color space.

The input stamps live in a document annotation (``tik_inputs``, keyed by layer id), so
they are saved inside the ``.kra``.

Python 3.9 syntax: this runs inside Krita. ``krita`` is imported inside methods, so the
module imports anywhere.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
from typing import Any, Dict, List, Mapping, Optional, Tuple

from tik_bridge.handlers.base import DccHandler, FrameRanges

__all__ = [
    "IMAGE_EXTENSIONS",
    "KritaHandler",
    "STAMP_ANNOTATION",
    "all_nodes",
    "merged_svg",
    "opening_own_document",
]

#: The annotation the input stamps are kept in.
STAMP_ANNOTATION = "tik_inputs"
#: Images Krita reads, for the Image ingest.
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".tga", ".exr", ".webp", ".bmp")


#: How deep the handler is in opening or closing a document of its own (an Import's
#: source, a Source extract's copy). Krita's notifier reports those as imageCreated and
#: imageClosed, but the open document stays the same one.
_OWN = {"depth": 0}


@contextlib.contextmanager
def _own_document():
    _OWN["depth"] += 1
    try:
        yield
    finally:
        _OWN["depth"] -= 1


def opening_own_document() -> bool:
    """True while the handler opens or closes a document of its own, so the extension
    keeps the held ingests (TM5-175)."""
    return _OWN["depth"] > 0


def _krita():
    import krita

    return krita


def app():
    return _krita().Krita.instance()


def all_nodes(nodes) -> list:
    """Every node under ``nodes``, groups' children included, top first."""
    out = []
    for node in nodes:
        out.append(node)
        out.extend(all_nodes(node.childNodes()))
    return out


def _uid(node) -> str:
    return str(node.uniqueId()).strip("{}")


def _bytes(data) -> bytes:
    """A ``QByteArray`` (or bytes) as bytes."""
    if data is None:
        return b""
    if hasattr(data, "data"):
        return bytes(data.data())
    return bytes(data)


def merged_svg(svgs: List[str], width_pt: float, height_pt: float) -> str:
    """One SVG holding every vector layer's content (TM4's
    ``export_merged_visible_layers``), sized to the canvas in points as Krita's
    ``toSvg`` writes."""
    inner = []
    for svg in svgs:
        found = re.search(r"<svg[^>]*>(.*?)</svg>", svg, re.DOTALL)
        if found:
            inner.append(found.group(1))
    if not inner:
        raise ValueError("there is no visible vector layer to export")
    head = (
        '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
        '<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg">\n'
    ).format(w=width_pt, h=height_pt)
    return head + "\n".join(inner) + "\n</svg>"


class KritaHandler(DccHandler):
    """The active Krita document."""

    name = "krita"
    formats = [".kra"]
    #: What it does (TM5-155; tests/bridge/test_capabilities.py keeps it true).
    CAPABILITIES = frozenset({"thumbnail", "ingest", "fps", "ranges", "resolution"})
    thumbnails_enabled = True

    def document(self):
        return app().activeDocument()

    def _document(self):
        doc = self.document()
        if doc is None:
            raise RuntimeError("No document is open in Krita.")
        return doc

    # -- identity and the scene ----------------------------------------------------------------

    def get_dcc_version(self) -> str:
        return str(app().version()).split(" ")[0]

    def current_scene(self) -> Optional[str]:
        doc = self.document()
        path = doc.fileName() if doc is not None else ""
        return os.path.normpath(path) if path else None

    def is_modified(self) -> bool:
        """TM4 had none, so the unsaved-changes prompt never fired in Krita."""
        doc = self.document()
        return bool(doc is not None and doc.modified())

    def _save_as(self, abs_path: str) -> str:
        doc = self._document()
        doc.setBatchmode(True)
        try:
            if not doc.saveAs(abs_path):
                raise RuntimeError("Krita could not save %s" % abs_path)
        finally:
            doc.setBatchmode(False)
        return abs_path

    def _save(self, abs_path: str) -> None:
        doc = self._document()
        doc.setBatchmode(True)
        try:
            if not doc.save():
                raise RuntimeError("Krita could not save %s" % abs_path)
        finally:
            doc.setBatchmode(False)

    def save_copy(self, abs_path: str) -> str:
        """Write the document to ``abs_path`` and keep the open one's name (the Source
        extract). TM4 saved over the open document's name."""
        with _own_document():
            copy = self._document().clone()
            copy.setBatchmode(True)
            try:
                if not copy.saveAs(abs_path):
                    raise RuntimeError("Krita could not write %s" % abs_path)
            finally:
                copy.close()
        return abs_path

    def open(self, path, force: bool = True) -> None:
        """Open ``path`` in a new view. With ``force``, a document already open from that
        file is closed first, discarding its changes (TM4 ignored the flag)."""
        abs_path = os.fspath(path)
        krita_app = app()
        for doc in list(krita_app.documents()):
            if os.path.normcase(os.path.normpath(doc.fileName() or "")) == os.path.normcase(
                os.path.normpath(abs_path)
            ):
                if not force:
                    for window in krita_app.windows():
                        for view in window.views():
                            if view.document() == doc:
                                window.activate(view)
                                return
                doc.setModified(False)
                doc.close()
        doc = krita_app.openDocument(abs_path)
        if doc is None:
            raise RuntimeError("Krita could not open %s" % abs_path)
        window = krita_app.activeWindow()
        if window is not None:
            window.addView(doc)
        krita_app.setActiveDocument(doc)

    def _capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
        doc = self.document()
        return bool(doc is not None and doc.thumbnail(width, height).save(abs_path))

    def get_resolution(self) -> Optional[Tuple[int, int]]:
        doc = self.document()
        return (int(doc.width()), int(doc.height())) if doc is not None else None

    def get_fps(self) -> Optional[float]:
        doc = self.document()
        return float(doc.framesPerSecond()) if doc is not None else None

    def set_fps(self, fps: float) -> None:
        self._document().setFramesPerSecond(int(round(fps)))

    def get_ranges(self) -> Optional[FrameRanges]:
        doc = self.document()
        if doc is None:
            return None
        start, end = float(doc.fullClipRangeStartTime()), float(doc.fullClipRangeEndTime())
        try:
            low, high = float(doc.playBackStartTime()), float(doc.playBackEndTime())
        except AttributeError:
            low, high = start, end
        return FrameRanges(start, low, high, end)

    def set_ranges(self, ranges) -> None:
        values = ranges.to_list() if isinstance(ranges, FrameRanges) else list(ranges)
        doc = self._document()
        # Krita 5.3 and newer apply each call in the background, from the range they find: a
        # second call before the first is done puts the old start or end back.
        doc.setFullClipRangeStartTime(int(values[0]))
        doc.waitForDone()
        doc.setFullClipRangeEndTime(int(values[3]))
        doc.waitForDone()
        if hasattr(doc, "setPlayBackRange"):
            low, high = int(values[1]), int(values[2])
            doc.setPlayBackRange(low, high)
            doc.waitForDone()
            if doc.playBackEndTime() == high - 1:  # Krita's own call stops a frame early
                doc.setPlayBackRange(low, high + 1)
                doc.waitForDone()

    def get_current_frame(self) -> Optional[float]:
        doc = self.document()
        return float(doc.currentTime()) if doc is not None else None

    def main_window(self):
        window = app().activeWindow()
        return window.qwindow() if window is not None else None

    # -- exports ---------------------------------------------------------------------------------

    def export_image(self, abs_path: str, options: Mapping[str, Any]) -> str:
        """Export the flattened image with Krita's export options (``InfoObject``)."""
        doc = self._document()
        info = _krita().InfoObject()
        for key, value in options.items():
            info.setProperty(key, value)
        doc.setBatchmode(True)
        try:
            if not doc.exportImage(abs_path, info):
                raise RuntimeError("Krita could not export %s" % os.path.basename(abs_path))
        finally:
            doc.setBatchmode(False)
        return abs_path

    def export_svg(self, abs_path: str) -> str:
        """Every visible vector layer, merged into one SVG."""
        doc = self._document()
        svgs = [
            n.toSvg()
            for n in all_nodes(doc.topLevelNodes())
            if n.type() == "vectorlayer" and n.visible()
        ]
        dpi = float(doc.resolution() or 72)
        text = merged_svg(svgs, doc.width() * 72.0 / dpi, doc.height() * 72.0 / dpi)
        with open(abs_path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return abs_path

    # -- input stamps ----------------------------------------------------------------------------

    def _inputs(self) -> Dict[str, Dict[str, Any]]:
        doc = self.document()
        if doc is None or STAMP_ANNOTATION not in list(doc.annotationTypes()):
            return {}
        try:
            inputs = json.loads(_bytes(doc.annotation(STAMP_ANNOTATION)).decode("utf-8"))
        except ValueError:
            return {}
        return inputs if isinstance(inputs, dict) else {}

    def _set_inputs(self, inputs: Mapping[str, Any]) -> None:
        doc = self._document()
        if not inputs:
            if STAMP_ANNOTATION in list(doc.annotationTypes()):
                doc.removeAnnotation(STAMP_ANNOTATION)
            return
        data = json.dumps(dict(inputs), sort_keys=True).encode("utf-8")
        doc.setAnnotation(STAMP_ANNOTATION, "Tik Manager inputs", data)

    def nodes(self) -> list:
        doc = self.document()
        return all_nodes(doc.topLevelNodes()) if doc is not None else []

    def iter_input_stamps(self):
        inputs = self._inputs()
        if not inputs:
            return
        for node in self.nodes():  # scene order; stamps of deleted layers are skipped
            stamp = inputs.get(_uid(node)) or {}
            if not stamp.get("id"):
                continue
            try:
                number = int(stamp.get("number") or 0)
            except (TypeError, ValueError):
                number = 0
            yield str(stamp["id"]), number, node

    def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
        inputs = self._inputs()
        stamp = dict(inputs.get(_uid(node)) or {})
        stamp.update(id=str(publish_version_id), number=int(number))
        inputs[_uid(node)] = stamp
        self._set_inputs(inputs)

    def write_ingest_info(self, node, info: Mapping[str, Any]) -> None:
        inputs = self._inputs()
        stamp = dict(inputs.get(_uid(node)) or {})
        stamp["ingest"] = dict(info)
        inputs[_uid(node)] = stamp
        self._set_inputs(inputs)

    def ingest_info(self, node) -> dict:
        info = (self._inputs().get(_uid(node)) or {}).get("ingest")
        return dict(info) if isinstance(info, dict) else {}

    def read_input_paths(self) -> List[str]:
        """The files the document's file layers read."""
        return [os.path.normpath(n.path()) for n in self.nodes() if n.type() == "filelayer"]

    def node_label(self, node) -> str:
        return str(node.name())

    def select_nodes(self, nodes) -> None:
        if nodes:
            self._document().setActiveNode(nodes[-1])

    def remove_input(self, node) -> None:
        inputs = self._inputs()
        key = _uid(node)
        node.remove()
        if inputs.pop(key, None) is not None:
            self._set_inputs(inputs)
        self._document().refreshProjection()

    def replace_input(self, node, abs_path: str) -> bool:
        """Point a file layer at ``abs_path`` (its place, opacity and masks stay). A paint
        layer cannot be repathed: the inventory imports the new version again."""
        if node.type() != "filelayer":
            return False
        node.setProperties(os.fspath(abs_path), node.scalingMethod(), node.scalingFilter())
        node.resetCache()
        self._document().refreshProjection()
        return True

    def ingest(self, abs_path: str, publish_version_id: str, number: int, mode: str = "reference"):
        """Bring a published image or document in as a layer and stamp it: Reference adds a
        file layer, Import a paint layer holding a copy of its pixels."""
        if mode not in ("reference", "import"):
            raise ValueError("mode must be 'reference' or 'import', not %r" % mode)
        doc = self._document()
        name = os.path.splitext(os.path.basename(abs_path))[0]
        if mode == "reference":
            node = doc.createFileLayer(name, os.fspath(abs_path), "None")
        else:
            node = self._paint_layer_from(doc, abs_path, name)
        doc.rootNode().addChildNode(node, None)
        doc.refreshProjection()
        self.write_input_stamp(node, publish_version_id, number)
        return node

    def _paint_layer_from(self, doc, abs_path: str, name: str):
        """A paint layer with ``abs_path``'s pixels, in ``doc``'s color space."""
        with _own_document():
            source = app().openDocument(os.fspath(abs_path))
            if source is None:
                raise RuntimeError("Krita could not read %s" % os.path.basename(abs_path))
            try:
                source.setBatchmode(True)
                source.setColorSpace(doc.colorModel(), doc.colorDepth(), doc.colorProfile())
                source.refreshProjection()
                width, height = source.width(), source.height()
                node = doc.createNode(name, "paintlayer")
                node.setPixelData(source.pixelData(0, 0, width, height), 0, 0, width, height)
            finally:
                source.close()
        return node
