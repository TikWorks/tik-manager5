"""Mari (TM5-97): the backup-based save, open and archive, the mesh ingest with geometry
versions, the plugins, the menu and the installer, against a pretend ``mari`` module
(``fake_mari``)."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tik_bridge import mari_setup
from tik_bridge.handlers import handler_for
from tik_bridge.handlers.mari import MariHandler, backup_uuid
from tik_bridge.mari_setup import launch, menu
from tik_bridge.plugins import builtin_folders
from tik_bridge.plugins.mari.extract.textures import bundle_info
from tik_bridge.session import Session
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

from .fake_mari import make_mari

BRIDGE = Path(__file__).resolve().parents[2] / "bridge"


@pytest.fixture
def mari(monkeypatch):
    module = make_mari()
    monkeypatch.setitem(sys.modules, "mari", module)
    monkeypatch.delenv("TIK_PROJECT_ROOT", raising=False)
    return module.state


@pytest.fixture
def registry(mari):
    found = PluginRegistry()
    load_plugin_folders(found, builtin_folders("mari"), "mari")
    assert not found.errors, [e.message for e in found.errors]
    return found


def new_project(tmp_path, name="body.abc"):
    mesh = tmp_path / name
    mesh.write_text("mesh")
    MariHandler().create_project(str(mesh), {"start_frame": 1001})
    return mesh


def test_handler_basics(mari, tmp_path):
    handler = handler_for("mari")
    assert isinstance(handler, MariHandler)
    assert handler.version() == "7.0"
    assert handler.current_scene() is None and not handler.is_modified()
    with pytest.raises(RuntimeError, match="No Mari project is open"):
        handler.save_as(str(tmp_path / "a.mri"))
    new_project(tmp_path)
    project = mari.current
    assert [c.name() for c in project.geos[0].channels] == [
        "Base Color",
        "Specular",
        "Roughness",
        "Bump",
    ]
    assert project.created_meta == {"StartFrame": 1001}
    assert handler.current_scene() is None and handler.is_modified()

    target = tmp_path / "work" / "body_v001.mri"
    written = handler.save_as(str(target))
    assert written == str(tmp_path / "work" / "Project-body_v001.mri")
    assert handler.current_scene() == written and not handler.is_modified()
    assert backup_uuid(written) == project.uuid()
    assert "baked" in mari.log  # the paint buffer is baked first
    handler.save_as(str(tmp_path / "work" / "body_v002.mri"))
    assert handler.current_scene().endswith("Project-body_v002.mri")

    copy = handler.save_copy(str(tmp_path / "pub" / "body.mri"))
    assert Path(copy).is_file() and copy.endswith("Project-body.mri")
    assert handler.current_scene().endswith("Project-body_v002.mri")
    assert project.backupPath() == str(tmp_path / "work")
    assert json.loads(Path(copy).read_text())["meta"]["tik_scene"] == copy

    thumb = handler.thumbnail(str(tmp_path / "t.jpg"), 220, 124)
    assert Path(thumb).read_bytes() == b"canvas 220x124" and mari.hud
    assert backup_uuid(str(tmp_path / "nothing.mri")) is None


def test_open_restores_backups_and_archives(mari, tmp_path):
    handler = MariHandler()
    new_project(tmp_path)
    first = mari.current
    saved = handler.save_as(str(tmp_path / "work" / "body_v001.mri"))
    handler.open(saved)
    assert mari.current.uuid() == first.uuid()  # the known project's backup is restored
    assert mari.closes[-1] is False and handler.current_scene() == saved

    mari.known.clear()
    handler.open(saved, force=False)
    assert mari.closes[-1] is True  # Mari asks about unsaved changes
    assert mari.current.uuid() != first.uuid()  # unknown here: restored as a new project

    archive = handler.archive(str(tmp_path / "body.mra"))
    assert Path(archive).is_file() and mari.current is not None
    handler.open(archive)
    assert mari.current.name() == "body"
    with pytest.raises(ValueError, match="not .spp"):
        handler.open(str(tmp_path / "a.spp"))


def test_ingest_stamps_and_geometry_versions(mari, tmp_path):
    handler = MariHandler()
    mesh = tmp_path / "body_v001.abc"
    mesh.write_text("abc")
    node = handler.ingest(str(mesh), "pv-body", 1)  # no project: one is created
    assert mari.current is not None and str(node) == "body_v001"
    prop = tmp_path / "prop_v002.obj"
    prop.write_text("obj")
    added = handler.ingest(str(prop), "pv-prop", 2)
    assert [g.name() for g in mari.current.geos] == ["body_v001", "prop_v002"]
    plate = tmp_path / "decal.tif"
    plate.write_text("tif")
    image = handler.ingest(str(plate), "pv-decal", 4)
    assert mari.images == [str(plate)]
    handler.write_ingest_info(node, {"mode": "import", "role": "alembic"})
    assert [(pv, n, str(i)) for pv, n, i in handler.iter_input_stamps()] == [
        ("pv-body", 1, "body_v001"),
        ("pv-prop", 2, "prop_v002"),
        ("pv-decal", 4, "decal.tif"),
    ]
    assert handler.ingest_info(node)["role"] == "alembic" and handler.ingest_info(image) == {}
    assert handler.read_input_paths() == [str(mesh), str(prop)]

    newer = tmp_path / "body_v002.abc"
    assert handler.replace_input(node, str(newer))
    geo = mari.current.geos[0]
    folder = tmp_path.name
    assert geo.versionNames() == ["body_v001", "body_v002_" + folder]
    assert geo.currentVersion().name == "body_v002_" + folder
    assert handler.read_input_paths()[0] == str(newer)
    assert not handler.replace_input(image, str(newer))
    handler.select_nodes([added])
    assert mari.selected.name() == "prop_v002"

    handler.remove_input(added)
    assert [g.name() for g in mari.current.geos] == ["body_v001"]
    handler.remove_input(node)  # the last object stays, its stamp goes
    assert [g.name() for g in mari.current.geos] == ["body_v001"]
    assert [pv for pv, _n, _i in handler.iter_input_stamps()] == ["pv-decal"]
    handler.remove_input(image)
    assert not mari.current.hasMetadata("tik_inputs")

    with pytest.raises(RuntimeError, match="could not load gone.obj"):
        handler.ingest(str(tmp_path / "gone.obj"), "pv", 1)
    with pytest.raises(ValueError, match="cannot ingest .txt"):
        handler.ingest(str(tmp_path / "a.txt"), "pv", 1)
    with pytest.raises(ValueError, match="mode"):
        handler.ingest(str(mesh), "pv", 1, "merge")
    mari.current.meta["tik_inputs"] = "not json"
    assert handler._inputs() == {}


def test_replace_input_adds_a_version_per_publish_version(mari, tmp_path):
    """Every publish version keeps the same file name in its own v<NNN> folder: each one
    becomes its own geometry version, and a LIVE folder adds a fresh one every time."""
    handler = MariHandler()
    meshes = []
    for folder in ("v001", "v002", "v003", "LIVE"):
        (tmp_path / folder).mkdir()
        meshes.append(tmp_path / folder / "chair.obj")
        meshes[-1].write_text("obj")
    node = handler.ingest(str(meshes[0]), "pv-chair", 1)
    geo = mari.current.geos[0]
    assert handler.replace_input(node, str(meshes[1]))
    assert handler.replace_input(node, str(meshes[2]))
    assert handler.read_input_paths() == [str(meshes[2])]
    assert handler.replace_input(node, str(meshes[1]))  # back to v002: reused
    assert handler.read_input_paths() == [str(meshes[1])]
    assert geo.versionNames() == ["chair", "chair_v002", "chair_v003"]
    assert handler.replace_input(node, str(meshes[3]))
    assert handler.replace_input(node, str(meshes[3]))
    assert geo.versionNames()[3:] == ["chair_LIVE", "chair_LIVE_2"]
    assert geo.currentVersion().name == "chair_LIVE_2"
    assert handler.read_input_paths() == [str(meshes[3])]


def test_stamps_travel_with_the_backup(mari, tmp_path):
    handler = MariHandler()
    mesh = tmp_path / "body.abc"
    mesh.write_text("abc")
    handler.ingest(str(mesh), "pv-1", 3)
    saved = handler.save_as(str(tmp_path / "work" / "body_v001.mri"))
    mari.known.clear()
    handler.open(saved)
    assert [(pv, n) for pv, n, _i in handler.iter_input_stamps()] == [("pv-1", 3)]


def test_session_over_the_mari_handler(mari, project, tmp_path):
    new_project(tmp_path)
    handler = MariHandler()
    session = Session(project["engine"], handler)
    result = session.new_work(project["category"].id, "body", "from mari")
    assert result.ok, result.message
    assert result.work_version.body["scene_path"].endswith("/Project-anim_Animation_body_v001.mri")
    assert session.context() is not None  # the open project is found by its backup
    up = session.increment_version("more")
    assert up.ok, up.message
    assert up.work_version.body["scene_path"].endswith("_body_v002.mri")


# -- plugins ---------------------------------------------------------------------------------


def test_every_plugin_loads(registry):
    expected = {
        "validator": {"missing_meshes"},
        "extractor": {"source", "archive", "textures"},
        "ingestor": {"mesh", "image"},
    }
    for kind, names in expected.items():
        assert {i.name for i in registry.plugins(kind, "mari")} >= names


def test_without_mari_nothing_loads(monkeypatch):
    monkeypatch.setitem(sys.modules, "mari", None)
    assert builtin_folders("mari") == []


def make(registry, kind, plugin_name, tmp_path, **fields):
    found = registry.get(kind, plugin_name, "mari").plugin()
    settings = found.default_settings()
    settings.update(fields.pop("settings", {}))
    fields.setdefault("name", "body")
    fields.setdefault("dcc", MariHandler())
    context = PluginContext(**fields).with_settings(settings)
    out = tmp_path / "publish"
    out.mkdir(parents=True, exist_ok=True)
    return found, context, out


def test_extracts(registry, mari, tmp_path):
    new_project(tmp_path)
    MariHandler().save_as(str(tmp_path / "work" / "body_v001.mri"))
    extractor, context, out = make(registry, "extractor", "source", tmp_path)
    (element,) = extractor.extract(out, context)
    assert element.path == out / "Project-body.mri" and element.path.is_file()

    extractor, context, out = make(registry, "extractor", "archive", tmp_path)
    (element,) = extractor.extract(out, context)
    assert element.path == out / "body.mra" and mari.current is not None

    extractor, context, out = make(registry, "extractor", "textures", tmp_path)
    (element,) = extractor.extract(out, context)
    assert element.path == out / "body_textures"
    assert element.meta["bundle_info"]["body/Base Color"] == {
        "extension": ".exr",
        "path": "body/Base Color.<UDIM>.exr",
        "sequential": False,
        "udims": [1001, 1002],
    }
    assert len(element.meta["bundle_info"]) == 4

    extractor, context, out = make(
        registry,
        "extractor",
        "textures",
        tmp_path,
        settings={"template": "$ENTITY_$CHANNEL_$UDIM", "file_format": "tif"},
    )
    (element,) = extractor.extract(out, context)
    assert "body_Bump_<UDIM>.tif" in {e["path"] for e in element.meta["bundle_info"].values()}

    mari.current.backup_path = "/nowhere"
    mari.current.geos[0].channels = []
    with pytest.raises(PluginFailure, match="no channel to export"):
        extractor.extract(out, context)
    extractor, context, out = make(registry, "extractor", "source", tmp_path / "readonly")
    with pytest.raises(PluginFailure, match="Mri Backup failed"):
        extractor.extract(out, context)


def test_bundle_info_without_udims(tmp_path):
    info = bundle_info(tmp_path, [str(tmp_path / "body_color.png")])
    assert info == {
        "body_color": {
            "extension": ".png",
            "path": "body_color.png",
            "sequential": False,
            "udims": [],
        }
    }


def test_runner_publishes_every_extract(registry, mari, tmp_path):
    new_project(tmp_path)
    MariHandler().save_as(str(tmp_path / "work" / "body_v001.mri"))
    runner = PublishRunner(registry, "mari")
    outcomes = runner.extract(
        tmp_path / "v001", runner.context(category="Lookdev", name="body", publish_version=1)
    )
    assert {o.plugin: o.state for o in outcomes} == {
        "source": "ok",
        "archive": "ok",
        "textures": "ok",
    }


def test_missing_meshes(registry, mari, tmp_path):
    validator, context, _out = make(registry, "validator", "missing_meshes", tmp_path)
    assert validator.run(context).message == "No project is open."
    mesh = new_project(tmp_path)
    assert validator.run(context).passed
    mesh.unlink()
    result = validator.run(context)
    assert result.message == "1 mesh is missing: body.abc"


def test_ingestors(registry, mari, tmp_path):
    def ingest(name, path, role):
        Path(path).write_text("data")
        found = registry.get("ingestor", name, "mari").plugin()
        request = IngestRequest("pv-" + name, 2, role, Path(path), "import")
        return run_ingest(found, request, PluginContext(dcc=MariHandler()))

    ingest("mesh", tmp_path / "body.usd", "usd")
    ingest("image", tmp_path / "decal.exr", "image")
    assert [pv for pv, _n, _i in MariHandler().iter_input_stamps()] == ["pv-mesh", "pv-image"]


@pytest.mark.parametrize("where", ["metadata", "source_metadata"])
def test_a_new_project_gets_the_metadatas_frame_range(registry, mari, tmp_path, where):
    path = tmp_path / "body.usd"
    path.write_text("data")
    plugin = registry.get("ingestor", "mesh", "mari").plugin()
    context = PluginContext(dcc=MariHandler(), **{where: {"start_frame": 1001, "end_frame": 1050}})
    run_ingest(plugin, IngestRequest("pv-1", 2, "usd", path, "import"), context)
    assert mari.current.created_meta == {"StartFrame": 1001, "EndFrame": 1050}


# -- the menu and the installer ------------------------------------------------------------------


def test_menu_and_signals(mari, monkeypatch):
    menu.install()
    assert mari.menus == [
        ("MainWindow/Tik Manager", "Tik Manager"),
        ("MainWindow/Tik Manager", "New Version"),
        ("MainWindow/Tik Manager", "Publish Scene"),
        ("MainWindow/Tik Manager", "Send to Review"),
    ]
    assert [s for s, _slot in mari.connections] == ["opened", "saved", "closed"]
    ran = []
    monkeypatch.setattr(launch.ATTACH, "run_action", lambda action, notes=None: ran.append(action))
    exec(mari.actions[2].script, {})  # what Mari runs on a click
    exec(mari.actions[3].script, {})
    assert ran == ["publish", "send_to_review"]
    monkeypatch.setattr(launch.ATTACH, "run_action", lambda *a: 1 / 0)
    menu.run("new_version")  # the error is printed, Mari goes on
    notified = []
    monkeypatch.setattr(launch.ATTACH, "notify", lambda: notified.append("notify"))
    monkeypatch.setattr(launch.ATTACH, "scene_replaced", lambda: notified.append("replaced"))
    mari.connections[1][1]()  # saved: what the project holds stays
    assert notified == ["notify"]
    notified.clear()
    mari.connections[0][1]()  # opened: the held ingests are dropped (TM5-175)
    mari.connections[2][1]()  # closed
    assert notified == ["replaced", "notify", "replaced", "notify"]


def test_new_version_from_the_menu(mari, project, tmp_path, monkeypatch, hubs):
    new_project(tmp_path)
    session = Session(project["engine"], MariHandler())
    assert session.new_work(project["category"].id, "body", "start").ok
    monkeypatch.setattr(launch.ATTACH, "ask_notes", lambda title, button: "more")
    monkeypatch.setattr(launch.ATTACH, "flash", lambda message: None)
    assert launch.menu_action("new_version").ok  # the hub's New Version dialog
    assert hubs.dialogs() == ["increment"]
    no_hub = SimpleNamespace(ok=False, message="no hub")
    monkeypatch.setattr(launch.ATTACH, "show_dialog", lambda action: no_hub)
    result = launch.menu_action("new_version")  # no hub: the notes prompt still saves
    assert result.ok and MariHandler().current_scene().endswith("_body_v002.mri")


def test_install_writes_the_script(tmp_path):
    scripts = tmp_path / "Mari" / "Scripts"
    (path,) = mari_setup.install(str(scripts), str(BRIDGE), "/engine")
    text = Path(path).read_text()
    ast.parse(text, feature_version=(3, 9))
    assert repr(str(BRIDGE).replace("\\", "/")) in text and "_tik_menu.install()" in text


def test_detect_and_install_mari(tmp_path):
    pf = tmp_path / "C" / "Program Files"
    folder = pf / "Mari7.0v2" / "Bundle" / "bin"
    folder.mkdir(parents=True)
    (folder / "Mari7.0v2.exe").write_text("")
    home = tmp_path / "Users" / "artist"
    host = Host(system="windows", home=home, program_files=(pf,), registry=lambda dcc: [])
    (found,) = detect(host, ["mari"])
    assert (found.version, found.python, found.python_from) == ("7.0v2", "3.10", "release")
    actions = install(host, ["mari"], [found], BRIDGE, "")
    assert [a.status for a in actions] == ["installed"]
    assert (home / "Documents" / "Mari" / "Scripts" / "tik_manager5_menu.py").is_file()
    assert is_installed(host, found)
    removed = uninstall(host, ["mari"], [found], BRIDGE)
    assert [a.status for a in removed] == ["removed"] and not is_installed(host, found)
    other = home / "Documents" / "Mari" / "Scripts" / "tik_manager5_menu.py"
    other.write_text("# mine\n")  # never removes a file it did not write
    assert [a.status for a in uninstall(host, ["mari"], [found], BRIDGE)] == ["not installed"]
    assert other.is_file()


def test_hub_knows_mari_files():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hub"))
    try:
        from tik_manager5_hub import dccs
    finally:
        sys.path.pop(0)
    assert dccs.dcc_for_file("C:/art/Project-body_v001.mri") == "mari"
    assert dccs.dcc_for_file("C:/art/body.mra") == "mari"
