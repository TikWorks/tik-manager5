"""Photoshop, driven through its Tik Manager panel (``tik_bridge.photoshop_link``).

Nothing here runs inside Photoshop: the handler lives in Tik Manager's own Python
(``tik_bridge.photoshop_setup.host``) and asks the UXP panel to do each scene step. The
panel's side is a handful of generic calls (``info``, ``save``, ``open``, ``thumbnail``,
``place``, ``layers``, ``select``, ``delete``, ``relink``, ``xmp_get`` and ``xmp_set``);
what to save and with which options is decided here, so it is tested here.

Ingest places a published image or document as a smart object, linked (Reference: the
scene inventory relinks it in place to a new version) or embedded (Import). The input
stamps live in the document's own XMP metadata (``tik:inputs``, keyed by layer id), so
they travel with the ``.psd`` and survive renaming layers.

Better than TM4 (COM, Windows only, Photoshop's active document only): macOS works,
images can be ingested (TM4 could only open a ``.psd``), and ingested images are tracked
and updated like any DCC's inputs.

Python 3.9 syntax.
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
from typing import Any, Dict, List, Mapping, Optional, Tuple
from xml.sax.saxutils import escape, unescape

from tik_bridge import photoshop_link
from tik_bridge.handlers.base import DccHandler

__all__ = [
    "DOCUMENT_EXTENSIONS",
    "IMAGE_EXTENSIONS",
    "Layer",
    "PhotoshopHandler",
    "image_options",
    "read_inputs",
    "write_inputs",
]

#: What the Image extract and ingest handle.
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".tga", ".exr", ".bmp")
#: Documents Photoshop saves (the Source extract writes and the Source ingest places).
DOCUMENT_EXTENSIONS = (".psd", ".psb")

TIK_NS = "http://tikmanager.com/ns/tm5/1.0/"
_INPUTS = re.compile(r"<tik:inputs>(.*?)</tik:inputs>", re.DOTALL)
#: Photoshop serializes a simple property as an attribute of rdf:Description.
_INPUTS_ATTR = re.compile(r"""\s+tik:inputs\s*=\s*(["'])(.*?)\1""", re.DOTALL)
_DESCRIPTION = re.compile(r"<rdf:Description\b([^>]*?)(/?)>", re.DOTALL)
_EMPTY_XMP = (
    '<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
    '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
    ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
    '  <rdf:Description rdf:about=""/>\n'
    " </rdf:RDF>\n"
    "</x:xmpmeta>\n"
    '<?xpacket end="w"?>'
)


# -- input stamps in XMP ---------------------------------------------------------------


def read_inputs(xmp: Optional[str]) -> Dict[str, Dict[str, Any]]:
    """``{layer id: {"id", "number", "ingest"}}`` from a document's XMP."""
    found = _INPUTS.search(xmp or "")
    if found:
        value = unescape(found.group(1))
    else:
        found = _INPUTS_ATTR.search(xmp or "")
        if not found:
            return {}
        value = html.unescape(found.group(2))
    try:
        inputs = json.loads(value)
    except ValueError:
        return {}
    return inputs if isinstance(inputs, dict) else {}


def write_inputs(xmp: Optional[str], inputs: Mapping[str, Any]) -> str:
    """``xmp`` with its ``tik:inputs`` replaced (added when missing, removed when empty)."""
    if xmp and xmp.strip():
        text = _INPUTS_ATTR.sub("", _INPUTS.sub("", xmp))
    else:
        text = _EMPTY_XMP
    if not inputs:
        return text
    found = _DESCRIPTION.search(text)
    if found is None:
        raise ValueError("the document's XMP has no rdf:Description")
    attrs, closed = found.group(1), found.group(2)
    if "xmlns:tik=" not in attrs:
        attrs += ' xmlns:tik="%s"' % TIK_NS
    value = "<tik:inputs>%s</tik:inputs>" % escape(json.dumps(dict(inputs), sort_keys=True))
    if closed:
        replacement = "<rdf:Description%s>%s</rdf:Description>" % (attrs, value)
    else:
        replacement = "<rdf:Description%s>%s" % (attrs, value)
    return text[: found.start()] + replacement + text[found.end() :]


# -- save options --------------------------------------------------------------------


def image_options(
    file_format: str,
    quality: int = 12,
    embed_profile: bool = True,
    alpha: bool = True,
    layers: bool = False,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """``(as, extra)``: the ``save`` descriptor's format object and its other keys, for
    an image format (TM4's Image extract options)."""
    fmt = file_format.lower().lstrip(".")
    if fmt in ("jpg", "jpeg"):
        return (
            {
                "_obj": "JPEG",
                "extendedQuality": max(0, min(12, int(quality))),
                "matteColor": {"_enum": "matteColor", "_value": "none"},
            },
            {"embedProfiles": bool(embed_profile)},
        )
    if fmt == "png":
        return (
            {
                "_obj": "PNGFormat",
                "method": {"_enum": "PNGMethod", "_value": "thorough"},
                "PNGInterlaceType": {"_enum": "PNGInterlaceType", "_value": "PNGInterlaceNone"},
            },
            {"embedProfiles": bool(embed_profile)},
        )
    if fmt in ("tif", "tiff"):
        return (
            {
                "_obj": "TIFF",
                "byteOrder": {"_enum": "platform", "_value": "IBMPC"},
                "layerCompression": {"_enum": "encoding", "_value": "RLE"},
            },
            {
                "alphaChannels": bool(alpha),
                "layers": bool(layers),
                "embedProfiles": bool(embed_profile),
            },
        )
    if fmt == "tga":
        return ({"_obj": "targaFormat", "bitDepth": 32, "compression": 1}, {"alphaChannels": True})
    raise ValueError("Photoshop's Image extract writes jpg, png, tif or tga, not %r" % file_format)


def document_options(ext: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The ``save`` descriptor for a ``.psd`` or a ``.psb``."""
    kind = "largeDocumentFormat" if ext.lower() == ".psb" else "photoshop35Format"
    return {"_obj": kind, "maximizeCompatibility": True}, {}


class Layer:
    """A layer of the open document: an ingest's node (the scene inventory shows its name)."""

    def __init__(
        self, layer_id: int, name: str = "", kind: str = "", link: str = "", missing=False
    ):
        self.id = int(layer_id)
        self.name = name
        self.kind = kind
        #: The file a linked smart object reads ("" for any other layer).
        self.link = link
        self.missing = bool(missing)
        #: Its input stamp, as the listing that yielded it read it (``None``: not read).
        self.stamp = None  # type: Optional[Dict[str, Any]]

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "Layer":
        return cls(
            data["id"],
            str(data.get("name") or ""),
            str(data.get("kind") or ""),
            str(data.get("link") or ""),
            data.get("missing"),
        )

    def __eq__(self, other) -> bool:
        return isinstance(other, Layer) and other.id == self.id

    def __hash__(self) -> int:
        return hash(self.id)

    def __str__(self) -> str:
        return self.name or "layer %d" % self.id

    def __repr__(self) -> str:
        return "<Layer %d %r>" % (self.id, self.name)


class PhotoshopHandler(DccHandler):
    """The open Photoshop document, through the panel. ``link`` defaults to the one this
    process serves."""

    name = "photoshop"
    formats = list(DOCUMENT_EXTENSIONS)
    #: What it does (TM5-155; tests/bridge/test_capabilities.py keeps it true).
    CAPABILITIES = frozenset({"thumbnail", "ingest", "resolution"})
    thumbnails_enabled = True

    def __init__(self, link=None):
        self._link = link

    @property
    def link(self):
        link = self._link or photoshop_link.current()
        if link is None:
            raise photoshop_link.PhotoshopUnavailable(photoshop_link.NOT_CONNECTED)
        return link

    def call(self, method: str, **params: Any) -> Any:
        return self.link.call(method, **params)

    def document(self) -> Optional[Dict[str, Any]]:
        """The active document (``id``, ``name``, ``path``, ``saved``, ``width``,
        ``height``, ``bits``), or None when none is open."""
        doc = (self.call("info") or {}).get("document")
        return doc if isinstance(doc, dict) else None

    def _document(self) -> Dict[str, Any]:
        doc = self.document()
        if doc is None:
            raise photoshop_link.PhotoshopError("No document is open in Photoshop.")
        return doc

    # -- identity and the scene ------------------------------------------------------------

    def get_dcc_version(self) -> str:
        try:
            return str((self.call("info") or {}).get("version") or "")
        except photoshop_link.PhotoshopUnavailable:
            return ""

    def current_scene(self) -> Optional[str]:
        try:
            doc = self.document()
        except photoshop_link.PhotoshopUnavailable:
            return None
        path = (doc or {}).get("path") or ""
        return os.path.normpath(path) if path else None

    def is_modified(self) -> bool:
        doc = self.document()
        return bool(doc) and not doc.get("saved", True)

    def open(self, path, force: bool = True) -> None:
        """Open ``path`` as a new document tab (Photoshop keeps the others open)."""
        self.call("open", path=os.fspath(path))

    def get_resolution(self) -> Optional[Tuple[int, int]]:
        doc = self.document()
        if not doc or not doc.get("width"):
            return None
        return int(doc["width"]), int(doc["height"])

    def _save_as(self, abs_path: str) -> str:
        self.save_document(abs_path, copy=False)
        return abs_path

    def save_document(self, abs_path: str, copy: bool) -> str:
        """Save the document as a ``.psd`` or ``.psb`` (a copy keeps the open file's name)."""
        fmt, extra = document_options(os.path.splitext(abs_path)[1])
        self.call("save", path=abs_path, format=fmt, extra=extra, copy=copy)
        return abs_path

    def save_image(self, abs_path: str, file_format: str, **options: Any) -> str:
        """Save a copy as an image (:func:`image_options` takes ``options``)."""
        parent = os.path.dirname(abs_path)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        fmt, extra = image_options(file_format, **options)
        self.call("save", path=abs_path, format=fmt, extra=extra, copy=True)
        return abs_path

    def _capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
        """A flattened, 8-bit duplicate, fitted into ``width`` x ``height`` and saved as a
        JPEG (TM4's thumbnail); the document itself is left as it was."""
        self.call("thumbnail", path=abs_path, width=int(width), height=int(height))
        return True

    def main_window(self):
        return _photoshop_window()

    # -- layers ----------------------------------------------------------------------------

    def layers(self) -> List[Layer]:
        """Every layer of the active document, groups' layers included."""
        return [Layer.from_json(item) for item in self.call("layers") or []]

    def _read(self) -> Tuple[str, Dict[str, Dict[str, Any]]]:
        """The document's XMP and the stamps in it, from one fetch (the packet can be
        megabytes)."""
        xmp = self.call("xmp_get")
        return xmp, read_inputs(xmp)

    def _inputs(self) -> Dict[str, Dict[str, Any]]:
        return self._read()[1]

    def _set_inputs(self, inputs: Mapping[str, Any], xmp: str) -> None:
        """Write ``inputs`` into ``xmp``, the packet :meth:`_read` just returned."""
        self.call("xmp_set", xmp=write_inputs(xmp, inputs))

    def iter_input_stamps(self):
        try:
            if self.document() is None:
                return
            inputs = self._inputs()
            if not inputs:
                return
            layers = self.layers()
        except photoshop_link.PhotoshopUnavailable:
            return
        for layer in layers:  # document order; stamps of deleted layers are skipped
            stamp = inputs.get(str(layer.id)) or {}
            if stamp.get("id"):
                layer.stamp = stamp
                yield str(stamp["id"]), _int(stamp.get("number")), layer

    def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
        xmp, inputs = self._read()
        stamp = dict(inputs.get(str(node.id)) or {})
        stamp.update(id=str(publish_version_id), number=int(number))
        inputs[str(node.id)] = stamp
        self._set_inputs(inputs, xmp)
        if isinstance(node, Layer):
            node.stamp = stamp

    def write_ingest_info(self, node, info: Mapping[str, Any]) -> None:
        xmp, inputs = self._read()
        stamp = dict(inputs.get(str(node.id)) or {})
        stamp["ingest"] = dict(info)
        inputs[str(node.id)] = stamp
        self._set_inputs(inputs, xmp)
        if isinstance(node, Layer):
            node.stamp = stamp

    def ingest_info(self, node) -> dict:
        # A layer from iter_input_stamps carries the stamp that listing read: the
        # inventory asks for every layer's, and each fetch is the whole XMP packet.
        stamp = getattr(node, "stamp", None)
        if not isinstance(stamp, dict):
            stamp = self._inputs().get(str(node.id)) or {}
        info = stamp.get("ingest")
        return dict(info) if isinstance(info, dict) else {}

    def read_input_paths(self) -> List[str]:
        """The files the document's linked smart objects read."""
        try:
            return [os.path.normpath(layer.link) for layer in self.layers() if layer.link]
        except photoshop_link.PhotoshopUnavailable:
            return []

    def select_nodes(self, nodes) -> None:
        self.call("select", ids=[node.id for node in nodes])

    def remove_input(self, node) -> None:
        self.call("delete", ids=[node.id])
        xmp, inputs = self._read()
        if inputs.pop(str(node.id), None) is not None:
            self._set_inputs(inputs, xmp)

    def replace_input(self, node, abs_path: str) -> bool:
        """Relink a linked smart object to ``abs_path`` (its transforms and masks stay).
        An embedded one cannot be repathed: the inventory places the new version again."""
        if not getattr(node, "link", ""):
            # The node's link comes from the listing that found it (iter_input_stamps, in
            # the same request); only a layer known by its id alone is looked up.
            current = next((layer for layer in self.layers() if layer.id == node.id), None)
            if current is None or not current.link:
                return False
        self.call("relink", id=node.id, path=os.fspath(abs_path))
        return True

    def place(self, abs_path: str, linked: bool, name: Optional[str] = None) -> Layer:
        """Place a file as a smart object, linked or embedded, named ``name`` (default:
        the file's name)."""
        layer = self.call(
            "place",
            path=os.fspath(abs_path),
            linked=bool(linked),
            name=name or os.path.splitext(os.path.basename(abs_path))[0],
        )
        return Layer.from_json(layer)

    def ingest(self, abs_path: str, publish_version_id: str, number: int, mode: str = "reference"):
        """Place a published file and stamp it: Reference links it, Import embeds it."""
        if mode not in ("reference", "import"):
            raise ValueError("mode must be 'reference' or 'import', not %r" % mode)
        self._document()
        layer = self.place(abs_path, linked=mode == "reference")
        self.write_input_stamp(layer, publish_version_id, number)
        return layer


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


class _Window:
    def __init__(self, hwnd: int):
        self.hwnd = hwnd

    def winId(self) -> int:  # noqa: N802 - Qt's spelling, read by hub_attach
        return self.hwnd


def _photoshop_window():
    """Photoshop's main window on Windows (its class is ``Photoshop``), wrapped so
    ``winId()`` gives the HWND the hub makes its owner; None elsewhere or when it is
    not open."""
    if not sys.platform.startswith("win"):
        return None
    import ctypes

    hwnd = ctypes.windll.user32.FindWindowW("Photoshop", None)
    return _Window(int(hwnd)) if hwnd else None
