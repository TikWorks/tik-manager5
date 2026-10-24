"""A stand-in for Substance 3D Painter's ``substance_painter`` package: one project with
its metadata, texture sets, the texture export, resources, the main window and the event
dispatcher, enough for the Substance Painter handler, plugins and menu."""

from __future__ import annotations

import enum
import json
import os
import sys
import types
from pathlib import Path


class SaveMode(enum.Enum):
    Full = 0
    Incremental = 1


class ExportStatus(enum.Enum):
    Success = 0
    Cancelled = 1
    Warning = 2
    Error = 3


class ReloadStatus(enum.Enum):  # like Painter's ReloadMeshStatus
    SUCCESS = 0
    CANCELLED = 1
    ERROR = 2


class Settings:
    def __init__(self, **values):
        self.values = values


class Stack:
    def __init__(self, name):
        self.name = name

    def __str__(self):
        return self.name


class TextureSet:
    def __init__(self, name, stacks=("",)):
        self.name = name
        self.stacks = [Stack(name + ("/" + s if s else "")) for s in stacks]

    def all_stacks(self):
        return list(self.stacks)


class Painter:
    """The application's state, shared by the submodules."""

    def __init__(self, version="10.1.2"):
        self.version = version
        self.open_project = None  # {"path", "mesh", "metadata", "modified"}
        self.texture_sets = []
        self.exports = []
        self.resources = []
        self.reload_status = ReloadStatus.SUCCESS
        self.reload_deferred = False  # like Painter: the callback comes from a later event
        self.pending = []
        self.export_status = ExportStatus.Success
        self.slots = {}
        self.log = []
        self.window = None

    def process_events(self):
        """Painter's event loop: a deferred reload finishes."""
        while self.pending:
            self.pending.pop(0)()

    # -- project ----------------------------------------------------------------------------

    def project_module(self):
        state = self
        module = types.ModuleType("substance_painter.project")
        module.ProjectSaveMode = SaveMode
        module.NormalMapFormat = types.SimpleNamespace(OpenGL="OpenGL", DirectX="DirectX")
        module.TangentSpace = types.SimpleNamespace(PerVertex="PerVertex", PerFragment="PF")
        module.ProjectWorkflow = types.SimpleNamespace(Default="Default", UVTile="UVTile")
        module.Settings = Settings
        module.MeshReloadingSettings = Settings

        def need():
            if state.open_project is None:
                raise RuntimeError("no project is open")
            return state.open_project

        def is_open():
            return state.open_project is not None

        def file_path():
            return need()["path"]

        def needs_saving():
            return need()["modified"]

        def write(path, project):
            if "readonly" in str(path):
                raise RuntimeError(f"cannot write {path}")
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(
                json.dumps({"mesh": project["mesh"], "meta": project["metadata"]})
            )

        def save_as(path, mode=SaveMode.Full):
            project = need()
            write(path, project)
            project["path"], project["modified"] = path, False

        def save(mode=SaveMode.Full):
            project = need()
            if not project["path"] or project["path"].endswith(".spt"):
                raise RuntimeError("the project was never saved")
            save_as(project["path"], mode)

        def save_as_copy(path, mode=SaveMode.Full):
            write(path, need())

        def close():
            need()
            state.open_project = None

        def open(path):  # noqa: A001
            if state.open_project is not None:
                raise RuntimeError("a project is already open")
            if not os.path.exists(path):
                raise ValueError(f"no such project: {path}")
            data = json.loads(Path(path).read_text())
            state.open_project = {
                "path": path,
                "mesh": data["mesh"],
                "metadata": data["meta"],
                "modified": False,
            }

        def create(mesh_file_path, settings=None, template_file_path=None):
            if state.open_project is not None:
                raise RuntimeError("a project is already open")
            state.open_project = {
                "path": "",
                "mesh": mesh_file_path,
                "metadata": {},
                "modified": True,
                "settings": settings.values if settings else {},
            }
            state.texture_sets = [TextureSet("body")]

        def last_imported_mesh_path():
            return need()["mesh"]

        def reload_mesh(path, settings, callback):
            project = need()
            status = state.reload_status

            def finish():
                if status is ReloadStatus.SUCCESS:
                    project["mesh"], project["modified"] = path, True
                    project["reload_settings"] = settings.values
                callback(status)

            if state.reload_deferred:
                state.pending.append(finish)
            else:
                finish()

        class Metadata:
            def __init__(self, name):
                self.name = name

            def get(self, key):
                return need()["metadata"].get(self.name, {}).get(key)

            def set(self, key, value):
                project = need()
                project["metadata"].setdefault(self.name, {})[key] = json.loads(json.dumps(value))
                project["modified"] = True

            def list(self):
                return list(need()["metadata"].get(self.name, {}))

        module.Metadata = Metadata
        for fn in (
            is_open,
            file_path,
            needs_saving,
            save_as,
            save,
            save_as_copy,
            close,
            open,
            create,
            last_imported_mesh_path,
            reload_mesh,
        ):
            setattr(module, fn.__name__, fn)
        return module

    # -- the rest -----------------------------------------------------------------------------

    def export_module(self):
        state = self
        module = types.ModuleType("substance_painter.export")

        def export_project_textures(config):
            state.exports.append(config)
            if state.export_status not in (ExportStatus.Success, ExportStatus.Warning):
                return types.SimpleNamespace(
                    status=state.export_status, message="disk full", textures={}
                )
            fmt = config["exportParameters"][0]["parameters"]["fileFormat"]
            textures = {}
            for entry in config["exportList"]:
                stack = entry["rootPath"]
                files = []
                for channel in ("BaseColor", "Roughness"):
                    path = os.path.join(
                        config["exportPath"], f"{stack.replace('/', '_')}_{channel}.{fmt}"
                    )
                    Path(path).write_text("texture")
                    files.append(path)
                textures[(stack, "")] = files
            message = "missing channel" if state.export_status is ExportStatus.Warning else ""
            return types.SimpleNamespace(
                status=state.export_status, message=message, textures=textures
            )

        module.export_project_textures = export_project_textures
        return module

    def resource_module(self):
        state = self
        module = types.ModuleType("substance_painter.resource")
        module.Usage = types.SimpleNamespace(TEXTURE="TEXTURE", ENVIRONMENT="ENVIRONMENT")

        class ResourceID:
            def __init__(self, context, name, version=None):
                self.context, self.name = context, name

            def url(self):
                return f"resource://{self.context}/{self.name}"

        def import_project_resource(path, usage):
            if state.open_project is None:
                raise RuntimeError("no project is open")
            name = os.path.splitext(os.path.basename(path))[0]
            ident = ResourceID("project0", name)
            state.resources.append((path, usage))
            return types.SimpleNamespace(identification=lambda: ident)

        module.ResourceID = ResourceID
        module.import_project_resource = import_project_resource
        return module

    def textureset_module(self):
        state = self
        module = types.ModuleType("substance_painter.textureset")
        module.all_texture_sets = lambda: list(state.texture_sets)
        return module

    def event_module(self):
        state = self
        module = types.ModuleType("substance_painter.event")
        for name in ("ProjectOpened", "ProjectCreated", "ProjectSaved", "ProjectAboutToClose"):
            setattr(module, name, type(name, (), {}))

        class Dispatcher:
            def connect(self, event, slot):
                state.slots.setdefault(event, []).append(slot)

            def disconnect(self, event, slot):
                state.slots[event].remove(slot)

        module.DISPATCHER = Dispatcher()

        def emit(event_name):
            event = getattr(module, event_name)
            for slot in list(state.slots.get(event, [])):
                slot(event())

        module.emit = emit
        return module

    def ui_module(self):
        state = self
        module = types.ModuleType("substance_painter.ui")
        module.get_main_window = lambda: state.window
        return module


def make_substance(version="10.1.2"):
    """``(package, painter)``: the ``substance_painter`` package and its state."""
    painter = Painter(version)
    package = types.ModuleType("substance_painter")
    package.__path__ = []
    package.application = types.ModuleType("substance_painter.application")
    package.application.version = lambda: painter.version
    package.project = painter.project_module()
    package.export = painter.export_module()
    package.resource = painter.resource_module()
    package.textureset = painter.textureset_module()
    package.event = painter.event_module()
    package.ui = painter.ui_module()
    package.logging = types.ModuleType("substance_painter.logging")
    package.logging.info = painter.log.append
    return package, painter


def install(monkeypatch, version="10.1.2"):
    package, painter = make_substance(version)
    monkeypatch.setitem(sys.modules, "substance_painter", package)
    for name in ("application", "project", "export", "resource", "textureset", "event", "ui"):
        monkeypatch.setitem(sys.modules, "substance_painter." + name, getattr(package, name))
    monkeypatch.setitem(sys.modules, "substance_painter.logging", package.logging)
    return package, painter
