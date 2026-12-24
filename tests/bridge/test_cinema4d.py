"""Cinema 4D (TM5-98): the handler, XRef, Alembic and merged ingest and their stamps, the
plugins, the menu plugin, the main thread queue and the installer, against a pretend
``c4d`` (``fake_c4d``)."""

from __future__ import annotations

import ast
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from tik_bridge import cinema4d_setup
from tik_bridge.cinema4d_setup import launch, plugin
from tik_bridge.handlers import handler_for
from tik_bridge.handlers.cinema4d import STAMP_ID, Cinema4dHandler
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

from . import fake_c4d

BRIDGE = Path(__file__).resolve().parents[2] / "bridge"


@pytest.fixture
def c4d(monkeypatch):
    monkeypatch.delenv("TIK_PROJECT_ROOT", raising=False)
    return fake_c4d.install(monkeypatch)


@pytest.fixture
def doc(c4d):
    return c4d.documents.GetActiveDocument()


@pytest.fixture
def registry(c4d):
    found = PluginRegistry()
    load_plugin_folders(found, builtin_folders("cinema4d"), "cinema4d")
    assert not found.errors, [e.message for e in found.errors]
    return found


def test_handler_basics(c4d, doc, tmp_path):
    handler = handler_for("cinema4d")
    assert isinstance(handler, Cinema4dHandler) and handler_for("C4D").name == "cinema4d"
    assert handler.version() == "2025.1.0"
    assert handler.current_scene() is None and not handler.is_modified()
    doc.SetChanged()
    target = tmp_path / "work" / "shot_v001.c4d"
    handler.save_as(str(target))
    assert handler.current_scene() == str(target) and not handler.is_modified()
    assert target.is_file()
    handler.save()

    copy = tmp_path / "copy.c4d"
    doc.SetChanged()
    handler.save_copy(str(copy))
    assert copy.is_file() and handler.current_scene() == str(target) and handler.is_modified()
    assert c4d.documents.saved[-1][2] == c4d.SAVEDOCUMENTFLAGS_DONTADDTORECENTLIST

    thumb = handler.thumbnail(str(tmp_path / "t.jpg"), 220, 124)
    assert thumb and Path(thumb).is_file()

    assert handler.get_fps() == 25.0 and handler.get_current_frame() == 7.0
    handler.set_ranges([1001, 1010, 1090, 1100])
    assert handler.get_ranges().to_list() == [1001.0, 1010.0, 1090.0, 1100.0]
    assert handler.get_resolution() == (1280, 720)
    done = handler.apply_metadata({"fps": 24, "resolution": [1920, 1080]})
    assert done == ["Set fps 24", "Set resolution 1920x1080"]
    assert doc.fps == 24 and handler.get_resolution() == (1920, 1080)
    assert handler.capabilities() == {
        "save_selection",
        "thumbnail",
        "ingest",
        "fps",
        "ranges",
        "resolution",
    }


def test_a_failed_save_keeps_the_document_name(c4d, doc, tmp_path, monkeypatch):
    handler = Cinema4dHandler()
    monkeypatch.setattr(c4d.documents, "SaveDocument", lambda *_args: False)
    with pytest.raises(RuntimeError, match="could not write"):
        handler.save_as(str(tmp_path / "shot_v001.c4d"))
    assert handler.current_scene() is None and doc.GetDocumentName() == "Untitled 1"


def test_open_honours_force_and_closes_the_old_document(c4d, doc, tmp_path):
    handler = Cinema4dHandler()
    saved = tmp_path / "shot_v001.c4d"
    handler.save_as(str(saved))
    doc.SetChanged()
    with pytest.raises(RuntimeError, match="unsaved changes"):
        handler.open(str(saved), force=False)
    handler.open(str(saved))
    assert doc not in c4d.documents.open and handler.current_scene() == str(saved)
    with pytest.raises(RuntimeError, match="could not open"):
        handler.open(str(tmp_path / "gone.c4d"))


def wrap_active(c4d, monkeypatch):
    """Like Cinema 4D: every GetActiveDocument call returns a new wrapper."""
    documents = c4d.documents
    monkeypatch.setattr(
        documents, "GetActiveDocument", lambda: fake_c4d.DocumentWrapper(documents.active)
    )


def test_reopening_the_open_scene_keeps_it(c4d, doc, tmp_path, monkeypatch):
    handler = Cinema4dHandler()
    saved = tmp_path / "shot_v001.c4d"
    handler.save_as(str(saved))
    wrap_active(c4d, monkeypatch)

    def load_file(path):  # Cinema 4D shows the document that already has the file
        c4d.documents.active = doc
        return True

    monkeypatch.setattr(c4d.documents, "LoadFile", load_file)
    handler.open(str(saved))
    assert doc in c4d.documents.open and doc.IsAlive()
    assert handler.current_scene() == str(saved)


def test_opening_over_a_closed_pristine_document_works(c4d, doc, tmp_path, monkeypatch):
    handler = Cinema4dHandler()
    saved = tmp_path / "shot_v001.c4d"
    saved.write_text("{}")
    wrap_active(c4d, monkeypatch)
    load = c4d.documents.LoadFile

    def load_file(path):  # Cinema 4D closes an untouched "Untitled 1" itself
        done = load(path)
        doc.alive = False
        c4d.documents.open.remove(doc)
        return done

    monkeypatch.setattr(c4d.documents, "LoadFile", load_file)
    handler.open(str(saved))
    assert handler.current_scene() == str(saved)


def test_export_selection_as_work(c4d, doc, tmp_path):
    handler = Cinema4dHandler()
    cube = fake_c4d.BaseObject(name="hero")
    doc.InsertObject(cube)
    with pytest.raises(RuntimeError, match="Nothing is selected"):
        handler.save_selection(str(tmp_path / "hero.c4d"))
    doc.SetActiveObject(cube, c4d.SELECTION_NEW)
    handler.save_selection(str(tmp_path / "hero.c4d"))
    assert "hero" in (tmp_path / "hero.c4d").read_text()
    assert handler.current_scene() is None  # the open document keeps its name


def test_ingest_stamps_and_inventory(c4d, doc, tmp_path):
    handler = Cinema4dHandler()
    scene = tmp_path / "set_v002.c4d"
    scene.write_text("{}")
    xref = handler.ingest(str(scene), "pv-set", 2, "reference")
    assert xref.GetType() == c4d.Oxref and xref[c4d.ID_CA_XREF_FILE] == str(scene)
    abc = tmp_path / "chair_v001.abc"
    abc.write_text("abc")
    gen = handler.ingest(str(abc), "pv-chair", 1, "reference")
    assert gen.GetType() == c4d.Oalembicgenerator and gen.GetName() == "chair_v001"
    fbx = tmp_path / "prop.fbx"
    fbx.write_text("fbx")
    group = handler.ingest(str(fbx), "pv-prop", 4)
    assert group.GetType() == c4d.Onull and [k.GetName() for k in group.kids] == ["prop.fbx_mesh"]

    handler.write_ingest_info(gen, {"mode": "reference", "role": "alembic"})
    assert [(pv, n, handler.node_label(o)) for pv, n, o in handler.iter_input_stamps()] == [
        ("pv-prop", 4, "prop"),
        ("pv-chair", 1, "chair_v001"),
        ("pv-set", 2, "set_v002"),
    ]
    assert handler.ingest_info(gen)["role"] == "alembic" and handler.ingest_info(group) == {}
    assert handler.read_input_paths() == [str(abc), str(scene)]
    assert handler.replace_input(gen, str(tmp_path / "chair_v002.abc"))
    assert gen[c4d.ALEMBIC_PATH].endswith("chair_v002.abc")
    assert not handler.replace_input(group, str(fbx))
    handler.select_nodes([gen])
    assert doc.active == [gen]
    handler.remove_input(group)
    assert [pv for pv, _n, _o in handler.iter_input_stamps()] == ["pv-chair", "pv-set"]
    with pytest.raises(ValueError, match="cannot ingest .ma"):
        handler.ingest(str(tmp_path / "a.ma"), "pv", 1)
    with pytest.raises(ValueError, match="mode"):
        handler.ingest(str(abc), "pv", 1, "merge")
    with pytest.raises(RuntimeError, match="could not merge"):
        handler.ingest(str(tmp_path / "gone.obj"), "pv", 1)
    xref.GetDataInstance().SetString(STAMP_ID, "not json")
    assert [pv for pv, _n, _o in handler.iter_input_stamps()] == ["pv-chair"]


class Wrapper:
    """Like a real c4d object: a new wrapper on every lookup, equal by what it wraps."""

    def __init__(self, obj):
        self.obj = obj

    def __getattr__(self, name):
        return getattr(self.obj, name)

    def __eq__(self, other):
        return self.obj is getattr(other, "obj", other)

    def __hash__(self):
        return id(self.obj)


def test_merge_keeps_the_artists_objects_where_they_are(c4d, doc, tmp_path, monkeypatch):
    alive = []  # every wrapper is kept, so no two of them share an id()

    def wrap(found):
        if found is None:
            return None
        alive.append(Wrapper(found))
        return alive[-1]

    first, after, down = (
        fake_c4d.BaseDocument.GetFirstObject,
        fake_c4d.BaseObject.GetNext,
        fake_c4d.BaseObject.GetDown,
    )
    monkeypatch.setattr(fake_c4d.BaseDocument, "GetFirstObject", lambda d: wrap(first(d)))
    monkeypatch.setattr(fake_c4d.BaseObject, "GetNext", lambda o: wrap(after(o)))
    monkeypatch.setattr(fake_c4d.BaseObject, "GetDown", lambda o: wrap(down(o)))
    cubes = [fake_c4d.BaseObject(name=n) for n in ("Artist_Cube", "Artist_Sphere")]
    for cube in cubes:
        doc.InsertObject(cube)
    fbx = tmp_path / "prop.fbx"
    fbx.write_text("fbx")
    group = Cinema4dHandler().ingest(str(fbx), "pv-prop", 4)
    assert [k.GetName() for k in group.kids] == ["prop.fbx_mesh"]
    assert [o.GetName() for o in doc.objects] == ["prop", "Artist_Sphere", "Artist_Cube"]
    assert all(cube.parent is None for cube in cubes)


def test_stamps_are_saved_in_the_document(c4d, tmp_path):
    handler = Cinema4dHandler()
    abc = tmp_path / "chair.abc"
    abc.write_text("abc")
    handler.ingest(str(abc), "pv-1", 3, "reference")
    saved = tmp_path / "shot_v001.c4d"
    handler.save_as(str(saved))
    handler.open(str(saved))
    assert [(pv, n) for pv, n, _o in handler.iter_input_stamps()] == [("pv-1", 3)]


def test_session_over_the_cinema4d_handler(c4d, project):
    handler = Cinema4dHandler()
    session = Session(project["engine"], handler)
    result = session.new_work(project["category"].id, "shot", "from c4d")
    assert result.ok, result.message
    assert result.work_version.body["file_format"] == ".c4d"
    abc = Path(project["root"]) / "set.abc"
    abc.write_text("abc")
    handler.ingest(str(abc), "pub-set", 1, "reference")
    up = session.increment_version("with set")
    assert up.ok, up.message
    assert up.work_version.body["inputs"] == ["pub-set"]
    assert session.inventory()[0]["nodes"] == ["set"]
    published = session.publish("first")
    assert published.ok, (published.message, published.details)


# -- plugins ---------------------------------------------------------------------------------


def test_every_plugin_loads(registry):
    expected = {
        "validator": {"missing_assets"},
        "extractor": {"source", "alembic", "fbx", "usd"},
        "ingestor": {"source", "alembic", "mesh"},
    }
    for kind, plugin_names in expected.items():
        assert {i.name for i in registry.plugins(kind, "cinema4d")} >= plugin_names


def test_without_c4d_nothing_loads(monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "c4d", None)
    assert builtin_folders("cinema4d") == []


def make(registry, kind, plugin_name, tmp_path, **fields):
    found = registry.get(kind, plugin_name, "cinema4d").plugin()
    settings = found.default_settings()
    settings.update(fields.pop("settings", {}))
    fields.setdefault("name", "shot")
    fields.setdefault("dcc", Cinema4dHandler())
    context = PluginContext(**fields).with_settings(settings)
    out = tmp_path / "publish"
    out.mkdir(parents=True, exist_ok=True)
    return found, context, out


def test_extracts(registry, c4d, tmp_path):
    extractor, context, out = make(registry, "extractor", "source", tmp_path)
    (element,) = extractor.extract(out, context)
    assert element.path == out / "shot.c4d" and element.path.is_file()

    saver = c4d.documents.savers[c4d.FORMAT_ABCEXPORT].options
    extractor, context, out = make(
        registry, "extractor", "alembic", tmp_path, category="Animation", metadata={}
    )
    (element,) = extractor.extract(out, context)
    assert element.path.name == "shot.abc" and element.path.is_file()
    assert (saver[c4d.ABCEXPORT_FRAME_START], saver[c4d.ABCEXPORT_FRAME_END]) == (0, 90)
    assert saver[c4d.ABCEXPORT_SELECTION_ONLY] is False
    extractor, context, out = make(
        registry,
        "extractor",
        "alembic",
        tmp_path,
        category="Model",
        settings={"selected_only": True},
    )
    extractor.extract(out, context)
    assert saver[c4d.ABCEXPORT_FRAME_START] == 7 and saver[c4d.ABCEXPORT_SELECTION_ONLY]

    extractor, context, out = make(registry, "extractor", "fbx", tmp_path)
    (element,) = extractor.extract(out, context)
    assert element.path.name == "shot.fbx"
    extractor, context, out = make(registry, "extractor", "usd", tmp_path)
    (element,) = extractor.extract(out, context)
    assert element.path.name == "shot.usd" and element.path.is_file()
    assert not (out / "shot.usdc").exists()
    del c4d.documents.savers[c4d.FORMAT_USDEXPORT]
    extractor, context, out = make(registry, "extractor", "usd", tmp_path)
    with pytest.raises(PluginFailure, match="USD failed: this Cinema 4D has no .usd exporter"):
        extractor.extract(out, context)
    extractor, context, out = make(registry, "extractor", "source", tmp_path / "x" / "readonly")
    out.rmdir()
    with pytest.raises(PluginFailure, match="Source Scene failed"):
        extractor.extract(out, context)


def test_runner_publishes_every_extract(registry, c4d, tmp_path):
    Cinema4dHandler().save_as(str(tmp_path / "shot_v001.c4d"))
    runner = PublishRunner(registry, "cinema4d")
    outcomes = runner.extract(
        tmp_path / "v001", runner.context(category="Model", name="shot", publish_version=1)
    )
    assert {o.plugin: o.state for o in outcomes} == {
        "source": "ok",
        "alembic": "ok",
        "fbx": "ok",
        "usd": "ok",
    }


def test_missing_assets(registry, c4d, doc, tmp_path):
    validator, context, _out = make(registry, "validator", "missing_assets", tmp_path)
    assert validator.run(context).passed
    owner = fake_c4d.BaseObject(name="ground")
    doc.InsertObject(owner)
    c4d.documents.assets[:] = [
        {"filename": str(tmp_path / "here.png"), "exists": True, "owner": None},
        {"filename": str(tmp_path / "gone.exr"), "exists": False, "owner": owner},
    ]
    result = validator.run(context)
    assert result.message == "1 asset is missing: gone.exr"
    result.select()
    assert doc.active == [owner]

    material = fake_c4d.BaseMaterial("rock")  # a bitmap shader's file is missing
    doc.InsertMaterial(material)
    tag = fake_c4d.BaseTag(owner)
    c4d.documents.assets[:] = [
        {
            "filename": str(tmp_path / "rock.png"),
            "exists": False,
            "owner": fake_c4d.BaseShader(fake_c4d.BaseShader(material)),
        },
        {"filename": str(tmp_path / "moss.png"), "exists": False, "owner": material},
        {"filename": str(tmp_path / "decal.png"), "exists": False, "owner": tag},
        {"filename": str(tmp_path / "lost.png"), "exists": False, "owner": object()},
    ]
    result = validator.run(context)
    result.select()
    assert doc.active == [owner] and doc.active_materials == [material]

    c4d.documents.assets[:] = [  # only an object's asset: the material is let go
        {"filename": str(tmp_path / "gone.exr"), "exists": False, "owner": owner},
    ]
    validator.run(context).select()
    assert doc.active == [owner] and doc.active_materials == []


def test_ingestors(registry, c4d, tmp_path):
    def ingest(name, path, role, mode="import"):
        Path(path).write_text("{}")
        found = registry.get("ingestor", name, "cinema4d").plugin()
        request = IngestRequest("pv-" + name, 2, role, Path(path), mode)
        return run_ingest(found, request, PluginContext(dcc=Cinema4dHandler()))

    ingest("source", tmp_path / "set.c4d", "source", "reference")
    ingest("alembic", tmp_path / "chair.abc", "alembic")
    ingest("mesh", tmp_path / "prop.usd", "usd")
    assert sorted(pv for pv, _n, _o in Cinema4dHandler().iter_input_stamps()) == [
        "pv-alembic",
        "pv-mesh",
        "pv-source",
    ]


# -- the plugin, the main thread and the installer ---------------------------------------------


def test_plugin_registers_the_menu_and_watches_the_document(c4d, doc, monkeypatch):
    assert plugin.register()
    commands = {i: v for i, v in c4d.registered.items() if v[0] == "command"}
    assert [v[1] for v in commands.values()] == [
        "Tik Manager",
        "New Version",
        "Publish Scene",
        "Send to Review",
    ]
    assert plugin.plugin_message(c4d.C4DPL_BUILDMENU, None)
    assert not plugin.plugin_message(42, None)
    attached = []
    monkeypatch.setattr(launch.ATTACH, "attach_on_start", lambda: attached.append(1))
    assert plugin.plugin_message(c4d.C4DPL_PROGRAM_STARTED, None) and attached == [1]
    (submenu,) = [v for k, v in c4d.menu.items if k == c4d.MENURESOURCE_SUBMENU]
    assert submenu.items[0] == (c4d.MENURESOURCE_SUBTITLE, "Tik Manager")
    assert submenu.items[3] == (c4d.MENURESOURCE_COMMAND, "PLUGIN_CMD_1066304")
    # The one id of Tik Manager's own that no plugin had: a new one is registered with Maxon.
    review = plugin.COMMAND_IDS["send_to_review"]
    assert submenu.items[4] == (c4d.MENURESOURCE_COMMAND, f"PLUGIN_CMD_{review}")
    assert review == 1066300 and len(c4d.registered) == 5

    ran = []
    monkeypatch.setattr(launch.ATTACH, "run_action", lambda action, notes=None: ran.append(action))
    commands[1066304][2].Execute(doc)
    commands[review][2].Execute(doc)
    monkeypatch.setattr(launch.ATTACH, "run_action", lambda *a: 1 / 0)
    assert commands[1066303][2].Execute(doc)  # the error is printed, Cinema 4D goes on
    assert ran == ["publish", "send_to_review"]

    notified = []
    monkeypatch.setattr(launch.ATTACH, "notify", lambda: notified.append("notify"))
    monkeypatch.setattr(launch.ATTACH, "scene_replaced", lambda: notified.append("replaced"))
    messages = c4d.registered[launch.MAIN_THREAD_EVENT][2]
    monkeypatch.setitem(plugin._SEEN, "scene", None)
    messages.CoreMessage(c4d.EVMSG_CHANGE, None)
    doc.SetDocumentPath("/shots")
    doc.SetDocumentName("a_v001.c4d")
    messages.CoreMessage(c4d.EVMSG_CHANGE, None)
    messages.CoreMessage(c4d.EVMSG_CHANGE, None)
    # Another document: the held ingests are dropped before the hub hears (TM5-175).
    assert notified == ["replaced", "notify"]


def test_main_thread_queue_runs_on_the_core_message(c4d, monkeypatch):
    main = launch.C4dMainThread()
    c4d.threading.GeIsMainThread = lambda: threading.current_thread() is threading.main_thread()
    out = {}

    def worker():
        out["value"] = main.call(lambda: "done")
        try:
            main.call(lambda: 1 / 0)
        except ZeroDivisionError:
            out["error"] = True

    thread = threading.Thread(target=worker)
    thread.start()
    while thread.is_alive():
        main.drain()
        thread.join(0.01)
    assert out == {"value": "done", "error": True}
    assert c4d.special == [launch.MAIN_THREAD_EVENT, launch.MAIN_THREAD_EVENT]
    assert main.call(lambda: 5) == 5  # on the main thread: runs at once


def test_notes_dialog_and_messages(c4d):
    c4d.answers.append("more detail")
    assert launch._ask_notes("New Version", "Save") == "more detail"
    assert launch._ask_notes("New Version", "Save") is None
    launch._tell("no")
    launch._flash("saved")
    assert c4d.dialogs == ["no"] and c4d.status == ["Tik Manager: saved"]


def test_new_version_from_the_menu(c4d, project, monkeypatch, hubs):
    session = Session(project["engine"], Cinema4dHandler())
    assert session.new_work(project["category"].id, "shot", "start").ok
    monkeypatch.setattr(launch.ATTACH, "ask_notes", lambda title, button: "more")
    monkeypatch.setattr(launch.ATTACH, "flash", lambda message: None)
    assert launch.menu_action("new_version").ok  # the hub's New Version dialog
    assert hubs.dialogs() == ["increment"]
    no_hub = SimpleNamespace(ok=False, message="no hub")
    monkeypatch.setattr(launch.ATTACH, "show_dialog", lambda action: no_hub)
    result = launch.menu_action("new_version")  # no hub: the notes prompt still saves
    assert result.ok and Cinema4dHandler().current_scene().endswith("_v002.c4d")


def test_install_writes_the_plugin(tmp_path):
    plugins = tmp_path / "plugins"
    (path,) = cinema4d_setup.install(str(plugins), str(BRIDGE), "/engine")
    text = Path(path).read_text()
    ast.parse(text, feature_version=(3, 9))
    assert "_tik_plugin.register()" in text and "def PluginMessage" in text
    assert cinema4d_setup.uninstall(str(plugins)) == [str(plugins / "tik_manager5")]
    Path(path).parent.mkdir(parents=True)
    Path(path).write_text("# mine\n")
    assert cinema4d_setup.uninstall(str(plugins)) == []


def test_detect_and_install_cinema4d(tmp_path):
    program_files = tmp_path / "Program Files"
    folder = program_files / "Maxon Cinema 4D 2024"
    folder.mkdir(parents=True)
    (folder / "Cinema 4D.exe").write_text("")
    home = tmp_path / "home"
    appdata = home / "AppData" / "Roaming"
    prefs = appdata / "Maxon" / "Maxon Cinema 4D 2024_A5DBFF93"
    prefs.mkdir(parents=True)
    (appdata / "Maxon" / "Maxon Cinema 4D 2024_A5DBFF93_x").mkdir()  # a backup: not a version
    host = Host(
        system="windows",
        home=home,
        env={"APPDATA": str(appdata)},
        program_files=(program_files,),
        registry=lambda dcc: [],
    )
    (found,) = detect(host, ["cinema4d"])
    assert (found.version, found.python, found.supported) == ("2024", "3.11", True)
    actions = install(host, ["cinema4d"], [found], BRIDGE, "")
    assert [(a.status, a.label) for a in actions] == [("installed", "Cinema 4D 2024")]
    assert (prefs / "plugins" / "tik_manager5" / "tik_manager5.pyp").is_file()
    assert is_installed(host, found)
    removed = uninstall(host, ["cinema4d"], [found], BRIDGE)
    assert [a.status for a in removed] == ["removed"] and not is_installed(host, found)


def test_hub_knows_cinema4d_scenes():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hub"))
    try:
        from tik_manager5_hub import dccs
    finally:
        sys.path.pop(0)
    assert dccs.dcc_for_file("/shots/a_v001.c4d") == "cinema4d"
    resolver = dccs.DccResolver(platform="win32", env=lambda k: None, drives=[])
    assert resolver.patterns("cinema4d") == [r"C:\Program Files\Maxon Cinema 4D *\Cinema 4D.exe"]


def test_install_before_the_first_start_says_to_start_cinema4d(tmp_path):
    program_files = tmp_path / "Program Files"
    folder = program_files / "Maxon Cinema 4D 2025"
    folder.mkdir(parents=True)
    (folder / "Cinema 4D.exe").write_text("")
    appdata = tmp_path / "home" / "AppData" / "Roaming"
    host = Host(
        system="windows",
        home=tmp_path / "home",
        env={"APPDATA": str(appdata)},
        program_files=(program_files,),
        registry=lambda dcc: [],
    )
    (found,) = detect(host, ["cinema4d"])
    (action,) = install(host, ["cinema4d"], [found], BRIDGE, "")
    assert action.status == "skipped" and "start Cinema 4D once" in action.note
