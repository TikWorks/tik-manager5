"""Katana (TM5-97): the handler, the Importomatic, USD and ``.katana`` ingest and their
stamps, the plugins, the shelf and the installer, against a pretend ``Katana`` package
(``fake_katana``)."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tik_bridge import katana_setup
from tik_bridge.handlers import handler_for
from tik_bridge.handlers.katana import IMPORTOMATIC, KatanaHandler
from tik_bridge.katana_setup import launch, startup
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

from . import fake_katana

BRIDGE = Path(__file__).resolve().parents[2] / "bridge"


@pytest.fixture
def graph(monkeypatch):
    found = fake_katana.install(monkeypatch)
    monkeypatch.delenv("TIK_PROJECT_ROOT", raising=False)
    return found


@pytest.fixture
def registry(graph):
    found = PluginRegistry()
    load_plugin_folders(found, builtin_folders("katana"), "katana")
    assert not found.errors, [e.message for e in found.errors]
    return found


def names(graph):
    return [n.getName() for n in graph.nodes[1:]]


def test_handler_basics(graph, tmp_path):
    handler = handler_for("katana")
    assert isinstance(handler, KatanaHandler)
    assert handler.version() == "7.0.4"
    assert handler.current_scene() is None and not handler.is_modified()
    graph.dirty = True
    target = tmp_path / "work" / "light_v001.katana"
    handler.save_as(str(target))
    assert handler.current_scene() == str(target) and not handler.is_modified()
    handler.save()

    copy = tmp_path / "pub" / "light.katana"
    copy.parent.mkdir()
    graph.dirty = True
    handler.save_copy(str(copy))
    assert copy.is_file() and handler.current_scene() == str(target) and handler.is_modified()

    assert handler.get_ranges().to_list() == [1.0, 1.0, 100.0, 100.0]
    handler.set_ranges([1001, 1010, 1090, 1100])
    assert handler.get_ranges().to_list() == [1001.0, 1010.0, 1090.0, 1100.0]
    assert handler.get_current_frame() == 12.0

    with pytest.raises(RuntimeError, match="Nothing is selected"):
        handler.save_selection(str(tmp_path / "sel.katana"))
    graph.selected = [graph.nodes[0]]
    handler.save_selection(str(tmp_path / "sel.katana"))
    assert json.loads((tmp_path / "sel.katana").read_text()) == ["rootNode"]


def test_open_honours_force(graph, tmp_path):
    handler = KatanaHandler()
    saved = tmp_path / "light_v001.katana"
    handler.save_as(str(saved))
    graph.dirty = True
    with pytest.raises(RuntimeError, match="unsaved changes"):
        handler.open(str(saved), force=False)
    handler.open(str(saved))
    assert graph.loads == [str(saved)] and not handler.is_modified()


def test_ingest_stamps_and_inventory(graph, tmp_path):
    handler = KatanaHandler()
    abc = tmp_path / "chair_v001.abc"
    abc.write_text("abc")
    chair = handler.ingest(str(abc), "pv-chair", 1)
    assert chair.getType() == "Alembic_In" and chair.getParent().getType() == "Alembic"
    impo = handler._importomatic()
    assert impo.getName() == IMPORTOMATIC and impo.merged == [("chair_v001", "default")]
    usd = tmp_path / "set_v004.usd"
    usd.write_text("usd")
    stage = handler.ingest(str(usd), "pv-set", 4)
    assert stage.getType() == "UsdIn" and stage.getParameter("fileName").getValue(0) == str(
        usd
    ).replace("\\", "/")

    lookdev = tmp_path / "lookdev_v002.katana"
    graph_nodes = [{"name": "Material", "type": "Material", "params": {}, "parent": None}]
    lookdev.write_text(json.dumps(graph_nodes))
    imported = handler.ingest(str(lookdev), "pv-look", 2)
    assert imported.getType() == "Group" and graph.nodes[-1].getParent() is imported

    handler.write_ingest_info(chair, {"mode": "import", "role": "alembic"})
    assert [(pv, n, node.getName()) for pv, n, node in handler.iter_input_stamps()] == [
        ("pv-chair", 1, "chair_v001_in"),
        ("pv-set", 4, "set_v004"),
        ("pv-look", 2, "lookdev_v002"),
    ]
    assert handler.ingest_info(chair)["role"] == "alembic" and handler.ingest_info(stage) == {}
    assert handler.read_input_paths() == [
        str(Path(str(abc).replace("\\", "/"))),
        str(Path(str(usd).replace("\\", "/"))),
    ]

    newer = tmp_path / "chair_v002.abc"
    assert handler.replace_input(chair, str(newer))
    assert chair.getParameter("abcAsset").getValue(0).endswith("chair_v002.abc")
    assert not handler.replace_input(imported, str(newer))
    handler.select_nodes([stage])
    assert graph.selected == [stage] and handler.node_label(stage) == "set_v004"

    handler.remove_input(chair)  # its Importomatic group goes too
    assert "chair_v001" not in names(graph) and "chair_v001_in" not in names(graph)
    handler.remove_input(stage)
    assert [pv for pv, _n, _node in handler.iter_input_stamps()] == ["pv-look"]
    with pytest.raises(ValueError, match="cannot ingest .obj"):
        handler.ingest(str(tmp_path / "a.obj"), "pv", 1)
    with pytest.raises(ValueError, match="mode"):
        handler.ingest(str(abc), "pv", 1, "merge")
    imported.getParameter("tik_input").setValue("not json", 0)
    assert list(handler.iter_input_stamps()) == []


def test_stamps_are_saved_in_the_project(graph, tmp_path):
    handler = KatanaHandler()
    usd = tmp_path / "set.usd"
    usd.write_text("usd")
    handler.ingest(str(usd), "pv-1", 3)
    saved = tmp_path / "light_v001.katana"
    handler.save_as(str(saved))
    handler.open(str(saved))
    assert [(pv, n) for pv, n, _node in handler.iter_input_stamps()] == [("pv-1", 3)]


def test_session_over_the_katana_handler(graph, project):
    handler = KatanaHandler()
    session = Session(project["engine"], handler)
    result = session.new_work(project["category"].id, "light", "from katana")
    assert result.ok, result.message
    assert result.work_version.body["file_format"] == ".katana"
    assert result.work_version.body["dcc_version"] == "7.0.4"
    usd = Path(project["root"]) / "set.usd"
    usd.write_text("usd")
    handler.ingest(str(usd), "pub-set", 1)
    up = session.increment_version("with set")
    assert up.ok, up.message
    assert up.work_version.body["inputs"] == ["pub-set"]
    published = session.publish("first")
    assert published.ok, (published.message, published.details)


# -- plugins ---------------------------------------------------------------------------------


def test_every_plugin_loads(registry):
    expected = {
        "validator": {"missing_files"},
        "extractor": {"source"},
        "ingestor": {"alembic", "usd", "source"},
    }
    for kind, plugin_names in expected.items():
        assert {i.name for i in registry.plugins(kind, "katana")} >= plugin_names


def test_without_katana_nothing_loads(monkeypatch):
    monkeypatch.setitem(sys.modules, "Katana", None)
    assert builtin_folders("katana") == []


def make(registry, kind, plugin_name, tmp_path, **fields):
    found = registry.get(kind, plugin_name, "katana").plugin()
    settings = found.default_settings()
    settings.update(fields.pop("settings", {}))
    fields.setdefault("name", "light")
    fields.setdefault("dcc", KatanaHandler())
    context = PluginContext(**fields).with_settings(settings)
    out = tmp_path / "publish"
    out.mkdir(parents=True, exist_ok=True)
    return found, context, out


def test_extracts(registry, graph, tmp_path):
    extractor, context, out = make(registry, "extractor", "source", tmp_path)
    (element,) = extractor.extract(out, context)
    assert element.path == out / "light.katana" and element.path.is_file()
    extractor, context, out = make(registry, "extractor", "source", tmp_path / "readonly")
    with pytest.raises(PluginFailure, match="Source Scene failed"):
        extractor.extract(out, context)


def test_runner_publishes_every_extract(registry, graph, tmp_path):
    KatanaHandler().save_as(str(tmp_path / "light_v001.katana"))
    runner = PublishRunner(registry, "katana")
    outcomes = runner.extract(
        tmp_path / "v001", runner.context(category="Lighting", name="light", publish_version=1)
    )
    assert {o.plugin: o.state for o in outcomes} == {"source": "ok"}


def test_missing_files(registry, graph, tmp_path):
    validator, context, _out = make(registry, "validator", "missing_files", tmp_path)
    assert validator.run(context).passed
    handler = KatanaHandler()
    here = tmp_path / "here.abc"
    here.write_text("abc")
    handler.ingest(str(here), "a", 1)
    handler.ingest(str(tmp_path / "gone.usd"), "b", 1)
    result = validator.run(context)
    assert result.message == "1 file is missing: gone.usd" and result.items == ("gone",)
    result.select()
    assert [n.getName() for n in graph.selected] == ["gone"]


def test_ingestors(registry, graph, tmp_path):
    def ingest(name, path, role):
        Path(path).write_text("[]")
        found = registry.get("ingestor", name, "katana").plugin()
        request = IngestRequest("pv-" + name, 2, role, Path(path), "import")
        return run_ingest(found, request, PluginContext(dcc=KatanaHandler()))

    ingest("alembic", tmp_path / "chair.abc", "alembic")
    ingest("usd", tmp_path / "set.usda", "usd")
    ingest("source", tmp_path / "look.katana", "source")
    assert [pv for pv, _n, _node in KatanaHandler().iter_input_stamps()] == [
        "pv-alembic",
        "pv-usd",
        "pv-source",
    ]


# -- the shelf and the installer -------------------------------------------------------------------


def test_callbacks_and_shelf_actions(graph, monkeypatch):
    startup.install()
    assert [kind for kind, _fn in graph.callbacks] == ["onSceneLoad", "onSceneSave", "onNewScene"]
    notified = []
    monkeypatch.setattr(launch.ATTACH, "notify", lambda: notified.append("notify"))
    monkeypatch.setattr(launch.ATTACH, "scene_replaced", lambda: notified.append("replaced"))
    graph.callbacks[1][1](objectHash=None, filename="a.katana")  # a save: what it holds stays
    assert notified == ["notify"]
    notified.clear()
    graph.callbacks[0][1](objectHash=None, filename="b.katana")  # a load (TM5-175)
    graph.callbacks[2][1](objectHash=None)  # a new project
    assert notified == ["replaced", "notify", "replaced", "notify"]

    ran = []
    monkeypatch.setattr(launch.ATTACH, "run_action", lambda action, notes=None: ran.append(action))
    scripts = katana_setup.shelf_scripts()
    assert sorted(scripts) == [
        "1_show_hub.py",
        "2_new_version.py",
        "3_publish.py",
        "4_send_to_review.py",
    ]
    exec(scripts["3_publish.py"], {})  # what Katana runs on a click
    exec(scripts["4_send_to_review.py"], {})
    assert ran == ["publish", "send_to_review"]
    monkeypatch.setattr(launch.ATTACH, "run_action", lambda *a: 1 / 0)
    exec(scripts["2_new_version.py"], {})  # the error is printed, Katana goes on


def test_new_version_from_the_shelf(graph, project, monkeypatch, hubs):
    session = Session(project["engine"], KatanaHandler())
    assert session.new_work(project["category"].id, "light", "start").ok
    monkeypatch.setattr(launch.ATTACH, "ask_notes", lambda title, button: "more")
    monkeypatch.setattr(launch.ATTACH, "flash", lambda message: None)
    assert launch.menu_action("new_version").ok  # the hub's New Version dialog
    assert hubs.dialogs() == ["increment"]
    no_hub = SimpleNamespace(ok=False, message="no hub")
    monkeypatch.setattr(launch.ATTACH, "show_dialog", lambda action: no_hub)
    result = launch.menu_action("new_version")  # no hub: the notes prompt still saves
    assert result.ok and KatanaHandler().current_scene().endswith("_v002.katana")


def test_install_writes_init_and_shelf(tmp_path):
    folder = tmp_path / ".katana"
    folder.mkdir()
    (folder / "init.py").write_text("# Tik Manager 4 [Start]\nimport tm4\n# Tik Manager 4 [End]\n")
    init, shelf = katana_setup.install(str(folder), str(BRIDGE), "/engine")
    text = Path(init).read_text()
    ast.parse(text, feature_version=(3, 9))
    assert "import tm4" in text and "_tik_startup.install()" in text
    for script in Path(shelf).iterdir():
        ast.parse(script.read_text(), feature_version=(3, 9))
    katana_setup.install(str(folder), str(BRIDGE), "/engine")
    assert Path(init).read_text().count("[Start]") == 2  # TM4's and one of ours
    assert set(katana_setup.uninstall(str(folder))) == {init, shelf}
    assert "_tik_startup" not in Path(init).read_text() and "import tm4" in Path(init).read_text()


def test_detect_and_install_katana(tmp_path):
    pf = tmp_path / "C" / "Program Files"
    folder = pf / "Katana7.0v4" / "bin"
    folder.mkdir(parents=True)
    (folder / "katanaBin.exe").write_text("")
    (folder / "python310.dll").write_text("")
    home = tmp_path / "Users" / "artist"
    host = Host(system="windows", home=home, program_files=(pf,), registry=lambda dcc: [])
    (found,) = detect(host, ["katana"])
    assert (found.version, found.python, found.python_from) == ("7.0v4", "3.10", "files")
    actions = install(host, ["katana"], [found], BRIDGE, "")
    assert [a.status for a in actions] == ["installed"]
    assert (home / ".katana" / "Shelves" / "tik_manager5" / "3_publish.py").is_file()
    assert is_installed(host, found)
    removed = uninstall(host, ["katana"], [found], BRIDGE)
    assert [a.status for a in removed] == ["removed"] and not is_installed(host, found)


def test_hub_knows_katana_projects():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hub"))
    try:
        from tik_manager5_hub import dccs
    finally:
        sys.path.pop(0)
    assert dccs.dcc_for_file("C:/art/light_v001.katana") == "katana"
