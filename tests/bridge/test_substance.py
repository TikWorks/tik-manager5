"""Substance 3D Painter (TM5-97): the handler, the mesh and image ingest and their stamps,
the plugins, the menu and the installer, against a pretend ``substance_painter``
package (``fake_substance``)."""

from __future__ import annotations

import ast
import json
import sys
import types
from pathlib import Path

import pytest

from tik_bridge import substance_setup
from tik_bridge.handlers import handler_for
from tik_bridge.handlers.substance import SubstanceHandler, texture_export_config
from tik_bridge.main_thread import QtMainThread
from tik_bridge.plugins import builtin_folders
from tik_bridge.session import Session
from tik_bridge.substance_setup import launch, plugin
from tik_manager5.integrations import Host, detect
from tik_manager5.integrations.install import install, is_installed, uninstall
from tik_manager5.plugins import (
    IngestRequest,
    PluginContext,
    PluginFailure,
    PluginRegistry,
    PublishRunner,
    load_plugin_folders,
    run_ingest,
)

from . import fake_substance
from .fake_substance import ExportStatus, ReloadStatus, TextureSet

BRIDGE = Path(__file__).resolve().parents[2] / "bridge"


@pytest.fixture
def painter(monkeypatch):
    _package, state = fake_substance.install(monkeypatch)
    monkeypatch.delenv("TIK_PROJECT_ROOT", raising=False)
    return state


@pytest.fixture
def registry(painter):
    found = PluginRegistry()
    load_plugin_folders(found, builtin_folders("substance"), "substance")
    assert not found.errors, [e.message for e in found.errors]
    return found


def new_project(painter, tmp_path, mesh="body.fbx"):
    mesh_path = tmp_path / mesh
    mesh_path.write_text("mesh")
    SubstanceHandler().create_project(str(mesh_path))
    return mesh_path


def test_handler_basics(painter, tmp_path):
    handler = handler_for("substance")
    assert isinstance(handler, SubstanceHandler)
    assert handler.version() == "10.1.2"
    assert handler.current_scene() is None and not handler.is_modified()
    with pytest.raises(RuntimeError, match="No Substance Painter project is open"):
        handler.save_as(str(tmp_path / "a.spp"))
    new_project(painter, tmp_path)
    assert painter.open_project["settings"]["project_workflow"] == "UVTile"
    assert handler.current_scene() is None and handler.is_modified()
    painter.open_project["path"] = "C:/templates/pbr.spt"  # a new project names its template
    assert handler.current_scene() is None
    target = tmp_path / "work" / "body_v001.spp"
    handler.save_as(str(target))
    assert handler.current_scene() == str(target) and not handler.is_modified()
    handler.save()

    copy = tmp_path / "pub" / "body.spp"
    handler.save_copy(str(copy))
    assert copy.is_file() and handler.current_scene() == str(target)


def test_open_honours_force(painter, tmp_path):
    handler = SubstanceHandler()
    new_project(painter, tmp_path)
    saved = tmp_path / "body_v001.spp"
    handler.save_as(str(saved))
    painter.open_project["modified"] = True
    with pytest.raises(RuntimeError, match="unsaved changes"):
        handler.open(str(saved), force=False)
    handler.open(str(saved))
    assert handler.current_scene() == str(saved) and not handler.is_modified()
    with pytest.raises(RuntimeError, match="unsaved"):
        painter.open_project["modified"] = True
        handler.create_project(str(tmp_path / "body.fbx"), force=False)


def test_texture_export(painter, tmp_path):
    handler = SubstanceHandler()
    with pytest.raises(RuntimeError, match="No Substance Painter project"):
        handler.export_textures(str(tmp_path), "PBR", "starter_assets", "png", "8")
    new_project(painter, tmp_path)
    painter.texture_sets = []
    with pytest.raises(RuntimeError, match="no texture set"):
        handler.export_textures(str(tmp_path), "PBR", "starter_assets", "png", "8")
    painter.texture_sets = [TextureSet("body"), TextureSet("head", ("skin", "hair"))]
    written = handler.export_textures(str(tmp_path), "Unreal", "your_assets", "png", "8", 2048)
    assert len(written) == 6
    config = painter.exports[-1]
    assert config["exportList"] == [
        {"rootPath": "body"},
        {"rootPath": "head/skin"},
        {"rootPath": "head/hair"},
    ]
    assert config["defaultExportPreset"] == "resource://your_assets/Unreal"
    assert config["exportParameters"][0]["parameters"] == {
        "paddingAlgorithm": "infinite",
        "fileFormat": "png",
        "bitDepth": "8",
        "sizeLog2": 11,
    }
    handler.export_textures(str(tmp_path), "PBR", "starter_assets", "exr", "16")
    assert "sizeLog2" not in painter.exports[-1]["exportParameters"][0]["parameters"]
    painter.export_status = ExportStatus.Warning  # a preset channel the project lacks
    assert len(handler.export_textures(str(tmp_path), "PBR", "starter_assets", "exr", "16")) == 6
    for failed in (ExportStatus.Error, ExportStatus.Cancelled):
        painter.export_status = failed
        with pytest.raises(RuntimeError, match="disk full"):
            handler.export_textures(str(tmp_path), "PBR", "starter_assets", "exr", "16")
    assert (
        texture_export_config("/t", [], "u", "exr", 32, None)["exportParameters"][0]["parameters"][
            "bitDepth"
        ]
        == "32"
    )


def test_ingest_stamps_and_inventory(painter, tmp_path):
    handler = SubstanceHandler()
    mesh = tmp_path / "body_v001.fbx"
    mesh.write_text("fbx")
    node = handler.ingest(str(mesh), "pv-mesh", 1)  # no project: one is created
    assert painter.open_project["mesh"] == str(mesh) and str(node) == "mesh"
    plate = tmp_path / "grunge_v003.png"
    plate.write_text("png")
    image = handler.ingest(str(plate), "pv-grunge", 3)
    assert painter.resources == [(str(plate), "TEXTURE")] and str(image) == "grunge_v003.png"
    handler.write_ingest_info(node, {"mode": "import", "role": "fbx"})
    assert [(pv, n, str(i)) for pv, n, i in handler.iter_input_stamps()] == [
        ("pv-mesh", 1, "mesh"),
        ("pv-grunge", 3, "grunge_v003.png"),
    ]
    assert handler.ingest_info(node)["role"] == "fbx" and handler.ingest_info(image) == {}
    assert handler.read_input_paths() == [str(mesh)]

    newer = tmp_path / "body_v002.fbx"
    assert handler.replace_input(node, str(newer))
    assert painter.open_project["mesh"] == str(newer)
    assert painter.open_project["reload_settings"]["preserve_strokes"]
    assert not handler.replace_input(image, str(newer))
    handler.select_nodes([node])  # nothing to select, nothing fails

    again = handler.ingest(str(mesh), "pv-mesh", 1)  # a project is open: the mesh reloads
    assert again == node and painter.open_project["mesh"] == str(mesh)
    painter.reload_status = ReloadStatus.ERROR
    with pytest.raises(RuntimeError, match="could not reload the mesh"):
        handler.reload_mesh(str(newer))

    handler.remove_input(image)
    assert [pv for pv, _n, _i in handler.iter_input_stamps()] == ["pv-mesh"]
    with pytest.raises(ValueError, match="cannot ingest .txt"):
        handler.ingest(str(tmp_path / "notes.txt"), "pv", 1)
    with pytest.raises(ValueError, match="mode"):
        handler.ingest(str(mesh), "pv", 1, "merge")


def test_mesh_reload_waits_for_painter(painter, tmp_path, monkeypatch):
    """The reload finishes later, from Painter's event loop: only a reload that succeeded
    is stamped."""
    handler = SubstanceHandler()
    new_project(painter, tmp_path)
    pumped = []

    def pump():
        pumped.append(1)
        painter.process_events()

    monkeypatch.setattr(SubstanceHandler, "_pump_events", staticmethod(pump))
    painter.reload_deferred = True
    newer = tmp_path / "body_v002.fbx"
    node = handler.ingest(str(newer), "pv-mesh", 2)
    assert pumped and painter.open_project["mesh"] == str(newer)
    assert [pv for pv, _n, _i in handler.iter_input_stamps()] == ["pv-mesh"]
    painter.reload_status = ReloadStatus.ERROR
    with pytest.raises(RuntimeError, match="could not reload the mesh: ReloadStatus.ERROR"):
        handler.ingest(str(tmp_path / "body_v003.fbx"), "pv-mesh3", 3)
    with pytest.raises(RuntimeError, match="could not reload the mesh"):
        handler.replace_input(node, str(tmp_path / "body_v003.fbx"))
    assert node.path == str(newer)
    assert [pv for pv, _n, _i in handler.iter_input_stamps()] == ["pv-mesh"]
    monkeypatch.setattr(SubstanceHandler, "_pump_events", staticmethod(lambda: None))
    monkeypatch.setattr("tik_bridge.handlers.substance.RELOAD_TIMEOUT", 0.0)
    with pytest.raises(RuntimeError, match="did not finish reloading"):
        handler.reload_mesh(str(newer))


def test_image_needs_a_project(painter, tmp_path):
    with pytest.raises(RuntimeError, match="No Substance Painter project"):
        SubstanceHandler().ingest(str(tmp_path / "a.png"), "pv", 1)


def test_stamps_are_saved_in_the_project(painter, tmp_path):
    handler = SubstanceHandler()
    mesh = new_project(painter, tmp_path)
    handler.ingest(str(mesh), "pv-1", 4)
    target = tmp_path / "body_v001.spp"
    handler.save_as(str(target))
    saved = json.loads(target.read_text())["meta"]["tik_manager5"]["inputs"]
    assert saved["mesh"] == {"id": "pv-1", "number": 4, "path": str(mesh)}
    painter.open_project["metadata"]["tik_manager5"]["inputs"] = "not a dict"
    assert handler._inputs() == {}


def test_session_over_the_substance_handler(painter, project, tmp_path):
    new_project(painter, tmp_path)
    handler = SubstanceHandler()
    session = Session(project["engine"], handler)
    result = session.new_work(project["category"].id, "body", "from substance")
    assert result.ok, result.message
    assert result.work_version.body["file_format"] == ".spp"
    assert result.work_version.body["dcc_version"] == "10.1.2"
    plate = Path(project["root"]) / "plate.png"
    plate.write_text("png")
    handler.ingest(str(plate), "pub-plate", 1)
    up = session.increment_version("with plate")
    assert up.ok, up.message
    assert up.work_version.body["inputs"] == ["pub-plate"]


# -- plugins ---------------------------------------------------------------------------------


def test_every_plugin_loads(registry):
    expected = {
        "validator": {"texture_sets"},
        "extractor": {"source", "textures"},
        "ingestor": {"mesh", "image"},
    }
    for kind, names in expected.items():
        assert {i.name for i in registry.plugins(kind, "substance")} >= names


def test_without_substance_nothing_loads(monkeypatch):
    monkeypatch.setitem(sys.modules, "substance_painter", None)
    assert builtin_folders("substance") == []


def make(registry, kind, plugin_name, tmp_path, **fields):
    found = registry.get(kind, plugin_name, "substance").plugin()
    settings = found.default_settings()
    settings.update(fields.pop("settings", {}))
    fields.setdefault("name", "body")
    fields.setdefault("dcc", SubstanceHandler())
    context = PluginContext(**fields).with_settings(settings)
    out = tmp_path / "publish"
    out.mkdir(exist_ok=True)
    return found, context, out


def test_extracts(registry, painter, tmp_path):
    new_project(painter, tmp_path)
    extractor, context, out = make(registry, "extractor", "source", tmp_path)
    (element,) = extractor.extract(out, context)
    assert element.path == out / "body.spp" and element.path.is_file()

    extractor, context, out = make(registry, "extractor", "textures", tmp_path)
    (element,) = extractor.extract(out, context)
    assert element.path == out / "body_textures" and element.meta["bundled"]
    assert element.meta["bundle_info"] == {
        "body_BaseColor": {"extension": ".exr", "path": "body_BaseColor.exr", "sequential": False},
        "body_Roughness": {"extension": ".exr", "path": "body_Roughness.exr", "sequential": False},
    }
    config = painter.exports[-1]
    assert config["defaultExportPreset"] == "resource://starter_assets/PBR Metallic Roughness"
    assert config["exportParameters"][0]["parameters"]["bitDepth"] == "16"

    extractor, context, out = make(
        registry,
        "extractor",
        "textures",
        tmp_path,
        settings={"file_format": "png", "bit_depth": "8", "resolution": "1024"},
    )
    extractor.extract(out, context)
    assert painter.exports[-1]["exportParameters"][0]["parameters"]["sizeLog2"] == 10

    painter.export_status = ExportStatus.Error
    with pytest.raises(PluginFailure, match="Texture Bundle failed: disk full"):
        extractor.extract(out, context)
    extractor, context, out = make(registry, "extractor", "source", tmp_path, name="readonly")
    with pytest.raises(PluginFailure, match="Source Project failed"):
        extractor.extract(out, context)


def test_runner_publishes_every_extract(registry, painter, tmp_path):
    new_project(painter, tmp_path)
    SubstanceHandler().save_as(str(tmp_path / "body_v001.spp"))
    runner = PublishRunner(registry, "substance")
    outcomes = runner.extract(
        tmp_path / "v001", runner.context(category="Lookdev", name="body", publish_version=1)
    )
    assert {o.plugin: o.state for o in outcomes} == {"source": "ok", "textures": "ok"}


def test_texture_sets_validator(registry, painter, tmp_path):
    validator, context, _out = make(registry, "validator", "texture_sets", tmp_path)
    assert validator.run(context).message == "No project is open."
    new_project(painter, tmp_path)
    assert validator.run(context).message == "1 texture set to export."
    painter.texture_sets = []
    result = validator.run(context)
    assert not result.passed and "no texture set" in result.message


def test_ingestors(registry, painter, tmp_path):
    def ingest(name, path, role):
        Path(path).write_text("data")
        found = registry.get("ingestor", name, "substance").plugin()
        request = IngestRequest("pv-" + name, 2, role, Path(path), "import")
        return run_ingest(found, request, PluginContext(dcc=SubstanceHandler()))

    ingest("mesh", tmp_path / "body.abc", "alembic")
    ingest("image", tmp_path / "grunge.tif", "image")
    assert painter.open_project["mesh"] == str(tmp_path / "body.abc")
    assert [pv for pv, _n, _i in SubstanceHandler().iter_input_stamps()] == [
        "pv-mesh",
        "pv-image",
    ]


# -- the menu, the main thread and the installer -----------------------------------------------


def test_menu_and_events(painter, monkeypatch):
    menus = []

    class Action:
        def __init__(self, label):
            self.label = label
            self.slots = []
            self.triggered = types.SimpleNamespace(connect=self.slots.append)

    class Menu:
        def __init__(self, title):
            self.title = title
            self.actions = []
            self.deleted = False

        def addAction(self, label):  # noqa: N802
            action = Action(label)
            self.actions.append(action)
            return action

        def menuAction(self):  # noqa: N802
            return self

        def deleteLater(self):  # noqa: N802
            self.deleted = True

    class Bar:
        removed = []

        def addMenu(self, title):  # noqa: N802
            menus.append(Menu(title))
            return menus[-1]

        def removeAction(self, action):  # noqa: N802
            self.removed.append(action)

    bar = Bar()
    painter.window = types.SimpleNamespace(menuBar=lambda: bar)
    plugin.start_plugin()
    (menu,) = menus
    assert menu.title == "Tik Manager"
    assert [a.label for a in menu.actions] == [
        "Tik Manager",
        "New Version",
        "Publish Scene",
        "Send to Review",
    ]

    ran = []
    monkeypatch.setattr(launch.ATTACH, "run_action", lambda action, notes=None: ran.append(action))
    menu.actions[2].slots[0](False)
    menu.actions[3].slots[0](False)
    assert ran == ["publish", "send_to_review"]
    monkeypatch.setattr(launch.ATTACH, "run_action", lambda *a: 1 / 0)
    menu.actions[1].slots[0](False)  # the error is printed, Substance Painter goes on

    notified = []
    monkeypatch.setattr(launch.ATTACH, "notify", lambda: notified.append("notify"))
    monkeypatch.setattr(launch.ATTACH, "scene_replaced", lambda: notified.append("replaced"))
    events = sys.modules["substance_painter"].event
    events.emit("ProjectSaved")  # what the project holds stays
    assert notified == ["notify"]
    notified.clear()
    events.emit("ProjectOpened")  # the held ingests are dropped (TM5-175)
    events.emit("ProjectCreated")
    events.emit("ProjectAboutToClose")
    assert notified == ["replaced", "notify"] * 3
    notified.clear()

    plugin.close_plugin()
    assert menu.deleted and bar.removed == [menu]
    for name in plugin.EVENTS:
        events.emit(name)
    assert notified == []  # unhooked


def test_new_version_from_the_menu(painter, project, tmp_path, monkeypatch, hubs):
    new_project(painter, tmp_path)
    session = Session(project["engine"], SubstanceHandler())
    assert session.new_work(project["category"].id, "body", "start").ok
    monkeypatch.setattr(launch.ATTACH, "ask_notes", lambda title, button: "more")
    flashed = []
    monkeypatch.setattr(launch.ATTACH, "flash", flashed.append)
    assert launch.menu_action("new_version").ok  # the hub's New Version dialog
    assert hubs.dialogs() == ["increment"]
    no_hub = types.SimpleNamespace(ok=False, message="no hub")
    monkeypatch.setattr(launch.ATTACH, "show_dialog", lambda action: no_hub)
    result = launch.menu_action("new_version")  # no hub: the notes prompt still saves
    assert result.ok and Path(SubstanceHandler().current_scene()).name.endswith("_v002.spp")
    assert flashed


def test_main_thread_runs_in_place_without_an_invoker():
    main = QtMainThread()
    assert main.call(lambda: 42) == 42


def test_main_thread_carries_calls_to_the_invoker(monkeypatch):
    import threading

    from tik_bridge import main_thread

    class Invoker:
        def __init__(self):
            self.request = types.SimpleNamespace(emit=self.run)

        def run(self, job):
            fn, box, done = job
            try:
                box["value"] = fn()
            except BaseException as exc:
                box["error"] = exc
            done.set()

    monkeypatch.setattr(main_thread, "_make_invoker", lambda binding: Invoker())
    main = QtMainThread()
    main.install()
    results = []

    def worker():
        results.append(main.call(lambda: 7))
        try:
            main.call(lambda: 1 / 0)
        except ZeroDivisionError:
            results.append("raised")

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join(5)
    assert results == [7, "raised"]


def test_requests_wait_for_a_mesh_reload_that_pumps_events(painter, tmp_path):
    """The reload pumps Qt events until Painter reports; a hub request that arrives
    meanwhile runs after the ingest, never nested inside it, and clicks are left out."""
    import os
    import threading
    import time

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from tik_bridge import qt

    if not qt.available():
        pytest.skip("no working PySide here")
    app = qt.QtWidgets.QApplication.instance() or qt.QtWidgets.QApplication([])
    handler = SubstanceHandler()
    new_project(painter, tmp_path)
    painter.reload_deferred = True
    main = QtMainThread()
    main.install()
    order = []

    def request():  # what the hub's state poll would read
        order.append(("request", [pv for pv, _n, _i in handler.iter_input_stamps()]))

    worker = threading.Thread(target=lambda: main.call(request))
    worker.start()
    time.sleep(0.2)  # the request is queued for the main thread

    def finished():
        order.append(("reloaded", None))
        painter.process_events()

    qt.QtCore.QTimer.singleShot(50, finished)
    newer = tmp_path / "body_v002.fbx"
    main.call(lambda: handler.ingest(str(newer), "pv-mesh", 2))  # a menu action
    worker.join(5)
    app.processEvents()
    assert order == [("reloaded", None), ("request", ["pv-mesh"])]


def test_install_writes_the_startup_module(tmp_path):
    startup = tmp_path / "python" / "startup"
    (path,) = substance_setup.install(str(startup), str(BRIDGE), "/engine")
    text = Path(path).read_text()
    ast.parse(text, feature_version=(3, 9))
    assert repr(str(BRIDGE).replace("\\", "/")) in text and "'/engine'" in text
    assert "def start_plugin" in text and "def close_plugin" in text


def test_detect_and_install_substance(tmp_path):
    pf = tmp_path / "C" / "Program Files"
    folder = pf / "Adobe" / "Adobe Substance 3D Painter"
    folder.mkdir(parents=True)
    (folder / "Adobe Substance 3D Painter.exe").write_text("")
    (folder / "python311.dll").write_text("")
    home = tmp_path / "Users" / "artist"
    documents = home / "OneDrive" / "Documents"
    host = Host(
        system="windows",
        home=home,
        env={},
        program_files=(pf,),
        documents=documents,
        registry=lambda dcc: [],
    )
    (found,) = detect(host, ["substance"])
    assert (found.python, found.python_from, found.label) == (
        "3.11",
        "files",
        "Substance 3D Painter",
    )
    actions = install(host, ["substance"], [found], BRIDGE, "")
    assert [a.status for a in actions] == ["installed"]
    script = documents / "Adobe" / "Adobe Substance 3D Painter" / "python" / "startup"
    assert (script / "tik_manager5_menu.py").is_file() and is_installed(host, found)
    removed = uninstall(host, ["substance"], [found], BRIDGE)
    assert [a.status for a in removed] == ["removed"] and not is_installed(host, found)
    other = script / "tik_manager5_menu.py"
    other.write_text("# someone else's\n")  # never removes a file it did not write
    assert [a.status for a in uninstall(host, ["substance"], [found], BRIDGE)] == ["not installed"]
    assert other.is_file()

    custom = Host(
        system="linux",
        home=home,
        env={"SUBSTANCE_PAINTER_PLUGINS_PATH": str(tmp_path / "studio" / "sp")},
        registry=lambda dcc: [],
    )
    actions = install(custom, ["substance"], [found], BRIDGE, "")
    assert (tmp_path / "studio" / "sp" / "startup" / "tik_manager5_menu.py").is_file()


def test_hub_knows_substance_projects():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hub"))
    try:
        from tik_manager5_hub import dccs
    finally:
        sys.path.pop(0)
    assert dccs.dcc_for_file("C:/art/body.spp") == "substance"
    assert dccs.display_name("substance") == "Substance 3D Painter"
