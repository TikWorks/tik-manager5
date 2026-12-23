"""Gaffer (TM5-97): the handler, the reader and ``.gfr`` ingest and their stamps, the
plugins, the menu and the installer, against pretend ``Gaffer`` modules
(``fake_gaffer``)."""

from __future__ import annotations

import ast
import json
import sys
import types
from pathlib import Path

import pytest

from tik_bridge import gaffer_setup
from tik_bridge.gaffer_setup import launch, menu
from tik_bridge.handlers import gaffer as gaffer_handler
from tik_bridge.handlers import handler_for
from tik_bridge.handlers.gaffer import GafferHandler, current_script, set_current_script
from tik_bridge.plugins import builtin_folders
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

from . import fake_gaffer

BRIDGE = Path(__file__).resolve().parents[2] / "bridge"


@pytest.fixture
def app(monkeypatch):
    application = fake_gaffer.install(monkeypatch)
    monkeypatch.setattr(gaffer_handler, "_STATE", {"application": None, "script": None})
    set_current_script(None, application)
    monkeypatch.delenv("TIK_PROJECT_ROOT", raising=False)
    return application


@pytest.fixture
def script(app):
    return app.container.scripts[0]


@pytest.fixture
def registry(app):
    found = PluginRegistry()
    load_plugin_folders(found, builtin_folders("gaffer"), "gaffer")
    assert not found.errors, [e.message for e in found.errors]
    return found


def test_current_script_follows_the_menu(app, script):
    assert current_script() is script
    second = fake_gaffer.ScriptNode("second")
    app.container.add(second)
    set_current_script(second)
    assert current_script() is second
    app.container.scripts.remove(second)  # its window was closed
    assert current_script() is script
    app.container.scripts.clear()
    with pytest.raises(RuntimeError, match="No Gaffer script is open"):
        GafferHandler().save_as("/tmp/a.gfr")


def test_handler_basics(app, script, tmp_path):
    handler = handler_for("gaffer")
    assert isinstance(handler, GafferHandler)
    assert handler.version() == "1.4.10.0"
    assert handler.current_scene() is None and not handler.is_modified()
    script["unsavedChanges"].setValue(True)
    target = tmp_path / "work" / "look_v001.gfr"
    target.parent.mkdir()
    handler.save_as(str(target))
    assert handler.current_scene() == str(target) and not handler.is_modified()
    assert app.recent == [str(target)]
    handler.save()

    copy = tmp_path / "look.gfr"
    script["unsavedChanges"].setValue(True)
    handler.save_copy(str(copy))
    assert copy.is_file() and handler.current_scene() == str(target) and handler.is_modified()
    assert handler.thumbnail(str(tmp_path / "t.jpg"), 220, 124) is None  # no window here

    assert handler.get_fps() == 24.0 and handler.get_current_frame() == 7.0
    handler.set_fps(25)
    handler.set_ranges([1001, 1010, 1090, 1100])
    assert handler.get_ranges().to_list() == [1001.0, 1010.0, 1090.0, 1100.0]
    assert handler.apply_metadata({"fps": 30, "start_frame": 1, "end_frame": 48})
    assert script["framesPerSecond"].getValue() == 30.0


def test_open_honours_force(app, script, tmp_path):
    handler = GafferHandler()
    saved = tmp_path / "look_v001.gfr"
    handler.save_as(str(saved))
    script["unsavedChanges"].setValue(True)
    with pytest.raises(RuntimeError, match="unsaved changes"):
        handler.open(str(saved), force=False)
    handler.open(str(saved))
    assert handler.current_scene() == str(saved) and not handler.is_modified()


def test_non_ascii_publish_names_make_valid_node_names(app, script, tmp_path):
    handler = GafferHandler()
    for stem, name in (("\u00e7ay_v003.abc", "__ay_v003"), ("\u00e9bauche.exr", "__bauche")):
        (tmp_path / stem).write_text("x")
        assert handler.ingest(str(tmp_path / stem), "pv", 1).getName() == name


def test_ingest_stamps_and_inventory(app, script, tmp_path):
    handler = GafferHandler()
    abc = tmp_path / "chair_v001.abc"
    abc.write_text("abc")
    chair = handler.ingest(str(abc), "pv-chair", 1)
    assert type(chair).__name__ == "SceneReader" and chair.getName() == "chair_v001"
    plate = tmp_path / "1plate.exr"
    plate.write_text("exr")
    image = handler.ingest(str(plate), "pv-plate", 3)
    assert type(image).__name__ == "ImageReader" and image.getName() == "_1plate"
    look = tmp_path / "look_v002.gfr"
    look.write_text(
        json.dumps([{"type": "Node", "name": "Shader", "file": None, "user": {}, "kids": []}])
    )
    box = handler.ingest(str(look), "pv-look", 2)
    assert type(box).__name__ == "Box" and [k.getName() for k in box.children()] == ["Shader"]

    handler.write_ingest_info(chair, {"mode": "import", "role": "alembic"})
    assert [(pv, n, handler.node_label(node)) for pv, n, node in handler.iter_input_stamps()] == [
        ("pv-chair", 1, "chair_v001"),
        ("pv-plate", 3, "_1plate"),
        ("pv-look", 2, "look_v002"),
    ]
    assert handler.ingest_info(chair)["role"] == "alembic" and handler.ingest_info(box) == {}
    assert handler.read_input_paths() == [str(abc), str(plate)]

    newer = tmp_path / "chair_v002.abc"
    assert handler.replace_input(chair, str(newer))
    assert chair["fileName"].getValue().endswith("chair_v002.abc")
    assert not handler.replace_input(box, str(newer))
    handler.select_nodes([image])
    assert script.selection().items == [image]
    handler.remove_input(chair)
    assert [pv for pv, _n, _node in handler.iter_input_stamps()] == ["pv-plate", "pv-look"]
    with pytest.raises(ValueError, match="cannot ingest .obj"):
        handler.ingest(str(tmp_path / "a.obj"), "pv", 1)
    with pytest.raises(ValueError, match="mode"):
        handler.ingest(str(abc), "pv", 1, "merge")
    box["user"]["tik_input"].setValue("not json")
    assert [pv for pv, _n, _node in handler.iter_input_stamps()] == ["pv-plate"]


def test_stamps_are_saved_in_the_script(app, script, tmp_path):
    handler = GafferHandler()
    usd = tmp_path / "set.usd"
    usd.write_text("usd")
    handler.ingest(str(usd), "pv-1", 3)
    saved = tmp_path / "look_v001.gfr"
    handler.save_as(str(saved))
    handler.open(str(saved))
    assert [(pv, n) for pv, n, _node in handler.iter_input_stamps()] == [("pv-1", 3)]


def test_session_over_the_gaffer_handler(app, project):
    handler = GafferHandler()
    session = Session(project["engine"], handler)
    result = session.new_work(project["category"].id, "look", "from gaffer")
    assert result.ok, result.message
    assert result.work_version.body["file_format"] == ".gfr"
    usd = Path(project["root"]) / "set.usd"
    usd.write_text("usd")
    handler.ingest(str(usd), "pub-set", 1)
    up = session.increment_version("with set")
    assert up.ok, up.message
    assert up.work_version.body["inputs"] == ["pub-set"]
    assert session.inventory()[0]["nodes"] == ["set"]
    published = session.publish("first")
    assert published.ok, (published.message, published.details)


# -- plugins ---------------------------------------------------------------------------------


def test_every_plugin_loads(registry):
    expected = {
        "validator": {"missing_files"},
        "extractor": {"source"},
        "ingestor": {"scene", "image", "source"},
    }
    for kind, plugin_names in expected.items():
        assert {i.name for i in registry.plugins(kind, "gaffer")} >= plugin_names


def test_without_gaffer_nothing_loads(monkeypatch):
    monkeypatch.setitem(sys.modules, "Gaffer", None)
    assert builtin_folders("gaffer") == []


def make(registry, kind, plugin_name, tmp_path, **fields):
    found = registry.get(kind, plugin_name, "gaffer").plugin()
    settings = found.default_settings()
    settings.update(fields.pop("settings", {}))
    fields.setdefault("name", "look")
    fields.setdefault("dcc", GafferHandler())
    context = PluginContext(**fields).with_settings(settings)
    out = tmp_path / "publish"
    out.mkdir(parents=True, exist_ok=True)
    return found, context, out


def test_extracts(registry, app, tmp_path):
    extractor, context, out = make(registry, "extractor", "source", tmp_path)
    (element,) = extractor.extract(out, context)
    assert element.path == out / "look.gfr" and element.path.is_file()
    extractor, context, out = make(registry, "extractor", "source", tmp_path / "readonly")
    with pytest.raises(PluginFailure, match="Source Scene failed"):
        extractor.extract(out, context)


def test_runner_publishes_every_extract(registry, app, tmp_path):
    GafferHandler().save_as(str(tmp_path / "look_v001.gfr"))
    runner = PublishRunner(registry, "gaffer")
    outcomes = runner.extract(
        tmp_path / "v001", runner.context(category="Lookdev", name="look", publish_version=1)
    )
    assert {o.plugin: o.state for o in outcomes} == {"source": "ok"}


def test_missing_files(registry, app, script, tmp_path):
    validator, context, _out = make(registry, "validator", "missing_files", tmp_path)
    assert validator.run(context).passed
    handler = GafferHandler()
    here = tmp_path / "here.abc"
    here.write_text("abc")
    handler.ingest(str(here), "a", 1)
    handler.ingest(str(tmp_path / "gone.exr"), "b", 1)
    result = validator.run(context)
    assert result.message == "1 file is missing: gone.exr" and result.items == ("gone",)
    result.select()
    assert [n.getName() for n in script.selection().items] == ["gone"]


def test_missing_files_resolves_sequences_and_variables(registry, app, script, tmp_path):
    validator, context, _out = make(registry, "validator", "missing_files", tmp_path)
    handler = GafferHandler()
    (tmp_path / "beauty.1001.exr").write_text("exr")
    (tmp_path / "look.abc").write_text("abc")
    (tmp_path / "look.1001.exr").write_text("exr")
    script.context().variables["script:name"] = "look"
    assert script.context().substitute("${script:name}.####.exr") == "look.0001.exr"
    handler.ingest(str(tmp_path / "beauty.####.exr"), "a", 1)
    handler.ingest(str(tmp_path / "${script:name}.abc"), "b", 1)
    handler.ingest(str(tmp_path / "${script:name}.####.exr"), "d", 1)
    assert validator.run(context).passed
    handler.ingest(str(tmp_path / "gone.####.exr"), "c", 1)
    result = validator.run(context)
    assert result.message == "1 file is missing: gone.####.exr" and result.items == ("gone_____",)


def test_ingestors(registry, app, tmp_path):
    def ingest(name, path, role):
        Path(path).write_text("[]")
        found = registry.get("ingestor", name, "gaffer").plugin()
        request = IngestRequest("pv-" + name, 2, role, Path(path), "import")
        return run_ingest(found, request, PluginContext(dcc=GafferHandler()))

    ingest("scene", tmp_path / "chair.usd", "usd")
    ingest("image", tmp_path / "plate.exr", "render")
    ingest("source", tmp_path / "look.gfr", "source")
    assert [pv for pv, _n, _node in GafferHandler().iter_input_stamps()] == [
        "pv-scene",
        "pv-image",
        "pv-source",
    ]


# -- the menu and the installer ------------------------------------------------------------------


def test_menu_and_signals(app, script, monkeypatch):
    menu.install(app)
    items = fake_gaffer.ScriptWindow.menuDefinition(app).items
    assert [path for path, _item in items] == [
        "/Tik Manager/Tik Manager",
        "/Tik Manager/New Version",
        "/Tik Manager/Publish Scene",
        "/Tik Manager/Send to Review",
    ]
    second = fake_gaffer.ScriptNode("second")
    app.container.add(second)
    ran = []
    monkeypatch.setattr(launch.ATTACH, "run_action", lambda action, notes=None: ran.append(action))
    clicked_in = types.SimpleNamespace(ancestor=lambda kind: fake_gaffer.ScriptWindow(second))
    items[2][1]["command"](clicked_in)
    items[3][1]["command"](clicked_in)
    assert ran == ["publish", "send_to_review"] and current_script() is second
    monkeypatch.setattr(launch.ATTACH, "run_action", lambda *a: 1 / 0)
    items[1][1]["command"](clicked_in)  # the error is printed, Gaffer goes on

    notified = []
    monkeypatch.setattr(launch.ATTACH, "notify", lambda: notified.append("notify"))
    monkeypatch.setattr(launch.ATTACH, "scene_replaced", lambda: notified.append("replaced"))
    second["fileName"].setValue("/x.gfr")  # a script added later is watched too
    script["frame"].setValue(3)  # not a save or load
    script["fileName"].setValue("/y.gfr")
    # Another script is open: the held ingests are dropped before the hub hears (TM5-175).
    assert notified == ["replaced", "notify", "replaced", "notify"]
    notified.clear()
    app.container.add(fake_gaffer.ScriptNode("third"))  # a new, untitled script
    assert notified == ["replaced", "notify"]


def test_new_version_from_the_menu(app, project, monkeypatch, hubs):
    session = Session(project["engine"], GafferHandler())
    assert session.new_work(project["category"].id, "look", "start").ok
    monkeypatch.setattr(launch.ATTACH, "ask_notes", lambda title, button: "more")
    monkeypatch.setattr(launch.ATTACH, "flash", lambda message: None)
    assert launch.menu_action("new_version").ok  # the hub's New Version dialog
    assert hubs.dialogs() == ["increment"]
    no_hub = types.SimpleNamespace(ok=False, message="no hub")
    monkeypatch.setattr(launch.ATTACH, "show_dialog", lambda action: no_hub)
    result = launch.menu_action("new_version")  # no hub: the notes prompt still saves
    assert result.ok and GafferHandler().current_scene().endswith("_v002.gfr")


def test_install_writes_the_startup_file(tmp_path):
    startup = tmp_path / "gaffer" / "startup"
    (path,) = gaffer_setup.install(str(startup), str(BRIDGE), "/engine")
    assert Path(path).parent.name == "gui"
    text = Path(path).read_text()
    ast.parse(text, feature_version=(3, 9))
    assert "_tik_menu.install(application)" in text


def test_detect_and_install_gaffer(tmp_path):
    root = tmp_path / "root"
    folder = root / "opt" / "gaffer-1.4.10.0-linux"
    (folder / "bin").mkdir(parents=True)
    (folder / "bin" / "gaffer").write_text("")
    (folder / "lib" / "python3.10").mkdir(parents=True)
    home = tmp_path / "home" / "artist"
    host = Host(system="linux", home=home, root=root, registry=lambda dcc: [])
    (found,) = detect(host, ["gaffer"])
    assert (found.version, found.python, found.python_from) == ("1.4.10.0", "3.10", "files")
    actions = install(host, ["gaffer"], [found], BRIDGE, "")
    assert [a.status for a in actions] == ["installed"]
    assert (home / "gaffer" / "startup" / "gui" / "tik_manager5.py").is_file()
    assert is_installed(host, found)
    removed = uninstall(host, ["gaffer"], [found], BRIDGE)
    assert [a.status for a in removed] == ["removed"] and not is_installed(host, found)
    other = home / "gaffer" / "startup" / "gui" / "tik_manager5.py"
    other.write_text("# mine\n")  # never removes a file it did not write
    assert [a.status for a in uninstall(host, ["gaffer"], [found], BRIDGE)] == ["not installed"]
    assert other.is_file()


def test_hub_knows_gaffer_scripts():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hub"))
    try:
        from tik_manager5_hub import dccs
    finally:
        sys.path.pop(0)
    assert dccs.dcc_for_file("/art/look_v001.gfr") == "gaffer"
