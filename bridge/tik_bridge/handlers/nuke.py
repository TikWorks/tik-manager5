"""Nuke handler, ported from TM4's ``dcc/nuke/main.py``, ``utils.py`` and ``ingest/``.

``nuke`` is imported inside each method, so this module imports outside Nuke
(tests inject a fake ``nuke``).

Scripts save as ``.nk``; Nuke Non-commercial saves ``.nknc`` and Nuke Indie
``.nkind``, and ``save_as`` rewrites the extension to the one the license can
write, as TM4 did for ``.nknc``.

The thumbnail is TM4's: the active Viewer's input goes through a temporary
Reformat into a temporary Write, which renders the current frame to a JPEG;
both nodes are deleted and the script's modified flag is put back.

Input stamps are two disabled string knobs, ``tik_publish_version_id`` and
``tik_publish_version_number``, on a ``Tik`` tab of the node that loads the publish: a
Read, ReadGeo or Precomp node, or the top nodes pasted from a published script.

Python 3.9 syntax: this file runs inside Nuke.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Mapping, Optional, Tuple

from tik_bridge.handlers.base import DccHandler, FrameRanges, remap_path, repathable

__all__ = [
    "NukeHandler",
    "NUKE_FORMATS",
    "STAMP_ID_KNOB",
    "STAMP_NUMBER_KNOB",
    "STAMP_TAB_KNOB",
    "license_formats",
]

NUKE_FORMATS = [".nk", ".nknc", ".nkind"]

STAMP_ID_KNOB = "tik_publish_version_id"
STAMP_NUMBER_KNOB = "tik_publish_version_number"
STAMP_TAB_KNOB = "tik_tab"
#: Knob noting how a stamped node came in (JSON: role, mode, ingestor).
STAMP_INGEST_KNOB = "tik_ingest_info"
#: Node classes that read a file through their ``file`` knob (what update repaths).
FILE_READERS = ("Read", "ReadGeo2", "ReadGeo", "Precomp", "Camera2", "Camera3")

SCRIPT_EXTENSIONS = tuple(NUKE_FORMATS)
GEO_EXTENSIONS = (".abc", ".fbx", ".obj", ".usd", ".usda", ".usdc", ".usdz")
#: Anything else is handed to a Read node (image sequences, movies).

#: Name of the temporary Write node the thumbnail renders through (TM4's).
THUMBNAIL_WRITE = "tik_tempWrite"


#: Other mounts of the projects root -> this machine's, read by the filename filter.
_REMAP: Dict[str, str] = {}
_REMAP_FILTER: List[Any] = []


def _remap_filter(filename):
    return remap_path(filename, _REMAP) if _REMAP and filename else filename


def _nuke():
    import nuke

    return nuke


def license_formats() -> List[str]:
    """Extensions the running Nuke license can save, preferred first."""
    env = _nuke().env
    if env.get("nc"):
        return [".nknc"]
    if env.get("indie"):
        return [".nkind"]
    return [".nk"]


def set_project_directory(project_root: Optional[str]) -> bool:
    """Point the script's project directory at ``project_root`` (TM4's set project), so
    relative file paths resolve in the project, leaving the modified flag as it was.
    False when there is no root or nothing changed."""
    if not project_root:
        return False
    nuke = _nuke()
    knob = nuke.root().knob("project_directory")
    value = str(project_root).replace("\\", "/").rstrip("/")
    if knob is None or knob.value() == value:
        return False
    was_modified = nuke.modified()
    knob.setValue(value)
    nuke.root().setModified(was_modified)
    return True


class NukeHandler(DccHandler):
    name = "nuke"
    thumbnails_enabled = True
    single_range = True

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
            "reload",
        }
    )

    @property
    def formats(self) -> List[str]:  # type: ignore[override]
        try:
            preferred = license_formats()
        except ImportError:  # outside Nuke
            return list(NUKE_FORMATS)
        return preferred + [f for f in NUKE_FORMATS if f not in preferred]

    def get_dcc_version(self) -> str:
        return str(_nuke().NUKE_VERSION_STRING)

    # -- save / open ---------------------------------------------------------------------

    def licensed_path(self, abs_path: str) -> str:
        stem, ext = os.path.splitext(str(abs_path))
        allowed = license_formats()
        return abs_path if ext.lower() in allowed else stem + allowed[0]

    def _save_as(self, abs_path: str) -> str:
        target = self.licensed_path(abs_path)
        _nuke().scriptSaveAs(target.replace("\\", "/"), overwrite=1)
        return target

    def _save(self, abs_path: str) -> None:
        _nuke().scriptSave()

    def selection_count(self) -> int:
        return len(_nuke().selectedNodes())

    def _save_selection(self, abs_path: str) -> str:
        target = self.licensed_path(abs_path)
        _nuke().nodeCopy(target.replace("\\", "/"))
        return target

    def open(self, abs_path: str, force: bool = True) -> None:
        nuke = _nuke()
        nuke.scriptClose(ignoreUnsavedChanges=force)
        nuke.scriptOpen(str(abs_path).replace("\\", "/"))

    def is_modified(self) -> bool:
        return bool(_nuke().modified())

    def current_scene(self) -> Optional[str]:
        name = _nuke().root().knob("name").value()
        if not name or name == "Root":
            return None
        return os.path.abspath(name)

    # -- thumbnail ---------------------------------------------------------------------------

    def _viewer_input(self):
        viewer = _nuke().activeViewer()
        if viewer is None:
            return None
        index = viewer.activeInput()
        return viewer.node().input(index if index is not None else 0)

    def _capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
        """Render the active Viewer's input at the current frame through a Write (TM4)."""
        nuke = _nuke()
        if not nuke.GUI:
            return False
        source = self._viewer_input()
        if source is None:
            return False
        was_modified = nuke.modified()
        reformat = nuke.nodes.Reformat()
        write = None
        try:
            reformat["type"].setValue(1)  # to box
            reformat["box_fixed"].setValue(True)
            reformat["box_width"].setValue(width)
            reformat["box_height"].setValue(height)
            reformat["black_outside"].setValue(True)
            reformat.setInput(0, source)

            write = nuke.nodes.Write()
            write.setName(THUMBNAIL_WRITE)
            write.setInput(0, reformat)
            write["file"].setValue(abs_path.replace("\\", "/"))
            write["file_type"].setValue("jpeg")
            write["use_limit"].setValue(True)
            frame = int(nuke.frame())
            write["first"].setValue(frame)
            write["last"].setValue(frame)
            nuke.execute(write, frame, frame)
        finally:
            if write is not None:
                nuke.delete(write)
            nuke.delete(reformat)
            nuke.root().setModified(was_modified)
        return True

    # -- timeline ---------------------------------------------------------------------------------

    def get_ranges(self) -> Optional[FrameRanges]:
        # TM4: Nuke has one project range; it fills both the outer and the inner pair.
        root = _nuke().root()
        first = float(root["first_frame"].value())
        last = float(root["last_frame"].value())
        return FrameRanges(first, first, last, last)

    def set_ranges(self, ranges) -> None:
        if not isinstance(ranges, FrameRanges):
            ranges = FrameRanges.from_list(ranges)
        root = _nuke().root()
        root["first_frame"].setValue(ranges.start)
        root["last_frame"].setValue(ranges.end)

    def get_fps(self) -> Optional[float]:
        return float(_nuke().root()["fps"].value())

    def set_fps(self, fps: float) -> None:
        _nuke().root()["fps"].setValue(fps)

    def get_resolution(self) -> Optional[Tuple[int, int]]:
        fmt = _nuke().root()["format"].value()
        return int(fmt.width()), int(fmt.height())

    def set_resolution(self, width: int, height: int) -> None:
        """Nuke's project format: a ``tik_<w>x<h>`` format, added once, then picked."""
        nuke = _nuke()
        name = "tik_%dx%d" % (int(width), int(height))
        if not any(f.name() == name for f in nuke.formats()):
            nuke.addFormat("%d %d 1.0 %s" % (int(width), int(height), name))
        nuke.root()["format"].setValue(name)

    def get_current_frame(self) -> Optional[float]:
        return float(_nuke().frame())

    def _set_project_context(self, root: str, remap: Mapping[str, str], done: List[str]):
        """TM4's set project: the script's project directory. Other mounts of the projects
        root are mapped by a filename filter, so Read nodes saved on another OS read."""
        nuke = _nuke()
        knob = nuke.root()["project_directory"]
        if str(knob.value() or "").rstrip("/") != root:
            was_modified = nuke.modified()  # a clean script stays clean (no save prompt)
            knob.setValue(root)
            nuke.root().setModified(was_modified)
            done.append("Set the project directory to %s" % root)
        _REMAP.clear()
        _REMAP.update(remap)
        if remap and not _REMAP_FILTER:
            nuke.addFilenameFilter(_remap_filter)
            _REMAP_FILTER.append(_remap_filter)

    def main_window(self):
        """Nuke's ``DockMainWindow`` (TM4), else the application's active window."""
        from tik_bridge import qt

        app = qt.QtWidgets.QApplication.instance()
        if app is None:
            return None
        for widget in app.topLevelWidgets():
            if widget.metaObject().className() == "Foundry::UI::DockMainWindow":
                return widget
        return app.activeWindow()

    # -- input stamps ---------------------------------------------------------------------------

    def _set_locked_string(self, node, name: str, label: str, value: str) -> None:
        nuke = _nuke()
        if node.knob(STAMP_TAB_KNOB) is None:
            node.addKnob(nuke.Tab_Knob(STAMP_TAB_KNOB, "Tik"))
        knob = node.knob(name)
        if knob is None:
            knob = nuke.String_Knob(name, label)
            node.addKnob(knob)
        knob.setEnabled(True)
        knob.setValue(value)
        knob.setEnabled(False)

    def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
        if isinstance(node, str):
            node = _nuke().toNode(node)
        self._set_locked_string(node, STAMP_ID_KNOB, "Publish Version Id", str(publish_version_id))
        self._set_locked_string(node, STAMP_NUMBER_KNOB, "Publish Version Number", str(int(number)))

    def iter_input_stamps(self):
        for node in _nuke().allNodes(recurseGroups=True):
            knob = node.knob(STAMP_ID_KNOB)
            if knob is None:
                continue
            number = 0
            number_knob = node.knob(STAMP_NUMBER_KNOB)
            if number_knob is not None:
                try:
                    number = int(number_knob.value() or 0)
                except (TypeError, ValueError):
                    number = 0
            yield knob.value() or "", number, node.fullName()

    def _node(self, node):
        if isinstance(node, str):
            found = _nuke().toNode(node)
            if found is None:
                raise LookupError("There is no node %s in the script." % node)
            return found
        return node

    def read_input_paths(self) -> List[str]:
        """The files this script's own Read, ReadGeo and Precomp nodes read, as Nuke
        reads them: other mounts mapped by the filename filter, relative paths in the
        project directory (else the script's folder), not in the process's cwd."""
        nuke = _nuke()
        knob = nuke.root().knob("project_directory")
        base = ""
        if knob is not None:
            try:
                base = str(knob.evaluate() or "")
            except Exception:  # a broken TCL expression
                base = str(knob.value() or "")
        if not base:
            scene = self.current_scene()
            base = os.path.dirname(scene) if scene else ""
        paths = []
        for node in nuke.allNodes(recurseGroups=True):
            if node.Class() not in FILE_READERS or node.knob("file") is None:
                continue
            value = node["file"].value()
            if not value:
                continue
            value = _remap_filter(str(value))
            if base and not os.path.isabs(value):
                value = os.path.join(base, value)
            paths.append(os.path.abspath(value))
        return paths

    def write_ingest_info(self, node, info: Mapping[str, Any]) -> None:
        self._set_locked_string(
            self._node(node), STAMP_INGEST_KNOB, "Ingest Info", json.dumps(dict(info))
        )

    def ingest_info(self, node) -> dict:
        knob = self._node(node).knob(STAMP_INGEST_KNOB)
        if knob is None:
            return {}
        try:
            info = json.loads(knob.value() or "{}")
        except (TypeError, ValueError):
            return {}
        return info if isinstance(info, dict) else {}

    def select_nodes(self, nodes) -> None:
        nuke = _nuke()
        for node in nuke.selectedNodes():
            node.setSelected(False)
        for node in nodes:
            self._node(node).setSelected(True)

    def remove_input(self, node) -> None:
        _nuke().delete(self._node(node))

    def replace_input(self, node, abs_path: str) -> bool:
        """Point a Read, ReadGeo or Precomp at ``abs_path`` (its other knobs stay); pasted
        nodes cannot be repathed, nor can a node be pointed at a bundle folder or a range
        (the session brings those in again)."""
        node = self._node(node)
        if node.Class() not in FILE_READERS or node.knob("file") is None:
            return False
        if not repathable(abs_path):
            return False
        node["file"].fromUserText(str(abs_path).replace("\\", "/"))
        return True

    def reload_input(self, node) -> bool:
        """Press a Read, ReadGeo or Precomp's Reload: its file is read again."""
        node = self._node(node)
        if node.Class() not in FILE_READERS or node.knob("reload") is None:
            return False
        node["reload"].execute()
        return True

    # -- ingest (TM4's ingest/source.py and sequence.py) -----------------------------------------

    def paste_script(self, abs_path: str) -> list:
        """Paste a published script's nodes (TM4). Returns the pasted nodes."""
        nuke = _nuke()
        for node in nuke.selectedNodes():
            node.setSelected(False)
        nuke.nodePaste(str(abs_path).replace("\\", "/"))
        return list(nuke.selectedNodes())

    def precomp_script(self, abs_path: str):
        """A Precomp node reading a published script: Nuke's reference."""
        return _nuke().nodes.Precomp(file=str(abs_path).replace("\\", "/"))

    def read_geo(self, abs_path: str):
        node = _nuke().nodes.ReadGeo2()
        node["file"].fromUserText(str(abs_path).replace("\\", "/"))
        return node

    def read_images(self, abs_path: str):
        node = _nuke().nodes.Read()
        node["file"].fromUserText(str(abs_path).replace("\\", "/"))
        return node

    def ingest(self, abs_path: str, publish_version_id: str, number: int, mode: str = "reference"):
        """Bring a published file in and stamp what loads it. Returns node names.

        A script is a Precomp (``mode="reference"``) or pasted (``"import"``, as
        TM4); pasted nodes that already carry a stamp keep it (they load an
        upstream publish version). Geometry is a ReadGeo; anything else is a Read.
        """
        if mode not in ("reference", "import"):
            raise ValueError("mode must be 'reference' or 'import', not %r" % mode)
        ext = os.path.splitext(str(abs_path))[1].lower()
        if ext in SCRIPT_EXTENSIONS:
            if mode == "reference":
                nodes = [self.precomp_script(abs_path)]
            else:
                nodes = [n for n in self.paste_script(abs_path) if n.knob(STAMP_ID_KNOB) is None]
        elif ext in GEO_EXTENSIONS:
            nodes = [self.read_geo(abs_path)]
        else:
            nodes = [self.read_images(abs_path)]
        for node in nodes:
            self.write_input_stamp(node, publish_version_id, number)
        return [node.fullName() for node in nodes]
