"""Gaffer (TM4's ``dcc/gaffer/main.py``), through ``Gaffer`` and ``GafferUI``.

Gaffer can have several scripts open, each in its own window. TM4 only knew the script
whose menu was clicked last, and failed when nothing had been clicked yet. Here the
script is the one whose Tik Manager menu was used last, or the first open one.

Saves the script as ``.gfr``, reads and sets the frame range, playback range and frame
rate, and writes a copy for the Source extract with ``serialiseToFile`` (TM4 renamed the
script, saved and renamed it back, which marked it as changed).

Ingest goes further than TM4, which created a SceneReader and forgot it:

- scenes (Alembic, USD, SCC, VDB) come in through a ``SceneReader`` and images through an
  ``ImageReader``;
- a published ``.gfr`` is imported into a Box named after it.

Each node carries a ``user.tik_input`` plug, saved with the script, so the scene
inventory lists it and points a reader at a newer publish in place.

Python 3.9 syntax: this runs inside Gaffer. ``Gaffer`` is imported inside methods, so the
module imports anywhere.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Mapping, Optional

from tik_bridge.handlers.base import DccHandler, FrameRanges

__all__ = [
    "IMAGE_EXTENSIONS",
    "SCENE_EXTENSIONS",
    "STAMP_PLUG",
    "GafferHandler",
    "current_script",
    "set_current_script",
]

SCENE_EXTENSIONS = (".abc", ".usd", ".usda", ".usdc", ".usdz", ".scc", ".lscc", ".vdb")
IMAGE_EXTENSIONS = (".exr", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".tga", ".dpx")
STAMP_PLUG = "tik_input"
READERS = ("SceneReader", "ImageReader")

#: The application (set by the startup file) and the script the menu was used in.
_STATE: Dict[str, Any] = {"application": None, "script": None}


def _gaffer():
    import Gaffer

    return Gaffer


def set_current_script(script, application=None) -> None:
    _STATE["script"] = script
    if application is not None:
        _STATE["application"] = application


def current_script():
    """The script the Tik Manager menu was used in, while it is open; else the first one."""
    application = _STATE["application"]
    scripts = list(application.root()["scripts"].children()) if application is not None else []
    chosen = _STATE["script"]
    if chosen is not None and (application is None or chosen in scripts):
        return chosen
    return scripts[0] if scripts else None


class GafferHandler(DccHandler):
    """The current Gaffer script."""

    name = "gaffer"
    formats = [".gfr"]
    #: What it does (TM5-155; tests/bridge/test_capabilities.py keeps it true).
    CAPABILITIES = frozenset({"thumbnail", "ingest", "fps", "ranges"})
    thumbnails_enabled = True

    # -- identity and the script ------------------------------------------------------------

    def get_dcc_version(self) -> str:
        return str(_gaffer().About.versionString())

    def script(self):
        script = current_script()
        if script is None:
            raise RuntimeError("No Gaffer script is open.")
        return script

    def current_scene(self) -> Optional[str]:
        script = current_script()
        path = str(script["fileName"].getValue()) if script is not None else ""
        return os.path.normpath(path) if path else None

    def is_modified(self) -> bool:
        script = current_script()
        return bool(script is not None and script["unsavedChanges"].getValue())

    def _save_as(self, abs_path: str) -> str:
        script = self.script()
        script["fileName"].setValue(abs_path.replace("\\", "/"))
        script.save()
        application = _STATE["application"]
        if application is not None:
            try:
                import GafferUI

                GafferUI.FileMenu.addRecentFile(application, abs_path)
            except ImportError:
                pass
        return abs_path

    def save_copy(self, abs_path: str) -> str:
        """The Source extract: the script written to ``abs_path``; it keeps its own name and
        its unsaved state."""
        self.script().serialiseToFile(abs_path.replace("\\", "/"))
        return abs_path

    def open(self, path, force: bool = True) -> None:
        """Load a script into the current one. Unsaved changes are dropped with ``force``;
        without it they stop the open (TM4 dropped them either way)."""
        script = self.script()
        if not force and self.is_modified():
            raise RuntimeError("The open script has unsaved changes.")
        script["fileName"].setValue(os.fspath(path).replace("\\", "/"))
        script.load()

    def main_window(self):
        try:
            import GafferUI
        except ImportError:
            return None
        window = GafferUI.ScriptWindow.acquire(self.script(), createIfNecessary=False)
        return window._qtWidget() if window is not None else None

    def _capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
        """The script's window, fitted into ``width`` x ``height`` and centred (TM4 saved
        the full-size grab)."""
        import GafferUI

        from tik_bridge import qt

        window = GafferUI.ScriptWindow.acquire(self.script(), createIfNecessary=False)
        if window is None:
            return False
        grab = (
            window._qtWidget()
            .grab()
            .scaled(
                width,
                height,
                qt.qt_enum("AspectRatioMode", "KeepAspectRatio"),
                qt.qt_enum("TransformationMode", "SmoothTransformation"),
            )
        )
        image = qt.QtGui.QPixmap(width, height)
        image.fill(qt.QtGui.QColor(0, 0, 0))
        painter = qt.QtGui.QPainter(image)
        painter.drawPixmap((width - grab.width()) // 2, (height - grab.height()) // 2, grab)
        painter.end()
        return bool(image.save(abs_path, "JPG", 90))

    # -- frames -------------------------------------------------------------------------------

    def _playback(self):
        try:
            import GafferUI
        except ImportError:
            return None
        return GafferUI.Playback.acquire(self.script().context())

    def get_fps(self) -> Optional[float]:
        script = current_script()
        return float(script["framesPerSecond"].getValue()) if script is not None else None

    def set_fps(self, fps) -> None:
        self.script()["framesPerSecond"].setValue(float(fps))

    def get_ranges(self) -> Optional[FrameRanges]:
        script = current_script()
        if script is None:
            return None
        start = float(script["frameRange"]["start"].getValue())
        end = float(script["frameRange"]["end"].getValue())
        playback = self._playback()
        low, high = playback.getFrameRange() if playback is not None else (start, end)
        return FrameRanges(start, float(low), float(high), end)

    def set_ranges(self, ranges) -> None:
        values = ranges.to_list() if hasattr(ranges, "to_list") else list(ranges)
        script = self.script()
        script["frameRange"]["start"].setValue(int(values[0]))
        script["frameRange"]["end"].setValue(int(values[3]))
        playback = self._playback()
        if playback is not None:
            playback.setFrameRange(int(values[1]), int(values[2]))

    def get_current_frame(self) -> Optional[float]:
        script = current_script()
        return float(script["frame"].getValue()) if script is not None else None

    # -- inputs --------------------------------------------------------------------------------

    def nodes(self) -> List[Any]:
        script = current_script()
        return list(script.children(_gaffer().Node)) if script is not None else []

    def _stamp(self, node) -> Dict[str, Any]:
        user = node["user"]
        if STAMP_PLUG not in user:
            return {}
        try:
            stamp = json.loads(str(user[STAMP_PLUG].getValue()))
        except ValueError:
            return {}
        return stamp if isinstance(stamp, dict) else {}

    def _set_stamp(self, node, stamp: Mapping[str, Any]) -> None:
        gaffer = _gaffer()
        user = node["user"]
        if STAMP_PLUG not in user:
            user[STAMP_PLUG] = gaffer.StringPlug(
                flags=gaffer.Plug.Flags.Default | gaffer.Plug.Flags.Dynamic
            )
        user[STAMP_PLUG].setValue(json.dumps(dict(stamp), sort_keys=True))

    def iter_input_stamps(self):
        for node in self.nodes():
            stamp = self._stamp(node)
            if not stamp.get("id"):
                continue
            try:
                number = int(stamp.get("number") or 0)
            except (TypeError, ValueError):
                number = 0
            yield str(stamp["id"]), number, node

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
        return str(node.getName())

    def readers(self) -> List[Any]:
        return [n for n in self.nodes() if type(n).__name__ in READERS]

    def read_input_paths(self) -> List[str]:
        """The files the scene and image readers read."""
        paths = [str(n["fileName"].getValue()) for n in self.readers()]
        return [os.path.normpath(p) for p in paths if p]

    def select_nodes(self, nodes) -> None:
        selection = self.script().selection()
        selection.clear()
        for node in nodes:
            selection.add(node)

    def remove_input(self, node) -> None:
        node.parent().removeChild(node)

    def replace_input(self, node, abs_path: str) -> bool:
        """Point a reader at ``abs_path``; an imported ``.gfr`` is imported again."""
        if type(node).__name__ not in READERS:
            return False
        node["fileName"].setValue(os.fspath(abs_path).replace("\\", "/"))
        return True

    def _add(self, node, path: str):
        node.setName(self._node_name(path))
        self.script().addChild(node)
        return node

    @staticmethod
    def _node_name(path: str) -> str:
        stem = os.path.splitext(os.path.basename(path))[0]
        # Gaffer takes [A-Za-z0-9_] only: Unicode letters (str.isalnum) are replaced too
        name = "".join(c if c.isascii() and c.isalnum() else "_" for c in stem)
        return name if name[:1].isascii() and name[:1].isalpha() else "_" + name

    def ingest(self, abs_path: str, publish_version_id: str, number: int, mode: str = "import"):
        """Bring a published scene, image or ``.gfr`` in and stamp its node."""
        if mode not in ("reference", "import"):
            raise ValueError("mode must be 'reference' or 'import', not %r" % mode)
        path = os.fspath(abs_path).replace("\\", "/")
        ext = os.path.splitext(path)[1].lower()
        if ext in SCENE_EXTENSIONS:
            import GafferScene

            node = self._add(GafferScene.SceneReader(), path)
            node["fileName"].setValue(path)
        elif ext in IMAGE_EXTENSIONS:
            import GafferImage

            node = self._add(GafferImage.ImageReader(), path)
            node["fileName"].setValue(path)
        elif ext == ".gfr":
            node = self._add(_gaffer().Box(), path)
            self.script().importFile(path, parent=node)
        else:
            raise ValueError("Gaffer cannot ingest %s files" % ext)
        self.write_input_stamp(node, publish_version_id, number)
        return node
