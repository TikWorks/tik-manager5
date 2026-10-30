"""Substance 3D Painter (TM4's ``dcc/substance/main.py``), through ``substance_painter``.

Saves the open project as ``.spp`` and reports unsaved changes. A save with no project
open fails with a clear message, so nothing is saved. TM4 found the Save action by its
keyboard shortcut; here ``substance_painter.project.save_as`` saves a new project
directly.

Ingest is where it goes further than TM4. TM4 could only create a new project from a
mesh.

- A published mesh creates a project when none is open. When one is open, it replaces
  the project's mesh through ``reload_mesh``, keeping the painting. The scene inventory
  updates the mesh to a new version the same way.
- A published image is imported as a project resource.

The stamps live in the project's own metadata (``tik_manager5``), so they are saved in
the ``.spp``.

Python 3.9 syntax: this runs inside Substance Painter. ``substance_painter`` is
imported inside methods, so the module imports anywhere.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, List, Mapping, Optional

from tik_bridge.handlers.base import DccHandler
from tik_bridge.main_thread import held

LOG = logging.getLogger(__name__)

__all__ = [
    "IMAGE_EXTENSIONS",
    "MESH_EXTENSIONS",
    "NO_PROJECT",
    "Input",
    "SubstanceHandler",
    "texture_export_config",
]

MESH_EXTENSIONS = (
    ".obj",
    ".fbx",
    ".dae",
    ".ply",
    ".gltf",
    ".glb",
    ".abc",
    ".usd",
    ".usda",
    ".usdc",
    ".usdz",
)
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".tga", ".exr", ".bmp", ".psd")
NO_PROJECT = (
    "No Substance Painter project is open. Open or create one (File > New), or ingest a "
    "published mesh, before saving."
)
METADATA = "tik_manager5"
RELOAD_TIMEOUT = 600.0  # seconds a mesh reload may take before it counts as failed


def sp():
    import substance_painter

    return substance_painter


class Input:
    """What an ingest brought into the project: its ``mesh`` or a ``resource``."""

    def __init__(self, key: str, kind: str, path: str = ""):
        self.key = key
        self.kind = kind
        self.path = path

    def __eq__(self, other) -> bool:
        return isinstance(other, Input) and other.key == self.key

    def __hash__(self) -> int:
        return hash(self.key)

    def __str__(self) -> str:
        return "mesh" if self.kind == "mesh" else os.path.basename(self.path) or self.key

    def __repr__(self) -> str:
        return "<Input %s %s>" % (self.kind, self.key)


def texture_export_config(
    folder: str,
    stacks: List[str],
    preset_url: str,
    file_format: str,
    bit_depth: str,
    size_log2: Optional[int],
    padding: str = "infinite",
) -> Dict[str, Any]:
    """``export_project_textures``'s configuration (TM4's Texture Bundle export)."""
    parameters: Dict[str, Any] = {
        "paddingAlgorithm": padding,
        "fileFormat": file_format,
        "bitDepth": str(bit_depth),
    }
    if size_log2 is not None:
        parameters["sizeLog2"] = int(size_log2)
    return {
        "exportShaderParams": False,
        "exportPath": folder,
        "exportList": [{"rootPath": stack} for stack in stacks],
        "defaultExportPreset": preset_url,
        "exportParameters": [{"parameters": parameters}],
    }


class SubstanceHandler(DccHandler):
    """The open Substance Painter project."""

    name = "substance"
    formats = [".spp"]
    #: What it does (TM5-155; tests/bridge/test_capabilities.py keeps it true).
    CAPABILITIES = frozenset({"thumbnail", "ingest"})
    thumbnails_enabled = True

    # -- identity and the project ---------------------------------------------------------------

    def get_dcc_version(self) -> str:
        return str(sp().application.version())

    def is_open(self) -> bool:
        return bool(sp().project.is_open())

    def _require_project(self) -> None:
        if not self.is_open():
            raise RuntimeError(NO_PROJECT)

    def current_scene(self) -> Optional[str]:
        if not self.is_open():
            return None
        path = sp().project.file_path() or ""
        # A project never saved reports its template (.spt) as its file.
        if not path or path.lower().endswith(".spt"):
            return None
        return os.path.normpath(path)

    def is_modified(self) -> bool:
        return self.is_open() and bool(sp().project.needs_saving())

    def _save_as(self, abs_path: str) -> str:
        self._require_project()
        project = sp().project
        project.save_as(abs_path, project.ProjectSaveMode.Full)
        return abs_path

    def _save(self, abs_path: str) -> None:
        self._require_project()
        project = sp().project
        project.save(project.ProjectSaveMode.Full)

    def save_copy(self, abs_path: str) -> str:
        """The Source extract: a full copy, the open project keeps its name."""
        self._require_project()
        project = sp().project
        project.save_as_copy(abs_path, project.ProjectSaveMode.Full)
        return abs_path

    def open(self, path, force: bool = True) -> None:
        """Open a project. Unsaved changes in the open one are dropped with ``force``;
        without it they stop the open (TM4 dropped them either way)."""
        project = sp().project
        if project.is_open():
            if project.needs_saving() and not force:
                raise RuntimeError("The open project has unsaved changes.")
            project.close()
        project.open(os.fspath(path))

    def main_window(self):
        return sp().ui.get_main_window()

    def _capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
        """The main window, fitted into ``width`` x ``height`` and centred (TM4 stretched
        a grab of the whole window to twice the size)."""
        from tik_bridge import qt

        window = self.main_window()
        if window is None:
            return False
        grab = window.grab().scaled(
            width,
            height,
            qt.qt_enum("AspectRatioMode", "KeepAspectRatio"),
            qt.qt_enum("TransformationMode", "SmoothTransformation"),
        )
        image = qt.QtGui.QPixmap(width, height)
        image.fill(qt.QtGui.QColor(0, 0, 0))
        painter = qt.QtGui.QPainter(image)
        painter.drawPixmap((width - grab.width()) // 2, (height - grab.height()) // 2, grab)
        painter.end()
        return bool(image.save(abs_path, "JPG", 90))

    # -- texture export ---------------------------------------------------------------------------

    def stacks(self) -> List[Any]:
        """Every texture set's stacks."""
        return [s for ts in sp().textureset.all_texture_sets() for s in ts.all_stacks()]

    def export_textures(
        self,
        folder: str,
        preset: str,
        preset_context: str,
        file_format: str,
        bit_depth: str,
        resolution: Optional[int] = None,
        padding: str = "infinite",
    ) -> List[str]:
        """Export every texture set through ``preset``; return the files written."""
        import math

        self._require_project()
        painter = sp()
        stacks = self.stacks()
        if not stacks:
            raise RuntimeError("The project has no texture set to export.")
        size = int(math.log2(int(resolution))) if resolution else None
        preset_url = painter.resource.ResourceID(context=preset_context, name=preset).url()
        config = texture_export_config(
            folder, [str(s) for s in stacks], preset_url, file_format, bit_depth, size, padding
        )
        result = painter.export.export_project_textures(config)
        status = getattr(result, "status", None)
        name = str(status).split(".")[-1].lower() if status is not None else "success"
        if name not in ("success", "warning"):  # a Warning export wrote its textures
            raise RuntimeError(getattr(result, "message", "") or "the texture export failed")
        if name == "warning":
            LOG.warning("The texture export warned: %s", getattr(result, "message", ""))
        written = []
        for files in (getattr(result, "textures", None) or {}).values():
            written.extend(files)
        return written

    # -- inputs ----------------------------------------------------------------------------------

    def _metadata(self):
        return sp().project.Metadata(METADATA)

    def _inputs(self) -> Dict[str, Dict[str, Any]]:
        if not self.is_open():
            return {}
        inputs = self._metadata().get("inputs")
        return dict(inputs) if isinstance(inputs, dict) else {}

    def _set_inputs(self, inputs: Mapping[str, Any]) -> None:
        self._metadata().set("inputs", dict(inputs))

    def iter_input_stamps(self):
        for key, stamp in sorted(self._inputs().items(), key=lambda kv: kv[0] != "mesh"):
            if not stamp.get("id"):
                continue
            node = Input(key, "mesh" if key == "mesh" else "resource", stamp.get("path", ""))
            yield str(stamp["id"]), int(stamp.get("number") or 0), node

    def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
        inputs = self._inputs()
        stamp = dict(inputs.get(node.key) or {})
        stamp.update(id=str(publish_version_id), number=int(number), path=node.path)
        inputs[node.key] = stamp
        self._set_inputs(inputs)

    def write_ingest_info(self, node, info: Mapping[str, Any]) -> None:
        inputs = self._inputs()
        stamp = dict(inputs.get(node.key) or {})
        stamp["ingest"] = dict(info)
        inputs[node.key] = stamp
        self._set_inputs(inputs)

    def ingest_info(self, node) -> dict:
        info = (self._inputs().get(node.key) or {}).get("ingest")
        return dict(info) if isinstance(info, dict) else {}

    def read_input_paths(self) -> List[str]:
        """The mesh the project was made from."""
        if not self.is_open():
            return []
        path = sp().project.last_imported_mesh_path()
        return [os.path.normpath(path)] if path else []

    def select_nodes(self, nodes) -> None:
        """Nothing to select in Substance Painter's scene."""

    def remove_input(self, node) -> None:
        """Forget an input. The mesh cannot leave a project, and an imported resource stays
        on the shelf: only the stamp goes."""
        inputs = self._inputs()
        if inputs.pop(node.key, None) is not None:
            self._set_inputs(inputs)

    def replace_input(self, node, abs_path: str) -> bool:
        """Reload the project's mesh from ``abs_path``, keeping the painting. A resource
        cannot be repathed: it is imported again."""
        if node.kind != "mesh":
            return False
        self.reload_mesh(abs_path)
        node.path = os.fspath(abs_path)
        return True

    def reload_mesh(self, abs_path: str) -> None:
        project = sp().project
        settings = project.MeshReloadingSettings(import_cameras=True, preserve_strokes=True)
        status = {}

        def done(result):
            status["result"] = result

        project.reload_mesh(os.fspath(abs_path), settings, done)
        # the reload is asynchronous: its callback comes later, from Painter's event loop.
        # Hub requests that arrive while it is pumped wait (held) for the reload to end.
        deadline = time.monotonic() + RELOAD_TIMEOUT
        with held():
            while "result" not in status:
                if time.monotonic() > deadline:
                    raise RuntimeError("Substance Painter did not finish reloading the mesh")
                self._pump_events()
        result = status["result"]
        name = getattr(result, "name", str(result).split(".")[-1])
        if str(name).lower() != "success":  # ReloadMeshStatus.SUCCESS
            raise RuntimeError("Substance Painter could not reload the mesh: %s" % result)

    @staticmethod
    def _pump_events() -> None:
        from tik_bridge import qt

        loop = qt.QtCore.QEventLoop
        flags = getattr(loop, "ProcessEventsFlag", loop)
        # no clicks or keys: the artist cannot start another action mid-reload
        qt.QtCore.QCoreApplication.processEvents(flags.ExcludeUserInputEvents)
        time.sleep(0.02)

    def create_project(self, mesh_path: str, force: bool = True) -> None:
        """A new project from a mesh (TM4's Create Substance Project), UV tiles on."""
        project = sp().project
        if project.is_open():
            if project.needs_saving() and not force:
                raise RuntimeError("The open project has unsaved changes.")
            project.close()
        settings = project.Settings(
            import_cameras=True,
            normal_map_format=project.NormalMapFormat.OpenGL,
            tangent_space_mode=project.TangentSpace.PerVertex,
            project_workflow=project.ProjectWorkflow.UVTile,
        )
        project.create(mesh_file_path=os.fspath(mesh_path), settings=settings)

    def ingest(self, abs_path: str, publish_version_id: str, number: int, mode: str = "import"):
        """Bring a published mesh or image in and stamp it.

        A mesh makes a new project when none is open and replaces the open project's mesh
        otherwise. An image becomes a project resource.
        """
        if mode not in ("reference", "import"):
            raise ValueError("mode must be 'reference' or 'import', not %r" % mode)
        ext = os.path.splitext(abs_path)[1].lower()
        if ext in MESH_EXTENSIONS:
            if self.is_open():
                self.reload_mesh(abs_path)
            else:
                self.create_project(abs_path)
            node = Input("mesh", "mesh", os.fspath(abs_path))
        elif ext in IMAGE_EXTENSIONS:
            self._require_project()
            painter = sp()
            resource = painter.resource.import_project_resource(
                os.fspath(abs_path), painter.resource.Usage.TEXTURE
            )
            node = Input(str(resource.identification().url()), "resource", os.fspath(abs_path))
        else:
            raise ValueError("Substance Painter cannot ingest %s files" % ext)
        self.write_input_stamp(node, publish_version_id, number)
        return node
