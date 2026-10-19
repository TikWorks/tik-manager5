"""ZBrush (new in TM5, TM5-98), through ``zbrush.commands`` (ZBrush 2026 or newer).

ZBrush's Python drives its interface the way ZScript does: a file dialog is answered in
advance with ``set_next_filename`` and the button is pressed (``File:Save As``,
``File:Open``, ``Tool:Load Tool``, ``Tool:Import``, ``Tool:Export``). Every call goes
through :func:`command`, so a renamed function is fixed in one place.

The scene is the project (``.zpr``); a work may also be a single tool (``.ztl``). ZBrush
cannot say whether the project changed since it was saved, so :meth:`is_modified` says
yes whenever a project is open, except right after Tik Manager saved or opened it and
before the artist had ZBrush back (:func:`mark_dirty`, at the end of a Hub Sync or a
menu button). A publish from the hub then saves a new work version first, so nothing
sculpted since the last save is left out, but no second one for the same request.

ZBrush keeps no metadata Tik Manager can write, so the input stamps of a project live in
``<project>.zpr.tik.json`` beside it, written with every save and read on open.

Ingest brings a published tool (``.ztl``) in with Load Tool, and a mesh (OBJ, FBX, GoZ)
as a new tool: the PolyMesh3D star is picked first so the import makes a tool of its own
instead of replacing the open one's mesh. Each is stamped by its tool name.

Python 3.9 syntax: this runs inside ZBrush. ``zbrush`` is imported inside functions, so
the module imports anywhere.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from typing import Any, Callable, Dict, List, Mapping, Optional

from tik_bridge.handlers.base import DccHandler
from tik_bridge.native_window import process_main_window

__all__ = [
    "MESH_EXTENSIONS",
    "STAMPS_SUFFIX",
    "ZBrushHandler",
    "command",
    "mark_dirty",
    "on_main_thread",
    "stamps_path",
]

#: What ingest brings in as a new tool.
MESH_EXTENSIONS = (".obj", ".fbx", ".goz", ".ma", ".stl")
#: The input stamps file beside a project.
STAMPS_SUFFIX = ".tik.json"
_VERSION = re.compile(r"zbrush[ _]?(\d{4}(?:\.\d+)*)", re.IGNORECASE)

#: The open project and its stamps, shared by every handler instance (the hub attachment
#: makes a new one per request).
_STATE: Dict[str, Any] = {"scene": None, "stamps": [], "clean": False}


def mark_dirty() -> None:
    """The artist has ZBrush again: the open project may change from now on."""
    _STATE["clean"] = False


#: How a press that needs ZBrush's main thread gets there (``zbrush_setup.launch``).
_MAIN: Dict[str, Optional[Callable[[Callable[[], Any]], Any]]] = {"run": None}


def on_main_thread(run: Optional[Callable[[Callable[[], Any]], Any]]) -> None:
    """Set how :meth:`ZBrushHandler.export_mesh` runs its press on ZBrush's main thread."""
    _MAIN["run"] = run


def _on_main(fn: Callable[[], Any]) -> Any:
    run = _MAIN["run"]
    return run(fn) if run is not None else fn()


def command(name: str, *args, **kwargs):
    """Call ``zbrush.commands.<name>``."""
    from zbrush import commands

    return getattr(commands, name)(*args, **kwargs)


def stamps_path(scene: str) -> str:
    return scene + STAMPS_SUFFIX


def _press_with_file(button: str, path: str) -> None:
    command("set_next_filename", path.replace("\\", "/"))
    command("press", button)


def _edit_mode() -> bool:
    """Edit mode on: ZBrush's Alembic and FBX export writes nothing without it ("No Mesh
    in Edit mode"). ``get_status`` says True when it is off, so read the button's value.
    False when it stays off: no tool is drawn on the canvas, and Edit is disabled."""
    try:
        if not command("get", "Transform:Edit"):
            command("press", "Transform:Edit")
            return bool(command("get", "Transform:Edit"))
    except (AttributeError, RuntimeError, ValueError):
        pass  # an older ZBrush without ``get``: export as it stands
    return True


#: What ZBrush says when a tool is loaded but not drawn.
NOT_DRAWN = (
    "Draw the tool on the canvas first: ZBrush exports %s only in Edit mode, and Edit is "
    "off until the tool is drawn."
)


class ZBrushHandler(DccHandler):
    """The open ZBrush project."""

    name = "zbrush"
    formats = [".zpr", ".ztl"]
    #: What it does (TM5-155; tests/bridge/test_capabilities.py keeps it true).
    CAPABILITIES = frozenset({"ingest"})

    # -- identity and the project ----------------------------------------------------------

    def get_dcc_version(self) -> str:
        """From ZBrush's own path (``Maxon ZBrush 2025``): its Python names no version."""
        found = _VERSION.search(sys.executable or "")
        return found.group(1) if found else ""

    def main_window(self):
        """ZBrush has no Qt window; on Windows its own main window, so the hub and its
        dialogs are owned by ZBrush and stay in front of it."""
        return process_main_window("zbrush")

    def current_scene(self) -> Optional[str]:
        return _STATE["scene"]

    def is_modified(self) -> bool:
        """ZBrush cannot tell: an open project counts as changed unless Tik Manager has
        just saved or opened it."""
        return _STATE["scene"] is not None and not _STATE["clean"]

    def _remember(self, path: str) -> None:
        _STATE["scene"] = os.path.normpath(path)
        _STATE["clean"] = True
        self._write_stamps()

    def _save_as(self, abs_path: str) -> str:
        ext = os.path.splitext(abs_path)[1].lower()
        _press_with_file("Tool:Save As" if ext == ".ztl" else "File:Save As", abs_path)
        if not os.path.isfile(abs_path):
            raise RuntimeError("ZBrush did not write %s" % abs_path)
        self._remember(abs_path)
        return abs_path

    def _save(self, abs_path: str) -> None:
        self._save_as(abs_path)

    def save_copy(self, abs_path: str) -> str:
        """The Source extract: the saved project file, copied."""
        scene = self.current_scene()
        if not scene or not os.path.isfile(scene):
            raise RuntimeError("The project has not been saved yet.")
        shutil.copyfile(scene, abs_path)
        return abs_path

    def save_tool(self, abs_path: str) -> str:
        """The Tool extract: the current tool and its subtools as a ``.ztl``."""
        _press_with_file("Tool:Save As", abs_path)
        return self._written(abs_path)

    def export_mesh(self, abs_path: str) -> str:
        """The OBJ, Alembic and FBX extracts: the current subtool, exported by ZBrush (the
        extension picks the format); Alembic and FBX through its options window
        (:mod:`tik_bridge.handlers.zbrush_options`). The press runs on ZBrush's main
        thread: pressed from the sidecar's thread, ZBrush starts no options window and
        never writes the file once it is answered."""
        from tik_bridge.handlers import zbrush_options

        ext = os.path.splitext(abs_path)[1].lower()

        def on_main() -> None:
            if not _edit_mode() and ext in zbrush_options.FORMATS:
                raise RuntimeError(NOT_DRAWN % ext[1:].upper())
            _press_with_file("Tool:Export", abs_path)

        def press() -> None:
            _on_main(on_main)

        zbrush_options.export(abs_path, press)
        return self._written(abs_path)

    @staticmethod
    def _written(abs_path: str) -> str:
        if not os.path.isfile(abs_path):
            raise RuntimeError("ZBrush did not write %s" % os.path.basename(abs_path))
        return abs_path

    def open(self, path, force: bool = True) -> None:
        """Open a project (or load a tool). ZBrush drops the open project's changes."""
        target = os.fspath(path)
        ext = os.path.splitext(target)[1].lower()
        _press_with_file("Tool:Load Tool" if ext == ".ztl" else "File:Open", target)
        _STATE["scene"] = os.path.normpath(target)
        _STATE["stamps"] = self._read_stamps(target)
        _STATE["clean"] = True

    # -- inputs -------------------------------------------------------------------------------

    @staticmethod
    def _read_stamps(scene: str) -> List[Dict[str, Any]]:
        try:
            with open(stamps_path(scene), encoding="utf-8") as handle:
                found = json.load(handle)
        except (OSError, ValueError):
            return []
        return [s for s in found if isinstance(s, dict)] if isinstance(found, list) else []

    def _write_stamps(self) -> None:
        scene = _STATE["scene"]
        if not scene:
            return
        path = stamps_path(scene)
        if not _STATE["stamps"]:
            if os.path.isfile(path):
                os.remove(path)
            return
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(_STATE["stamps"], handle, indent=1, sort_keys=True)

    def _find(self, tool: str) -> Dict[str, Any]:
        for stamp in _STATE["stamps"]:
            if stamp.get("tool") == tool:
                return stamp
        stamp = {"tool": str(tool)}
        _STATE["stamps"].append(stamp)
        return stamp

    def iter_input_stamps(self):
        for stamp in list(_STATE["stamps"]):
            if not stamp.get("id"):
                continue
            try:
                number = int(stamp.get("number") or 0)
            except (TypeError, ValueError):
                number = 0
            yield str(stamp["id"]), number, str(stamp.get("tool") or "")

    def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
        self._find(node).update(id=str(publish_version_id), number=int(number))

    def write_ingest_info(self, node, info: Mapping[str, Any]) -> None:
        self._find(node)["ingest"] = dict(info)

    def ingest_info(self, node) -> dict:
        found = [s for s in _STATE["stamps"] if s.get("tool") == node]
        info = found[0].get("ingest") if found else None
        return dict(info) if isinstance(info, dict) else {}

    def read_input_paths(self) -> List[str]:
        return [str(s["path"]) for s in _STATE["stamps"] if s.get("path")]

    def remove_input(self, node) -> None:
        """Forget the stamp; the tool stays in ZBrush's Tool palette for the artist to
        delete (ZBrush's Python cannot delete a tool)."""
        _STATE["stamps"] = [s for s in _STATE["stamps"] if s.get("tool") != node]

    def ingest(self, abs_path: str, publish_version_id: str, number: int, mode: str = "import"):
        """Bring a published tool or mesh in as a new tool and stamp it."""
        if mode != "import":
            raise ValueError("ZBrush only imports, not %r" % mode)
        path = os.fspath(abs_path)
        ext = os.path.splitext(path)[1].lower()
        if ext == ".ztl":
            _press_with_file("Tool:Load Tool", path)
        elif ext in MESH_EXTENSIONS:
            command("press", "Tool:PolyMesh3D")
            _press_with_file("Tool:Import", path)
        else:
            raise ValueError("ZBrush cannot ingest %s files" % ext)
        tool = os.path.splitext(os.path.basename(path))[0]
        self.write_input_stamp(tool, publish_version_id, number)
        self._find(tool)["path"] = path
        return tool
