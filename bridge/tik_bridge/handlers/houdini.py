"""Houdini handler, ported from TM4's ``dcc/houdini/main.py``, ``utils.py`` and ``ingest/``.

``hou`` is imported inside each method, so this module imports outside Houdini
(tests inject a fake ``hou``).

File formats follow the license, as TM4's ``resolve_extension``: Apprentice and
Education save ``.hipnc``, Indie saves ``.hiplc`` (or ``.hipnc``), Commercial
saves any of the three. ``formats`` lists the license's preferred format
first, and ``save_as`` rewrites a requested extension the license cannot write
to the one it can, returning the path actually written (the engine records it).

Input stamps are two locked spare string parameters, ``tik_publish_version_id`` and
``tik_publish_version_number``, on the node that loads the publish: the Alembic or File
SOP, the LOP ``reference``/``sublayer`` node, or the top nodes a merged ``.hip``
brought in. Houdini has no references, so a merged scene's own stamped loaders
are real inputs of this scene too and are reported; only nodes inside locked
HDAs are skipped (those belong to the asset definition).

Python 3.9 syntax: this file runs inside Houdini.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from typing import Any, List, Mapping, Optional, Tuple

from tik_bridge.handlers.base import DccHandler, FrameRanges, repathable

__all__ = [
    "HoudiniHandler",
    "HIP_FORMATS",
    "STAMP_ID_PARM",
    "STAMP_NUMBER_PARM",
    "license_formats",
]

HIP_FORMATS = [".hip", ".hiplc", ".hipnc"]

#: Spare parameter names of an input stamp.
STAMP_ID_PARM = "tik_publish_version_id"
STAMP_NUMBER_PARM = "tik_publish_version_number"
#: Spare parameter noting how a stamped node came in (JSON: role, mode, ingestor).
STAMP_INGEST_PARM = "tik_ingest_info"

#: Node type -> the parameter holding the file it reads (what update repaths).
FILE_PARMS = {
    "alembic": "fileName",
    "file": "file",
    "reference": "filepath1",
    "sublayer": "filepath1",
}

#: Network roots a merged ``.hip`` can add nodes to.
MERGE_ROOTS = ("/obj", "/stage", "/out", "/mat", "/ch", "/shop", "/img", "/tasks")

ALEMBIC_EXTENSIONS = (".abc",)
USD_EXTENSIONS = (".usd", ".usda", ".usdc", ".usdz", ".usdnc", ".usdlc")
#: Loaded with a File SOP (TM4's STL ingest, generalised).
FILE_SOP_EXTENSIONS = (
    ".bgeo",
    ".bgeo.sc",
    ".bgeo.gz",
    ".geo",
    ".obj",
    ".stl",
    ".ply",
    ".vdb",
)


def _hou():
    import hou

    return hou


#: Run by ``hython`` for Export Selection as Work: Houdini holds one scene, so the selected
#: items go through a file into a fresh ``hython`` that builds the new ``.hip``.
SELECTION_SCRIPT = """
import json, sys
import hou
spec = json.load(open(sys.argv[1]))
for path, type_name in spec["chain"]:
    if hou.node(path) is None:
        parent, name = path.rsplit("/", 1)
        hou.node(parent or "/").createNode(type_name, name)
hou.node(spec["parent"]).loadItemsFromFile(spec["items"])
hou.setFps(spec["fps"])
hou.playbar.setFrameRange(*spec["frame_range"])
hou.playbar.setPlaybackRange(*spec["playback_range"])
hou.hipFile.save(file_name=spec["target"])
"""


def license_formats() -> List[str]:
    """Extensions the running Houdini license can save, preferred first."""
    hou = _hou()
    category = hou.licenseCategory()
    kinds = hou.licenseCategoryType
    non_commercial = [getattr(kinds, n, None) for n in ("Apprentice", "ApprenticeHD", "Education")]
    if hou.isApprentice() or category in [k for k in non_commercial if k is not None]:
        return [".hipnc"]
    if category == getattr(kinds, "Indie", object()):
        return [".hiplc", ".hipnc"]
    return list(HIP_FORMATS)


def _split_ext(path: str):
    lower = str(path).lower()
    for ext in (".bgeo.sc", ".bgeo.gz"):
        if lower.endswith(ext):
            return str(path)[: -len(ext)], ext
    stem, ext = os.path.splitext(str(path))
    return stem, ext.lower()


def node_name_for(path: str) -> str:
    """A valid Houdini node name from a file name."""
    stem = os.path.basename(_split_ext(path)[0])
    name = re.sub(r"[^A-Za-z0-9_]", "_", stem) or "tik_input"
    return "_" + name if name[0].isdigit() else name


def set_job(project_root: Optional[str]) -> bool:
    """Point ``$JOB`` at ``project_root`` (TM4's set project), so file parameters written as
    ``$JOB/...`` resolve on every machine and OS. False when there is no root."""
    if not project_root:
        return False
    root = str(project_root).replace("\\", "/").rstrip("/")
    _hou().putenv("JOB", root)
    os.environ["JOB"] = root
    return True


def job_relative(path: str) -> str:
    """``$JOB/...`` when ``path`` sits under ``$JOB``, as TM4's ingests; else the path."""
    path = str(path).replace("\\", "/")
    job = _hou().getenv("JOB")
    if job:
        job = job.replace("\\", "/").rstrip("/")
        if os.path.normcase(path).startswith(os.path.normcase(job + "/")):
            return "$JOB" + path[len(job) :]
    return path


def pair(vector) -> Tuple[float, float]:
    """The two values of a ``hou.Vector2`` (the playbar's ranges), which takes no slice."""
    return float(vector[0]), float(vector[1])


def _batch_state(hou) -> str:
    """What hython can tell a change by (its ``hasUnsavedChanges`` is always true): the
    frame range and fps, and every node outside locked assets with its type, inputs and
    the raw values (or keys) of its parameters."""
    parts = []  # type: List[Any]
    for read in (lambda: pair(hou.playbar.frameRange()), hou.fps):
        try:
            parts.append(read())
        except Exception:
            parts.append(None)
    for node in hou.node("/").allSubChildren(recurse_in_locked_nodes=False):
        item = [node.path(), node.type().name()]
        inputs, parms = getattr(node, "inputs", None), getattr(node, "parms", None)
        if callable(inputs):
            item.append(tuple(n.path() if n is not None else None for n in inputs()))
        for parm in parms() if callable(parms) else ():
            keys = parm.keyframes() if hasattr(parm, "keyframes") else ()
            if keys:
                value = tuple((k.frame(), _key_value(k)) for k in keys)  # type: Any
            else:
                value = parm.unexpandedString() if _is_string(parm) else parm.eval()
            item.append((parm.name(), value))
        parts.append(tuple(item))
    return repr(parts)


def _is_string(parm) -> bool:
    try:
        parm.unexpandedString()
        return True
    except Exception:  # hou.OperationFailed: not a string parameter
        return False


def _key_value(key) -> Any:
    for read in ("value", "expression"):
        try:
            return getattr(key, read)()
        except Exception:
            continue
    return None


class HoudiniHandler(DccHandler):
    name = "houdini"
    thumbnails_enabled = True

    #: What it does (TM5-155; tests/bridge/test_capabilities.py keeps it true).
    CAPABILITIES = frozenset({"save_selection", "thumbnail", "ingest", "fps", "ranges", "project"})

    @property
    def formats(self) -> List[str]:  # type: ignore[override]
        try:
            preferred = license_formats()
        except ImportError:  # outside Houdini: every format, commercial order
            return list(HIP_FORMATS)
        return preferred + [f for f in HIP_FORMATS if f not in preferred]

    def get_dcc_version(self) -> str:
        return ".".join(str(v) for v in _hou().applicationVersion()[:2])

    # -- save / open -------------------------------------------------------------------

    def licensed_path(self, abs_path: str) -> str:
        """``abs_path`` with an extension the license can write (TM4's ``resolve_extension``)."""
        stem, ext = os.path.splitext(str(abs_path))
        allowed = license_formats()
        return abs_path if ext.lower() in allowed else stem + allowed[0]

    #: hython only: (file, state) when this handler last saved or opened the scene.
    _saved_state = None  # type: Optional[tuple]

    def _mark_saved(self) -> None:
        hou = _hou()
        if not hou.isUIAvailable():
            self._saved_state = (hou.hipFile.path(), _batch_state(hou))

    def _save_as(self, abs_path: str) -> str:
        target = self.licensed_path(abs_path)
        _hou().hipFile.save(file_name=target)
        self._mark_saved()
        return target

    def _save(self, abs_path: str) -> None:
        _hou().hipFile.save()
        self._mark_saved()

    def selection_count(self) -> int:
        return len(_hou().selectedItems())

    def _save_selection(self, abs_path: str) -> str:
        """Save the selected items (nodes, network boxes, sticky notes of one network) to
        a ``.hip`` of their own through ``hython``; the open scene is untouched."""
        hou = _hou()
        items = list(hou.selectedItems())
        parents = {item.parent().path() for item in items}
        if len(parents) != 1:
            raise RuntimeError("Select items in one network to export them as a work.")
        parent = items[0].parent()
        chain = []
        node = parent
        while node is not None and node.path() not in MERGE_ROOTS and node.path() != "/":
            chain.append((node.path(), node.type().name()))
            node = node.parent()
        target = self.licensed_path(abs_path)
        folder = tempfile.mkdtemp(prefix="tik_selection_")
        items_file = os.path.join(folder, "items.cpio")
        parent.saveItemsToFile(items, items_file)
        spec = {
            "chain": list(reversed(chain)),
            "parent": parent.path(),
            "items": items_file,
            "fps": hou.fps(),
            "frame_range": list(hou.playbar.frameRange()),
            "playback_range": list(hou.playbar.playbackRange()),
            "target": target.replace("\\", "/"),
        }
        spec_file = os.path.join(folder, "spec.json")
        script = os.path.join(folder, "export_selection.py")
        with open(spec_file, "w") as handle:
            json.dump(spec, handle)
        with open(script, "w") as handle:
            handle.write(SELECTION_SCRIPT)
        try:
            self._run_hython([self.hython(), script, spec_file])
        finally:
            for name in ("items.cpio", "spec.json", "export_selection.py"):
                try:
                    os.remove(os.path.join(folder, name))
                except OSError:
                    pass
            try:
                os.rmdir(folder)
            except OSError:
                pass
        if not os.path.isfile(target):
            raise RuntimeError("hython did not write %s" % target)
        return target

    def hython(self) -> str:
        """This Houdini's ``hython``."""
        hfs = _hou().getenv("HFS") or os.environ.get("HFS", "")
        exe = "hython.exe" if sys.platform == "win32" else "hython"
        return os.path.join(hfs, "bin", exe)

    def _run_hython(self, args: List[str]) -> None:
        flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        done = subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            creationflags=flags,
        )
        if done.returncode != 0:
            tail = (done.stderr or done.stdout or "").strip().splitlines()[-3:]
            raise RuntimeError("hython could not save the selection: %s" % " ".join(tail))

    def open(self, abs_path: str, force: bool = True) -> None:
        _hou().hipFile.load(str(abs_path), suppress_save_prompt=force, ignore_load_warnings=False)
        self._mark_saved()

    def is_modified(self) -> bool:
        """``hipFile.hasUnsavedChanges()``, except in hython (headless publish), where it
        is true even right after a save: there the scene is compared with what it was when
        this handler last saved or opened it. A scene it did not open counts as changed."""
        hou = _hou()
        if hou.isUIAvailable():
            return bool(hou.hipFile.hasUnsavedChanges())
        saved = self._saved_state
        if saved is None or saved[0] != hou.hipFile.path():
            return True
        return _batch_state(hou) != saved[1]

    def current_scene(self) -> Optional[str]:
        hip = _hou().hipFile
        path = hip.path()
        # TM4: an untitled scene is ``untitled.hip`` in the working folder.
        if not path or hip.isNewFile() or os.path.splitext(os.path.basename(path))[0] == "untitled":
            return None
        return os.path.abspath(path)

    # -- thumbnail --------------------------------------------------------------------------

    def _capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
        """Flipbook the current frame of the Scene Viewer to a file, as TM4."""
        hou = _hou()
        if not hou.isUIAvailable():
            return False  # hython: no viewport
        viewer = hou.ui.curDesktop().paneTabOfType(hou.paneTabType.SceneViewer)
        if viewer is None:
            return False
        frame = hou.frame()
        options = viewer.flipbookSettings().stash()
        options.frameRange((frame, frame))
        options.outputToMPlay(False)
        options.output(abs_path.replace("\\", "/"))
        options.useResolution(True)
        options.resolution((width, height))
        viewer.flipbook(viewer.curViewport(), options)
        return True

    # -- timeline ------------------------------------------------------------------------------

    def get_ranges(self) -> Optional[FrameRanges]:
        playbar = _hou().playbar
        start, end = pair(playbar.frameRange())
        lo, hi = pair(playbar.playbackRange())
        return FrameRanges(start, lo, hi, end)

    def set_ranges(self, ranges) -> None:
        if not isinstance(ranges, FrameRanges):
            ranges = FrameRanges.from_list(ranges)
        playbar = _hou().playbar
        playbar.setFrameRange(ranges.start, ranges.end)
        playbar.setPlaybackRange(ranges.min, ranges.max)

    def get_fps(self) -> Optional[float]:
        return float(_hou().fps())

    def set_fps(self, fps: float) -> None:
        # TM4: changing the fps rescales the playbar; put the frame ranges back.
        ranges = self.get_ranges()
        _hou().setFps(fps)
        if ranges is not None:
            self.set_ranges(ranges)

    def get_current_frame(self) -> Optional[float]:
        return float(_hou().frame())

    def _set_project_context(self, root: str, remap: Mapping[str, str], done: List[str]):
        """TM4's set project: ``$JOB``. Other mounts of the projects root go into
        ``HOUDINI_PATHMAP``, which Houdini applies to the paths it opens."""
        hou = _hou()
        if str(hou.getenv("JOB") or "").replace("\\", "/").rstrip("/") != root:
            hou.putenv("JOB", root)
            done.append("Set $JOB to %s" % root)
        if remap:
            try:
                pathmap = json.loads(hou.getenv("HOUDINI_PATHMAP") or "{}")
            except ValueError:
                pathmap = {}
            merged = dict(pathmap if isinstance(pathmap, dict) else {}, **remap)
            if merged != pathmap:
                hou.putenv("HOUDINI_PATHMAP", json.dumps(merged, sort_keys=True))

    def main_window(self):
        return _hou().qt.mainWindow()

    # -- input stamps -----------------------------------------------------------------------------

    def _set_locked_string(self, node, name: str, label: str, value: str) -> None:
        hou = _hou()
        if node.parm(name) is None:
            template = hou.StringParmTemplate(name, label, 1)
            group = node.parmTemplateGroup()
            group.append(template)
            node.setParmTemplateGroup(group)
        parm = node.parm(name)
        try:
            if parm.unexpandedString() == value:
                return  # unchanged: no needless dirty scene
        except Exception:  # not a string parameter (hou.OperationFailed)
            pass
        parm.lock(False)
        parm.set(value)
        parm.lock(True)

    def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
        if isinstance(node, str):
            node = _hou().node(node)
        self._set_locked_string(
            node, STAMP_ID_PARM, "Tik Publish Version Id", str(publish_version_id)
        )
        self._set_locked_string(
            node, STAMP_NUMBER_PARM, "Tik Publish Version Number", str(int(number))
        )

    def iter_input_stamps(self):
        root = _hou().node("/")
        for node in root.allSubChildren(recurse_in_locked_nodes=False):
            parm = node.parm(STAMP_ID_PARM)
            if parm is None:
                continue
            publish_version_id = parm.eval() or ""
            number = 0
            number_parm = node.parm(STAMP_NUMBER_PARM)
            if number_parm is not None:
                try:
                    number = int(number_parm.eval() or 0)
                except (TypeError, ValueError):
                    number = 0
            yield publish_version_id, number, node.path()

    def _node(self, node):
        found = _hou().node(node) if isinstance(node, str) else node
        if found is None:
            raise LookupError("There is no node %s in the scene." % node)
        return found

    def read_input_paths(self) -> List[str]:
        """The files this scene's own loaders read (Alembic and File SOPs, LOP references
        and sublayers), expanded; nodes inside locked assets are left out."""
        paths = []
        for node in _hou().node("/").allSubChildren(recurse_in_locked_nodes=False):
            parm = node.parm(FILE_PARMS.get(node.type().name(), ""))
            value = parm.eval() if parm is not None else ""
            if value:
                paths.append(os.path.abspath(str(value)))
        return paths

    def write_ingest_info(self, node, info: Mapping[str, Any]) -> None:
        self._set_locked_string(
            self._node(node), STAMP_INGEST_PARM, "Tik Ingest Info", json.dumps(dict(info))
        )

    def ingest_info(self, node) -> dict:
        parm = self._node(node).parm(STAMP_INGEST_PARM)
        if parm is None:
            return {}
        try:
            info = json.loads(parm.eval() or "{}")
        except (TypeError, ValueError):
            return {}
        return info if isinstance(info, dict) else {}

    def select_nodes(self, nodes) -> None:
        hou = _hou()
        hou.clearAllSelected()
        for node in nodes:
            self._node(node).setSelected(True)

    def remove_input(self, node) -> None:
        """Destroy the node; an ingest's geometry object goes with its only SOP."""
        node = self._node(node)
        parent = node.parent()
        node.destroy()
        if (
            parent is not None
            and parent.type().name() == "geo"
            and parent.path().startswith("/obj/")
            and not parent.children()
        ):
            parent.destroy()

    def replace_input(self, node, abs_path: str) -> bool:
        """Point a loader (Alembic or File SOP, LOP reference or sublayer) at ``abs_path``;
        a Tik Import loader moves to that version; a merged scene cannot be repathed, nor
        can a node be pointed at a bundle folder or a range (the session brings those in
        again)."""
        from tik_bridge.houdini_setup import loaders

        node = self._node(node)
        if loaders.is_loader(node):
            return loaders.retarget(node, abs_path)
        parm = node.parm(FILE_PARMS.get(node.type().name(), ""))
        if parm is None or not repathable(abs_path):
            return False
        parm.set(job_relative(abs_path))
        return True

    # -- ingest (TM4's ingest/source.py, alembic.py, stl.py, usd.py) -------------------------------

    def _geo_container(self, name: str):
        """A fresh ``geo`` object under ``/obj``, emptied of any default nodes (TM4)."""
        geo = _hou().node("/obj").createNode("geo", node_name=name)
        for child in list(geo.children()):
            child.destroy()
        geo.moveToGoodPosition()
        return geo

    def import_alembic(self, abs_path: str):
        """An Alembic SOP inside a new ``geo`` object. Returns the SOP."""
        name = node_name_for(abs_path)
        sop = self._geo_container(name).createNode("alembic", node_name=name)
        sop.parm("fileName").set(job_relative(abs_path))
        sop.moveToGoodPosition()
        return sop

    def import_file(self, abs_path: str):
        """A File SOP inside a new ``geo`` object (TM4's STL ingest). Returns the SOP."""
        name = node_name_for(abs_path)
        sop = self._geo_container(name).createNode("file", node_name=name)
        sop.parm("file").set(job_relative(abs_path))
        sop.moveToGoodPosition()
        return sop

    def load_usd(self, abs_path: str, mode: str = "reference"):
        """A LOP ``reference`` (or ``sublayer``) node in ``/stage``, as TM4's USD ingest."""
        hou = _hou()
        stage = hou.node("/stage") or hou.node("/").createNode("lopnet", "stage")
        lop = stage.createNode("sublayer" if mode == "sublayer" else "reference")
        try:
            lop.setName(node_name_for(abs_path), unique_name=True)
        except TypeError:
            lop.setName(node_name_for(abs_path))
        lop.parm("filepath1").set(job_relative(abs_path))
        lop.moveToGoodPosition()
        return lop

    def merge_scene(self, abs_path: str) -> list:
        """Merge a ``.hip`` into this scene (Houdini has no references). Returns the new nodes."""
        hou = _hou()

        def top_nodes():
            found = {}
            for root_path in MERGE_ROOTS:
                root = hou.node(root_path)
                for child in root.children() if root is not None else ():
                    found[child.path()] = child
            return found

        before = top_nodes()
        hou.hipFile.merge(
            str(abs_path), node_pattern="*", overwrite_on_conflict=False, ignore_load_warnings=False
        )
        return [node for path, node in top_nodes().items() if path not in before]

    def ingest(self, abs_path: str, publish_version_id: str, number: int, mode: str = "reference"):
        """Bring a published file in and stamp the node(s) that load it. Returns node paths.

        ``.hip*`` merges (both modes, as TM4); ``.abc`` makes an Alembic SOP; USD
        makes a LOP reference (``mode="reference"``) or sublayer (``"sublayer"``
        or ``"import"``); other geometry makes a File SOP.
        """
        if mode not in ("reference", "import", "sublayer"):
            raise ValueError("mode must be 'reference', 'import' or 'sublayer', not %r" % mode)
        _stem, ext = _split_ext(abs_path)
        if ext in HIP_FORMATS:
            nodes = self.merge_scene(abs_path)
        elif ext in ALEMBIC_EXTENSIONS:
            nodes = [self.import_alembic(abs_path)]
        elif ext in USD_EXTENSIONS:
            nodes = [self.load_usd(abs_path, "reference" if mode == "reference" else "sublayer")]
        elif ext in FILE_SOP_EXTENSIONS:
            nodes = [self.import_file(abs_path)]
        else:
            raise ValueError("Houdini cannot ingest %r files" % ext)
        for node in nodes:
            self.write_input_stamp(node, publish_version_id, number)
        return [node.path() for node in nodes]
