"""Krita (TM5-97): the handler, the file-layer ingest and its stamps, the plugins, the
extension and the installer, against a pretend ``krita`` module (``fake_krita``)."""

from __future__ import annotations

import ast
import json
import sys
import types
from pathlib import Path

import pytest

from tik_bridge import krita_setup
from tik_bridge.handlers import handler_for
from tik_bridge.handlers.krita import KritaHandler, merged_svg
from tik_bridge.krita_setup import extension, launch
from tik_bridge.plugins import builtin_folders
from tik_bridge.session import Session
from tik_manager5.integrations import Host, detect
from tik_manager5.integrations.install import install, is_installed, uninstall
from tik_manager5.plugins import (
    IngestRequest,
    PluginContext,
    PluginFailure,
    PluginRegistry,
    PluginSkipped,
    PublishRunner,
    load_plugin_folders,
    run_ingest,
)

from .fake_krita import Node, make_krita

BRIDGE = Path(__file__).resolve().parents[2] / "bridge"


@pytest.fixture
def krita(monkeypatch):
    module = make_krita()
    monkeypatch.setitem(sys.modules, "krita", module)
    monkeypatch.delenv("TIK_PROJECT_ROOT", raising=False)
    return module.Krita.instance()


@pytest.fixture
def registry(krita):
    found = PluginRegistry()
    load_plugin_folders(found, builtin_folders("krita"), "krita")
    assert not found.errors, [e.message for e in found.errors]
    return found


def test_handler_basics(krita, tmp_path):
    handler = handler_for("krita")
    assert isinstance(handler, KritaHandler)
    assert handler.version() == "5.2.6"
    assert handler.current_scene() is None and handler.get_resolution() is None
    with pytest.raises(RuntimeError, match="No document"):
        handler.save_as(str(tmp_path / "a.kra"))
    doc = krita.new_document()
    doc.setModified(True)
    assert handler.is_modified()
    target = tmp_path / "work" / "paint_v001.kra"
    handler.save_as(str(target))
    assert handler.current_scene() == str(target) and not handler.is_modified()
    assert doc.batch == [True, False]  # no dialogs while saving
    handler.save()
    with pytest.raises(RuntimeError, match="could not save"):
        handler.save_as(str(tmp_path / "readonly.kra"))
    assert handler.get_resolution() == (1920, 1080)

    copy = tmp_path / "pub" / "paint.kra"
    copy.parent.mkdir()
    handler.save_copy(str(copy))
    assert copy.is_file() and handler.current_scene() == str(target)
    assert krita.clones[-1].closed

    thumb = handler.thumbnail(str(tmp_path / "t.jpg"), 220, 124)
    assert Path(thumb).read_bytes() == b"thumb 220x124"

    assert handler.get_fps() == 24.0 and handler.get_current_frame() == 7.0
    handler.set_fps(25)
    handler.set_ranges([1001, 1010, 1090, 1100])
    assert handler.get_ranges().to_list() == [1001.0, 1010.0, 1090.0, 1100.0]
    assert handler.apply_metadata({"fps": 30, "start_frame": 1, "end_frame": 48})
    assert doc.fps == 30 and doc.clip == [1, 48]


def test_open_honours_force(krita, tmp_path):
    handler = KritaHandler()
    path = tmp_path / "paint.kra"
    path.write_text("kra")
    first = krita.new_document("paint.kra", str(path))
    first.setModified(True)
    handler.open(str(path), force=False)  # already open: brought to the front
    assert krita.documents() == [first] and not first.closed
    handler.open(str(path))  # force: the open copy is closed, changes dropped
    assert first.closed and krita.activeDocument().fileName() == str(path)
    with pytest.raises(RuntimeError, match="could not open"):
        handler.open(str(tmp_path / "missing.kra"))


def test_exports(krita, tmp_path):
    doc = krita.new_document()
    handler = KritaHandler()
    handler.export_image(str(tmp_path / "a.png"), {"compression": 6, "alpha": True})
    assert json.loads((tmp_path / "a.png").read_text()) == {"compression": 6, "alpha": True}
    with pytest.raises(RuntimeError, match="could not export readonly.png"):
        handler.export_image(str(tmp_path / "readonly.png"), {})
    with pytest.raises(ValueError, match="no visible vector layer"):
        handler.export_svg(str(tmp_path / "a.svg"))
    group = Node(doc, "lines", "grouplayer")
    doc.root.addChildNode(group, None)
    group.addChildNode(Node(doc, "ink", "vectorlayer", svg="<svg a='1'><path d='M0'/></svg>"), None)
    hidden = Node(doc, "old", "vectorlayer", svg="<svg><circle/></svg>")
    hidden._visible = False
    doc.root.addChildNode(hidden, None)
    handler.export_svg(str(tmp_path / "a.svg"))
    text = (tmp_path / "a.svg").read_text()
    assert "<path d='M0'/>" in text and "circle" not in text
    assert 'width="960.0" height="540.0" viewBox="0 0 960.0 540.0"' in text  # 144 dpi in pt
    assert merged_svg(["<svg>x</svg>", "<svg>y</svg>"], 1, 2).count("\n") == 4


def test_ingest_stamps_and_inventory(krita, tmp_path):
    handler = KritaHandler()
    with pytest.raises(RuntimeError, match="No document"):
        handler.ingest(str(tmp_path / "a.png"), "pv", 1)
    doc = krita.new_document()
    doc.color = ("RGBA", "F16", "linear.icc")
    plate = tmp_path / "plate_v001.exr"
    plate.write_text("exr")
    linked = handler.ingest(str(plate), "pv-plate", 1, "reference")
    assert linked.type() == "filelayer" and linked.path() == str(plate)
    imported = handler.ingest(str(plate), "pv-paint", 2, "import")
    assert imported.type() == "paintlayer"
    assert imported.pixels[0].data() == b"pixels F16 1920x1080"  # in the document's space
    assert len(krita.docs) == 1  # the source document was closed again
    with pytest.raises(RuntimeError, match="could not read gone.png"):
        handler.ingest(str(tmp_path / "gone.png"), "pv", 1, "import")
    handler.write_ingest_info(linked, {"mode": "reference", "role": "image"})
    assert [(pv, n, node.name()) for pv, n, node in handler.iter_input_stamps()] == [
        ("pv-plate", 1, "plate_v001"),
        ("pv-paint", 2, "plate_v001"),
    ]
    assert handler.ingest_info(linked)["mode"] == "reference"
    assert handler.ingest_info(imported) == {}
    assert handler.read_input_paths() == [str(plate)]
    newer = tmp_path / "plate_v002.exr"
    assert handler.replace_input(linked, str(newer)) and linked.path() == str(newer)
    assert linked.scalingMethod() == "None"
    assert not handler.replace_input(imported, str(newer))
    handler.select_nodes([linked])
    assert doc.active is linked
    handler.remove_input(imported)
    assert [pv for pv, _n, _node in handler.iter_input_stamps()] == ["pv-plate"]
    linked.remove()  # the artist deletes it
    assert list(handler.iter_input_stamps()) == []
    with pytest.raises(ValueError, match="mode"):
        handler.ingest(str(plate), "pv", 1, "merge")


def test_stamps_are_saved_in_the_document(krita, tmp_path):
    doc = krita.new_document()
    handler = KritaHandler()
    plate = tmp_path / "plate.png"
    plate.write_text("png")
    node = handler.ingest(str(plate), "pv-1", 3)
    assert json.loads(doc.annotations["tik_inputs"][1])[node.uniqueId().strip("{}")] == {
        "id": "pv-1",
        "number": 3,
    }
    handler.save_as(str(tmp_path / "a.kra"))
    assert json.loads((tmp_path / "a.kra").read_text())["annotations"] == ["tik_inputs"]
    handler.remove_input(node)
    assert "tik_inputs" not in doc.annotations  # nothing left to keep
    doc.annotations["tik_inputs"] = ("x", b"not json")
    assert handler._inputs() == {}


def test_session_over_the_krita_handler(krita, project):
    krita.new_document()
    handler = KritaHandler()
    session = Session(project["engine"], handler)
    result = session.new_work(project["category"].id, "paint", "from krita")
    assert result.ok, result.message
    assert result.work_version.body["file_format"] == ".kra"
    assert result.work_version.body["dcc_version"] == "5.2.6"
    plate = Path(project["root"]) / "plate.png"
    plate.write_text("png")
    handler.ingest(str(plate), "pub-plate", 1)
    up = session.increment_version("with plate")
    assert up.ok, up.message
    assert up.work_version.body["inputs"] == ["pub-plate"]
    published = session.publish("first")
    assert published.ok, (published.message, published.details)

    # Import and Reference, over nodes that cannot be hashed.
    version = published.publish_version.id
    for mode in ("reference", "import"):
        came_in = session.ingest(version, mode)
        assert came_in.ok, came_in.message
    ways = [(n.type(), handler.ingest_info(n)["mode"]) for n in session._stamped(version)]
    assert ways == [("filelayer", "reference"), ("paintlayer", "import")]


# -- plugins ---------------------------------------------------------------------------------


def test_every_plugin_loads(registry):
    expected = {
        "validator": {"missing_files"},
        "extractor": {"source", "image", "psd", "svg"},
        "ingestor": {"source", "image", "psd"},
    }
    for kind, names in expected.items():
        assert {i.name for i in registry.plugins(kind, "krita")} >= names


def test_without_krita_nothing_loads(monkeypatch):
    monkeypatch.setitem(sys.modules, "krita", None)
    assert builtin_folders("krita") == []


def make(registry, kind, plugin_name, tmp_path, **fields):
    plugin = registry.get(kind, plugin_name, "krita").plugin()
    settings = plugin.default_settings()
    settings.update(fields.pop("settings", {}))
    fields.setdefault("name", "paint")
    fields.setdefault("dcc", KritaHandler())
    context = PluginContext(**fields).with_settings(settings)
    out = tmp_path / "publish"
    out.mkdir(exist_ok=True)
    return plugin, context, out


def test_extracts(registry, krita, tmp_path):
    krita.new_document()
    plugin, context, out = make(registry, "extractor", "source", tmp_path)
    (element,) = plugin.extract(out, context)
    assert element.path == out / "paint.kra" and element.path.is_file()

    plugin, context, out = make(registry, "extractor", "image", tmp_path)
    (element,) = plugin.extract(out, context)
    assert element.path == out / "paint.png"
    assert json.loads(element.path.read_text())["compression"] == 6
    for fmt, key, value in (
        ("jpg", "quality", 90),
        ("tif", "flatten", True),
        ("tga", "compression", 1),
        ("webp", "lossless", False),
    ):
        plugin, context, out = make(
            registry, "extractor", "image", tmp_path, settings={"file_format": fmt}
        )
        (element,) = plugin.extract(out, context)
        assert json.loads(element.path.read_text())[key] == value, fmt

    plugin, context, out = make(registry, "extractor", "psd", tmp_path)
    assert plugin.extract(out, context)[0].path == out / "paint.psd"
    plugin, context, out = make(registry, "extractor", "svg", tmp_path)
    with pytest.raises(PluginSkipped, match="No visible vector layer"):
        plugin.extract(out, context)

    plugin, context, out = make(registry, "extractor", "psd", tmp_path, name="readonly")
    with pytest.raises(PluginFailure, match="PSD failed: Krita could not export"):
        plugin.extract(out, context)


def test_runner_publishes_every_extract(registry, krita, tmp_path):
    krita.new_document()
    KritaHandler().save_as(str(tmp_path / "paint_v001.kra"))
    runner = PublishRunner(registry, "krita")
    outcomes = runner.extract(
        tmp_path / "v001", runner.context(category="Concept", name="paint", publish_version=1)
    )
    states = {o.plugin: o.state for o in outcomes}
    assert states == {"source": "ok", "image": "ok", "psd": "ok", "svg": "skipped"}


def test_missing_files(registry, krita, tmp_path):
    krita.new_document()
    plugin, context, _out = make(registry, "validator", "missing_files", tmp_path)
    assert plugin.run(context).passed
    handler = KritaHandler()
    here = tmp_path / "here.png"
    here.write_text("png")
    handler.ingest(str(here), "a", 1)
    gone = handler.ingest(str(here), "b", 1)
    gone.setProperties(str(tmp_path / "gone.png"), "None", "Bicubic")
    result = plugin.run(context)
    assert result.message == "1 file is missing: gone.png" and result.items == ("here",)
    result.select()
    assert krita.activeDocument().active.name() == "here"


def test_ingestors(registry, krita, tmp_path):
    krita.new_document()

    def ingest(name, path, mode):
        Path(path).write_text("data")
        plugin = registry.get("ingestor", name, "krita").plugin()
        request = IngestRequest("pv-1", 2, name, Path(path), mode)
        return run_ingest(plugin, request, PluginContext(dcc=KritaHandler()))

    ingest("image", tmp_path / "plate.png", "reference")
    ingest("source", tmp_path / "sketch.kra", "import")
    ingest("psd", tmp_path / "matte.psd", "reference")
    kinds = [(n.name(), n.type()) for n in KritaHandler().nodes()[1:]]
    assert kinds == [("plate", "filelayer"), ("sketch", "paintlayer"), ("matte", "filelayer")]
    psd = registry.get("ingestor", "psd", "krita").plugin()
    assert "source" in psd.roles  # Photoshop's source publishes come in too


# -- the menu, the extension and the installer -------------------------------------------------


def test_extension_menu_and_events(krita, monkeypatch):
    menus = []

    class Bar:
        def addMenu(self, title):  # noqa: N802
            menu = types.SimpleNamespace(title=title, actions=[])
            menu.addAction = menu.actions.append
            menus.append(menu)
            return menu

    monkeypatch.setattr(krita.window, "qwindow", lambda: types.SimpleNamespace(menuBar=Bar))
    extension.register()
    (ext,) = krita.extensions
    assert krita.notifier().active
    ext.createActions(krita.window)
    assert [a.name for a in krita.window.actions] == [
        "tik_manager5_show_hub",
        "tik_manager5_new_version",
        "tik_manager5_publish",
        "tik_manager5_send_to_review",
    ]
    assert menus[0].title == "Tik Manager" and len(menus[0].actions) == 4

    ran = []
    monkeypatch.setattr(launch.ATTACH, "run_action", lambda action, notes=None: ran.append(action))
    krita.window.actions[2].triggered.emit(False)
    krita.window.actions[3].triggered.emit(False)
    assert ran == ["publish", "send_to_review"]
    monkeypatch.setattr(launch.ATTACH, "run_action", lambda *a: 1 / 0)
    krita.window.actions[1].triggered.emit(False)  # an error is printed, Krita goes on

    notified = []
    monkeypatch.setattr(launch.ATTACH, "notify", lambda: notified.append("notify"))
    monkeypatch.setattr(launch.ATTACH, "scene_replaced", lambda: notified.append("replaced"))
    krita.notifier().imageSaved.emit("a.kra")  # what the document holds stays
    assert notified == ["notify"]
    notified.clear()
    krita.notifier().imageCreated.emit(None)  # a new or opened document (TM5-175)
    krita.notifier().imageClosed.emit("a.kra")
    assert notified == ["replaced", "notify", "replaced", "notify"]


def test_the_handlers_own_documents_keep_the_held_ingests(krita, monkeypatch, tmp_path):
    # An Import opens and closes its source, a Source extract closes its copy: Krita's
    # notifier reports both, but the open document is the same one.
    monkeypatch.setattr(krita.window, "qwindow", lambda: None)
    extension.register()
    notified = []
    monkeypatch.setattr(launch.ATTACH, "notify", lambda: notified.append("notify"))
    monkeypatch.setattr(launch.ATTACH, "scene_replaced", lambda: notified.append("replaced"))
    krita.new_document()
    handler = KritaHandler()
    plate = tmp_path / "plate.png"
    plate.write_text("png")
    handler.ingest(str(plate), "pv-a", 1, "import")
    handler.ingest(str(plate), "pv-b", 1, "import")
    handler.save_copy(str(tmp_path / "copy.kra"))
    assert "replaced" not in notified
    krita.openDocument(str(plate))  # the artist opens another document
    assert notified[-2:] == ["replaced", "notify"]


def test_new_version_from_the_menu(krita, project, monkeypatch, hubs):
    krita.new_document()
    session = Session(project["engine"], KritaHandler())
    assert session.new_work(project["category"].id, "paint", "start").ok
    monkeypatch.setattr(launch.ATTACH, "ask_notes", lambda title, button: "more")
    flashed = []
    monkeypatch.setattr(launch.ATTACH, "flash", flashed.append)
    assert launch.menu_action("new_version").ok  # the hub's New Version dialog
    assert hubs.dialogs() == ["increment"]
    no_hub = types.SimpleNamespace(ok=False, message="no hub")
    monkeypatch.setattr(launch.ATTACH, "show_dialog", lambda action: no_hub)
    result = launch.menu_action("new_version")  # no hub: the notes prompt still saves
    assert result.ok and Path(KritaHandler().current_scene()).name.endswith("_v002.kra")
    assert flashed
    assert launch.call_in_main(lambda: 42) == 42


def test_install_writes_the_plugin_and_enables_it(tmp_path):
    pykrita = tmp_path / "krita" / "pykrita"
    kritarc = tmp_path / "kritarc"
    kritarc.write_text("[General]\nfoo=1\n\n[python]\nenable_other=true\n")
    paths = krita_setup.install(str(pykrita), str(BRIDGE), "/engine", str(kritarc))
    desktop, init, _rc = (Path(p) for p in paths)
    assert "X-KDE-Library=tik_manager5_menu" in desktop.read_text()
    text = init.read_text()
    ast.parse(text, feature_version=(3, 9))
    assert repr(str(BRIDGE).replace("\\", "/")) in text and "extension.register()" in text
    lines = kritarc.read_text().splitlines()
    assert lines[lines.index("[python]") + 1] == "enable_tik_manager5_menu=true"
    assert "foo=1" in lines and "enable_other=true" in lines
    krita_setup.install(str(pykrita), str(BRIDGE), "/engine", str(kritarc))
    assert kritarc.read_text().count("enable_tik_manager5") == 1
    fresh = tmp_path / "new" / "kritarc"
    krita_setup.enable(str(fresh))
    assert fresh.read_text() == "[python]\nenable_tik_manager5_menu=true\n"


def test_detect_and_install_krita(tmp_path):
    pf = tmp_path / "C" / "Program Files"
    folder = pf / "Krita (x64)" / "bin"
    folder.mkdir(parents=True)
    (folder / "krita.exe").write_text("")
    (folder / "python310.dll").write_text("")
    home = tmp_path / "Users" / "artist"
    host = Host(
        system="windows",
        home=home,
        env={"APPDATA": str(home / "Roaming"), "LOCALAPPDATA": str(home / "Local")},
        program_files=(pf,),
        registry=lambda dcc: [],
    )
    (found,) = detect(host, ["krita"])
    assert (found.python, found.python_from, found.label) == ("3.10", "files", "Krita")
    actions = install(host, ["krita"], [found], BRIDGE, "")
    assert [(a.label, a.status) for a in actions] == [("Krita", "installed")]
    assert (home / "Roaming" / "krita" / "pykrita" / "tik_manager5_menu.desktop").is_file()
    assert "enable_tik_manager5_menu=true" in (home / "Local" / "kritarc").read_text()
    assert is_installed(host, found)
    removed = uninstall(host, ["krita"], [found], BRIDGE)
    assert [a.status for a in removed] == ["removed"] and not is_installed(host, found)
    assert "enable_tik_manager5" not in (home / "Local" / "kritarc").read_text()


def test_hub_knows_krita_documents():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hub"))
    try:
        from tik_manager5_hub import dccs
    finally:
        sys.path.pop(0)
    assert dccs.dcc_for_file("C:/art/paint.kra") == "krita"
