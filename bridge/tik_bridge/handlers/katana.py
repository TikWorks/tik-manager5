"""Katana (TM4's ``dcc/katana/main.py``), through ``KatanaFile`` and ``NodegraphAPI``.

Saves the project as ``.katana``, reads and sets the four timeline ranges, writes a copy
for the Source extract (the open project keeps its name) and thumbnails the main window
(TM4 grabbed the whole screen after hiding its own windows).

Ingest goes further than TM4, which created nodes once and forgot them:

- Alembic goes into an Importomatic (TM4's ``importomatic_tik_manager``), one group per
  asset with an ``Alembic_In`` inside;
- USD comes in through a ``UsdIn`` node;
- a published ``.katana`` is imported into a group named after it.

Each node is stamped (a ``tik_input`` parameter on it, saved with the project), so the
scene inventory lists it and updates an Alembic or USD node to a newer publish in place.

Python 3.9 syntax: this runs inside Katana. ``Katana`` is imported inside methods, so
the module imports anywhere.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Mapping, Optional

from tik_bridge.handlers.base import DccHandler, FrameRanges

__all__ = [
    "ABC_EXTENSIONS",
    "IMPORTOMATIC",
    "KatanaHandler",
    "STAMP_PARAM",
    "USD_EXTENSIONS",
]

ABC_EXTENSIONS = (".abc",)
USD_EXTENSIONS = (".usd", ".usda", ".usdc", ".usdz")
#: The Importomatic TM4 named, reused so TM4 scenes keep one.
IMPORTOMATIC = "importomatic_tik_manager"
STAMP_PARAM = "tik_input"
#: Node type -> the parameter holding its file.
FILE_PARAMS = {"Alembic_In": "abcAsset", "UsdIn": "fileName"}


def _katana():
    import Katana

    return Katana


def _api():
    from Katana import NodegraphAPI

    return NodegraphAPI


def _file():
    from Katana import KatanaFile

    return KatanaFile


def _qt():
    """``(QtCore, QtGui, QtWidgets)`` of the Qt Katana runs: PyQt, else PySide."""
    try:
        try:
            from PyQt6 import QtCore, QtGui, QtWidgets
        except ImportError:
            from PyQt5 import QtCore, QtGui, QtWidgets
    except ImportError:
        from tik_bridge import qt

        qt.require()
        return qt.QtCore, qt.QtGui, qt.QtWidgets
    return QtCore, QtGui, QtWidgets


def _enum(QtCore, scope: str, member: str):  # noqa: N803 - Qt's module name
    group = getattr(QtCore.Qt, scope, None)
    return getattr(group, member) if group is not None else getattr(QtCore.Qt, member)


class KatanaHandler(DccHandler):
    """The open Katana project."""

    name = "katana"
    formats = [".katana"]
    #: What it does (TM5-155; tests/bridge/test_capabilities.py keeps it true).
    CAPABILITIES = frozenset({"save_selection", "thumbnail", "ingest", "ranges"})
    thumbnails_enabled = True

    # -- identity and the project -----------------------------------------------------------

    def get_dcc_version(self) -> str:
        return ".".join(str(part) for part in _katana().version)

    def current_scene(self) -> Optional[str]:
        path = str(_api().GetProjectFile() or "")
        # A new project reports just the extension.
        if not path or os.path.basename(path) == ".katana":
            return None
        return os.path.normpath(path)

    def is_modified(self) -> bool:
        return bool(_file().IsFileDirty())

    def _save_as(self, abs_path: str) -> str:
        _file().Save(abs_path)
        return abs_path

    def _save(self, abs_path: str) -> None:
        _file().Save(abs_path)

    def selection_count(self) -> int:
        return len(_api().GetAllSelectedNodes())

    def _save_selection(self, abs_path: str) -> str:
        _file().Export(abs_path, _api().GetAllSelectedNodes())
        return abs_path

    def save_copy(self, abs_path: str) -> str:
        """The Source extract: the node graph written to ``abs_path``; the open project
        keeps its name and its unsaved state."""
        api = _api()
        api.WriteKatanaFile(abs_path, api.BuildNodegraphXmlIO(opaqueParams={}))
        return abs_path

    def open(self, path, force: bool = True) -> None:
        """Load a project. Unsaved changes are dropped with ``force``; without it they
        stop the open (TM4 dropped them either way)."""
        if not force and self.is_modified():
            raise RuntimeError("The open project has unsaved changes.")
        _file().Load(os.fspath(path))

    def main_window(self):
        """Katana's main window: the parent of its Layouts menu (TM4's)."""
        _core, _gui, widgets = _qt()
        app = widgets.QApplication.instance()
        for widget in app.topLevelWidgets() if app is not None else []:
            if type(widget).__name__ == "LayoutsMenu":
                return widget.parent()
        return None

    def _capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
        """The main window, fitted into ``width`` x ``height`` and centred."""
        core, gui, _widgets = _qt()
        window = self.main_window()
        if window is None:
            return False
        grab = window.grab().scaled(
            width,
            height,
            _enum(core, "AspectRatioMode", "KeepAspectRatio"),
            _enum(core, "TransformationMode", "SmoothTransformation"),
        )
        image = gui.QPixmap(width, height)
        image.fill(gui.QColor(0, 0, 0))
        painter = gui.QPainter(image)
        painter.drawPixmap((width - grab.width()) // 2, (height - grab.height()) // 2, grab)
        painter.end()
        return bool(image.save(abs_path, "JPG", 90))

    # -- frames ---------------------------------------------------------------------------------

    def get_ranges(self) -> FrameRanges:
        api = _api()
        return FrameRanges(
            float(api.GetInTime()),
            float(api.GetWorkingInTime()),
            float(api.GetWorkingOutTime()),
            float(api.GetOutTime()),
        )

    def set_ranges(self, ranges) -> None:
        values = ranges.to_list() if hasattr(ranges, "to_list") else list(ranges)
        api = _api()
        api.SetInTime(values[0])
        api.SetWorkingInTime(values[1])
        api.SetWorkingOutTime(values[2])
        api.SetOutTime(values[3])

    def get_current_frame(self) -> float:
        return float(_api().GetCurrentTime())

    # -- inputs ------------------------------------------------------------------------------

    def _stamp(self, node) -> Dict[str, Any]:
        param = node.getParameter(STAMP_PARAM)
        if param is None:
            return {}
        try:
            stamp = json.loads(str(param.getValue(0)))
        except ValueError:
            return {}
        return stamp if isinstance(stamp, dict) else {}

    def _set_stamp(self, node, stamp: Mapping[str, Any]) -> None:
        text = json.dumps(dict(stamp), sort_keys=True)
        param = node.getParameter(STAMP_PARAM)
        if param is None:
            node.getParameters().createChildString(STAMP_PARAM, text)
        else:
            param.setValue(text, 0)

    def stamped_nodes(self) -> List[Any]:
        return [n for n in _api().GetAllNodes() if self._stamp(n).get("id")]

    def iter_input_stamps(self):
        for node in self.stamped_nodes():
            stamp = self._stamp(node)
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

    def file_nodes(self) -> List[Any]:
        """Every Alembic_In and UsdIn node."""
        return [n for n in _api().GetAllNodes() if n.getType() in FILE_PARAMS]

    def node_path(self, node) -> str:
        param = node.getParameter(FILE_PARAMS.get(node.getType(), ""))
        return str(param.getValue(0)) if param is not None else ""

    def read_input_paths(self) -> List[str]:
        """The files the Alembic and USD nodes read."""
        return [os.path.normpath(p) for p in map(self.node_path, self.file_nodes()) if p]

    def node_label(self, node) -> str:
        return str(node.getName())

    def select_nodes(self, nodes) -> None:
        api = _api()
        api.ClearSelection()
        for node in nodes:
            api.SetNodeSelected(node, True)

    def remove_input(self, node) -> None:
        """Delete the node; an Importomatic asset's whole group goes with it."""
        parent = node.getParent()
        root = _api().GetRootNode()
        if node.getType() == "Alembic_In" and parent is not None and parent is not root:
            parent.delete()
        else:
            node.delete()

    def replace_input(self, node, abs_path: str) -> bool:
        """Point an Alembic or USD node at ``abs_path``; an imported ``.katana`` is not
        repointed (it is imported again)."""
        param = node.getParameter(FILE_PARAMS.get(node.getType(), ""))
        if param is None:
            return False
        param.setValue(os.fspath(abs_path).replace("\\", "/"), 0)
        return True

    def _importomatic(self):
        api = _api()
        node = api.GetNode(IMPORTOMATIC)
        if node is None:
            node = api.CreateNode("Importomatic", api.GetRootNode())
            node.setName(IMPORTOMATIC)
        return node

    def _alembic(self, path: str):
        """TM4's Importomatic asset: a Group holding an Alembic_In."""
        api = _api()
        name = os.path.splitext(os.path.basename(path))[0]
        group = api.CreateNode("Group", api.GetRootNode())
        group.setName(name)
        group.setType("Alembic")
        group.addOutputPort("out")
        group.getParameters().createChildGroup("assetInfo")
        reader = api.CreateNode("Alembic_In", group)
        reader.setName(name + "_in")  # node names are unique: the group has ``name``
        reader.getParameter("abcAsset").setValue(path, 0)
        reader.getOutputPort("out").connect(group.getReturnPort("out"))
        self._importomatic().insertNodeIntoOutputMerge(group, "default")
        return reader

    def _usd(self, path: str):
        api = _api()
        node = api.CreateNode("UsdIn", api.GetRootNode())
        node.setName(os.path.splitext(os.path.basename(path))[0])
        node.getParameter("fileName").setValue(path, 0)
        return node

    def _katana_file(self, path: str):
        """Import a ``.katana`` into a group named after it."""
        api = _api()
        group = api.CreateNode("Group", api.GetRootNode())
        group.setName(os.path.splitext(os.path.basename(path))[0])
        for node in _file().Import(path) or []:
            node.setParent(group)
        return group

    def ingest(self, abs_path: str, publish_version_id: str, number: int, mode: str = "import"):
        """Bring a published Alembic, USD or Katana file in and stamp its node."""
        if mode not in ("reference", "import"):
            raise ValueError("mode must be 'reference' or 'import', not %r" % mode)
        path = os.fspath(abs_path).replace("\\", "/")
        ext = os.path.splitext(path)[1].lower()
        if ext in ABC_EXTENSIONS:
            node = self._alembic(path)
        elif ext in USD_EXTENSIONS:
            node = self._usd(path)
        elif ext == ".katana":
            node = self._katana_file(path)
        else:
            raise ValueError("Katana cannot ingest %s files" % ext)
        self.write_input_stamp(node, publish_version_id, number)
        return node
