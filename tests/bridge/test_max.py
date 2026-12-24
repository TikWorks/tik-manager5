"""3ds Max attached to the hub (TM5-49): the handler, the built-in validators, extractors
and ingestors, the macros and menus, the launcher and ``tik dcc install``, against the
scripted fake ``pymxs`` in ``fake_pymxs``."""

from __future__ import annotations

import ast
import os
import sys
import types
from pathlib import Path

import pytest

from tik_bridge.handlers import handler_for
from tik_bridge.handlers.max import STAMP_ID_PROP, MaxHandler
from tik_bridge.max_setup import launch, menu, startup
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

from .fake_pymxs import Base, Bitmap, make_pymxs

BRIDGE = Path(__file__).resolve().parents[2] / "bridge"

EXPECTED = {
    "validator": {"fps", "frame_range", "missing_files", "unique_names"},
    "extractor": {"source", "alembic", "fbx", "usd", "stl", "preview"},
    "ingestor": {"source", "alembic", "fbx", "usd", "stl"},
}


def use(monkeypatch, year=2025):
    module = make_pymxs(year)
    monkeypatch.setitem(sys.modules, "pymxs", module)
    monkeypatch.delenv("TIK_PROJECT_ROOT", raising=False)
    rt = module.runtime
    rt.fits = []

    def fit(source, path, width, height, fill):  # the real one needs Qt, as 3ds Max has
        rt.fits.append((Path(path).name, (width, height), fill))
        Path(path).write_bytes(Path(source).read_bytes())

    monkeypatch.setattr("tik_bridge.handlers.max.fit_image", fit)
    return rt


@pytest.fixture
def rt(monkeypatch):
    return use(monkeypatch)


@pytest.fixture
def registry(rt):
    found = PluginRegistry()
    load_plugin_folders(found, builtin_folders("3dsmax"), "3dsmax")
    assert not found.errors, [e.message for e in found.errors]
    return found


def make(registry, kind, name, tmp_path, **fields):
    plugin = registry.get(kind, name, "3dsmax").plugin()
    settings = plugin.default_settings()
    settings.update(fields.pop("settings", {}))
    fields.setdefault("name", "hero")
    fields.setdefault("dcc", MaxHandler())
    context = PluginContext(**fields).with_settings(settings)
    out = tmp_path / "publish"
    out.mkdir(exist_ok=True)
    return plugin, context, out


def scene(rt):
    body = rt.add("hero_body")
    rt.add("hero_eyes", parent=body)
    chair = rt.add("chair")
    rt.layers.setdefault("props", type(rt.layers["0"])("props")).addNode(chair)
    rt.add("proxy", hidden=True)
    rt.add("shotCam", kind="camera")
    rt.add("shotCam.Target", kind="target")
    rt.select([body])  # the artist's selection
    return body


# -- the handler ---------------------------------------------------------------------------


def test_handler_basics(rt, tmp_path):
    handler = handler_for("3dsmax")
    assert isinstance(handler, MaxHandler) and isinstance(handler_for("Max"), MaxHandler)
    assert handler.dcc_version == "2025"
    assert handler.current_scene() is None
    target = tmp_path / "shot" / "hero_v001.max"
    assert handler.save_as(str(target)) == str(target)
    assert handler.current_scene() == str(target)
    rt.dirty = True
    with pytest.raises(RuntimeError, match="unsaved"):
        handler.open(str(target), force=False)
    handler.open(str(target))
    assert rt.calls[-1] == ("loadMaxFile", str(target))

    # TM4's get_ranges returned None; this returns the range.
    assert handler.get_ranges().to_list() == [0.0, 0.0, 100.0, 100.0]
    handler.set_ranges([1001, 1001, 1100, 1100])
    assert (rt.animationRange.start.frame, rt.animationRange.end.frame) == (1001, 1100)
    handler.set_fps(25)
    assert rt.frameRate == 25 and handler.get_ranges().start == 1001
    assert handler.get_current_frame() == 12.0
    handler.set_resolution(2048, 858)
    assert handler.get_resolution() == (2048, 858)


def test_thumbnail_fills_the_frame_without_the_viewports_label(rt, tmp_path):
    path = tmp_path / "thumb.jpg"
    assert MaxHandler().capture_thumbnail(str(path), 220, 124)
    assert path.read_bytes() == b"image"
    assert rt.fits == [("thumb.jpg", (220, 124), True)]
    assert [p.name for p in tmp_path.iterdir()] == ["thumb.jpg"]  # the raw grab is gone
    assert rt.overlays == [(False, False)]
    assert rt.ViewportButtonMgr.EnableButtons and rt.ViewCubeOps.Visibility  # put back
    # Put back after a failure too, and a cube the artist hides stays hidden.
    rt.ViewCubeOps.Visibility = False
    good, rt.save = rt.save, None
    assert MaxHandler().capture_thumbnail(str(path), 220, 124) is False
    rt.save = good
    assert rt.ViewportButtonMgr.EnableButtons and not rt.ViewCubeOps.Visibility
    rt.net_server = True
    assert MaxHandler().capture_thumbnail(str(path), 220, 124) is False


def test_ingest_stamps_and_inventory(rt, tmp_path):
    handler = MaxHandler()
    (abc,) = handler.ingest(str(tmp_path / "anim.abc"), "pv-1", 1)
    xrefs = handler.ingest(str(tmp_path / "set.max"), "pv-2", 2)
    (merged,) = handler.ingest(str(tmp_path / "prop.max"), "pv-3", 3, "import")
    (fbx,) = handler.ingest(str(tmp_path / "rig.fbx"), "pv-4", 4)
    (usd,) = handler.ingest(str(tmp_path / "city.usdc"), "pv-5", 5)
    assert [n.name for n in xrefs] == ["box01", "box02"]
    assert merged.name == "set_root" and [c.name for c in merged.children] == ["chair"]
    assert abc.layer.name == "anim" and abc.children[0].layer.name == "anim"
    assert "FBXIMP" in [c[2] for c in rt.calls if c[0] == "importFile"]
    assert ("Mode", "create") in rt.fbx_import
    assert rt.AlembicImport.values["FitTimeRange"] is False
    assert rt.calls[-1][2] == {"Materials": True}  # TimeMode is an exporter value
    stamps = [(pv, number) for pv, number, _node in handler.iter_input_stamps()]
    assert stamps == [
        ("pv-1", 1),
        ("pv-2", 2),
        ("pv-2", 2),
        ("pv-3", 3),
        ("pv-4", 4),
        ("pv-5", 5),
    ]
    assert usd.props[STAMP_ID_PROP] == "pv-5"

    handler.write_ingest_info(abc, {"role": "alembic", "mode": "import"})
    assert handler.ingest_info(abc) == {"role": "alembic", "mode": "import"}
    assert handler.ingest_info(fbx) == {}
    rt.xref_files.append(str(tmp_path / "bg.max"))
    assert handler.read_input_paths() == [
        str(tmp_path / "bg.max"),
        str(tmp_path / "anim.abc"),
        str(tmp_path / "set.max"),
    ]

    # Caches and XRef objects repath in place; merged and imported nodes cannot.
    assert handler.replace_input(abc, str(tmp_path / "v2" / "anim.abc"))
    assert abc.children[0].baseObject.source.endswith("v2/anim.abc")
    assert handler.replace_input(xrefs[0], str(tmp_path / "v3" / "set.max"))
    assert xrefs[0].baseObject.filename.endswith("v3/set.max")
    # An XRef object parented under an XRef stamp keeps reading its own file.
    child = rt.add("lamp", parent=xrefs[0], base=Base("XRefObject", filename="/o/lamp.max"))
    assert handler.replace_input(xrefs[0], str(tmp_path / "v4" / "set.max"))
    assert xrefs[0].baseObject.filename.endswith("v4/set.max")
    assert child.baseObject.filename == "/o/lamp.max"
    # An XRef object from the same file under the stamp follows it (XRef'd hierarchies).
    leg = rt.add(
        "leg", parent=xrefs[0], base=Base("XRefObject", filename=str(tmp_path / "v4" / "set.max"))
    )
    assert handler.replace_input(xrefs[0], str(tmp_path / "v5" / "set.max"))
    assert xrefs[0].baseObject.filename.endswith("v5/set.max")
    assert leg.baseObject.filename.endswith("v5/set.max")
    assert child.baseObject.filename == "/o/lamp.max"
    # An Alembic from another file parented under an Alembic stamp keeps its own file.
    other = rt.add("other", parent=abc, base=Base("AlembicObject", source="/o/other.abc"))
    assert handler.replace_input(abc, str(tmp_path / "v3" / "anim.abc"))
    assert abc.children[0].baseObject.source.endswith("v3/anim.abc")
    assert other.baseObject.source == "/o/other.abc"
    rt.delete(other)
    assert handler.replace_input(merged, "/x.max") is False
    assert handler.replace_input(abc, "/x.max") is False  # never an Alembic at a .max
    assert abc.children[0].baseObject.source.endswith("v3/anim.abc")

    # A merged .max keeps the XRef and Alembic objects it holds pointing at their files.
    cache = rt.add("cache", parent=merged, base=Base("AlembicObject", source="/c/anim.abc"))
    prop = rt.add("prop", parent=merged, base=Base("XRefObject", filename="/o/prop.max"))
    handler.write_ingest_info(merged, {"role": "source", "mode": "import"})
    assert handler.replace_input(merged, str(tmp_path / "v2" / "prop.max")) is False
    assert cache.baseObject.source == "/c/anim.abc"
    assert prop.baseObject.filename == "/o/prop.max"

    handler.select_nodes([merged])
    assert [n.name for n in rt.selection] == ["set_root", "chair", "cache", "prop"]
    handler.select_nodes([merged, rt.getNodeByName("chair"), merged])  # each node once
    assert [n.name for n in rt.selection] == ["set_root", "chair", "cache", "prop"]
    handler.remove_input(merged)
    assert rt.getNodeByName("chair") is None and rt.selection == []

    with pytest.raises(ValueError, match="mode"):
        handler.ingest(str(tmp_path / "a.max"), "x", 1, mode="sublayer")
    with pytest.raises(ValueError, match=r"\.obj"):
        handler.ingest(str(tmp_path / "a.obj"), "x", 1)
    rt.fail = "STL_Import"
    with pytest.raises(RuntimeError, match="could not import"):
        handler.ingest(str(tmp_path / "a.stl"), "x", 1)


def test_session_over_the_max_handler(rt, project):
    handler = MaxHandler()
    session = Session(project["engine"], handler)
    result = session.new_work(project["category"].id, "layout", "from max")
    assert result.ok, result.message
    assert result.work_version.body["file_format"] == ".max"
    assert result.work_version.body["dcc_version"] == "2025"
    assert Path(handler.current_scene()).name == "anim_Animation_layout_v001.max"
    abc = Path(project["root"]) / "ALEMBIC_fx_v001.abc"
    abc.write_text("abc")
    handler.ingest(str(abc), "pub-fx", 1)
    up = session.increment_version("with fx")
    assert up.ok, up.message
    assert up.work_version.body["inputs"] == ["pub-fx"]
    published = session.publish("first")
    assert published.ok, (published.message, published.details)


# -- plugins --------------------------------------------------------------------------------


def test_every_plugin_loads_from_the_builtin_folder(registry):
    for kind, names in EXPECTED.items():
        found = {i.name for i in registry.plugins(kind, "3dsmax")}
        assert names <= found, (kind, found)


def test_without_max_nothing_loads(monkeypatch):
    monkeypatch.setitem(sys.modules, "pymxs", None)
    assert builtin_folders("3dsmax") == []


def test_alembic_per_category(registry, rt, tmp_path):
    body = scene(rt)
    plugin, context, out = make(registry, "extractor", "alembic", tmp_path, category="Model")
    (element,) = plugin.extract(out, context)
    assert element.path == out / "hero.abc"
    # Every visible node, the artist's selection back afterwards.
    assert element.path.read_text().split()[1] == "hero_body,hero_eyes,chair,shotCam,shotCam.Target"
    assert rt.AlembicExport.values["AnimTimeRange"] == "currentFrame"
    assert rt.selection == [body]

    settings = {"Fx": {"end_frame": 48, "sub_steps": 3, "particle_as_mesh": True}}
    settings["objects"] = "props hero_*"
    plugin, context, out = make(
        registry, "extractor", "alembic", tmp_path, category="Fx", settings=settings
    )
    (element,) = plugin.extract(out, context)
    values = rt.AlembicExport.values
    assert (values["StartFrame"], values["EndFrame"], values["SamplesPerFrame"]) == (0, 48, 3)
    assert values["ParticleAsMesh"] is True and values["CoordinateSystem"] == "yup"
    assert element.path.read_text().split()[1] == "hero_body,hero_eyes,chair"


def test_options_this_version_lacks_are_skipped(monkeypatch, tmp_path):
    rt = use(monkeypatch, 2024)
    registry = PluginRegistry()
    load_plugin_folders(registry, builtin_folders("3dsmax"), "3dsmax")
    scene(rt)
    plugin, context, out = make(registry, "extractor", "usd", tmp_path, category="Layout")
    plugin.extract(out, context)
    (options,) = rt.usd_options
    assert "BakeObjectOffsetTransform" not in options.values
    assert options.values["TimeMode"] == "frameRange"
    plugin, context, out = make(registry, "extractor", "alembic", tmp_path)
    plugin.extract(out, context)
    assert "CustomAttributes" not in rt.AlembicExport.values


def test_fbx_mirrors_maya_per_category(registry, rt, tmp_path):
    scene(rt)
    cases = {
        "Model": {"Animation": False, "Skin": False, "Cameras": False},
        "Rig": {"Animation": False, "Skin": True, "Shape": True, "Lights": False},
        "Layout": {"Animation": True, "BakeAnimation": False, "Cameras": True},
        "Fx": {"Animation": True, "BakeAnimation": True, "Cameras": False},
    }
    for category, wanted in cases.items():
        plugin, context, out = make(registry, "extractor", "fbx", tmp_path, category=category)
        plugin.extract(out, context)
        params = dict(rt.fbx_export)
        assert {k: params[k] for k in wanted} == wanted, category
    assert params["BakeFrameStart"] == 0.0 and params["BakeFrameEnd"] == 100.0


def test_usd_stl_and_source(registry, rt, tmp_path):
    scene(rt)
    plugin, context, out = make(registry, "extractor", "usd", tmp_path, category="Model")
    (element,) = plugin.extract(out, context)
    assert element.path.read_text().startswith("USDExporter hero_body")
    assert rt.usd_options[-1].values["Skin"] is False
    assert rt.calls[-1][2] == "selected"

    plugin, context, out = make(registry, "extractor", "stl", tmp_path)
    (element,) = plugin.extract(out, context)
    assert sorted(element.meta["bundle_info"]) == ["chair", "hero_body", "hero_eyes"]
    assert (element.path / "chair.stl").read_text().startswith("STL_Export chair")

    work = tmp_path / "hero_v003.max"
    MaxHandler().save_as(str(work))
    rt.dirty = True
    plugin, context, out = make(registry, "extractor", "source", tmp_path)
    (element,) = plugin.extract(out, context)
    assert element.path == out / "hero.max" and element.path.is_file()
    assert rt.calls[-1][2:] == (False, False)  # the open scene keeps its name and flag
    assert MaxHandler().current_scene() == str(work) and rt.dirty


def test_export_failures_and_skips(registry, rt, tmp_path):
    plugin, context, out = make(registry, "extractor", "alembic", tmp_path)
    with pytest.raises(PluginSkipped, match="no visible object"):
        plugin.extract(out, context)
    scene(rt)
    rt.fail = "FBXEXP"
    plugin, context, out = make(registry, "extractor", "fbx", tmp_path)
    with pytest.raises(PluginFailure, match="FBX export failed: 3ds Max could not export"):
        plugin.extract(out, context)
    plugin, context, out = make(
        registry, "extractor", "usd", tmp_path, settings={"objects": "ghost*"}
    )
    with pytest.raises(PluginFailure, match="No object or layer matches ghost"):
        plugin.extract(out, context)


def test_preview_captures_each_camera_and_puts_the_view_back(registry, rt, tmp_path):
    scene(rt)
    rt.add("side cam", kind="camera")
    rt.gw.getViewportDib = lambda: Bitmap(1400, 900)  # not the preview's aspect
    settings = {"start_frame": 1, "end_frame": 2, "convert": False}
    plugin, context, out = make(registry, "extractor", "preview", tmp_path, settings=settings)
    assert plugin.default_settings()["cameras"] == ["shotCam", "side cam"]
    (element,) = plugin.extract(out, context)
    assert element.meta["bundle_info"] == {
        "shotCam": {"extension": ".jpg", "path": "shotCam.1-2#.jpg", "sequential": True},
        "side_cam": {"extension": ".jpg", "path": "side_cam.1-2#.jpg", "sequential": True},
    }
    assert [c[:3] for c in rt.captures] == [
        ("shotCam.0001.grab.png", "shotCam", 1),
        ("shotCam.0002.grab.png", "shotCam", 2),
        ("side_cam.0001.grab.png", "side cam", 1),
        ("side_cam.0002.grab.png", "side cam", 2),
    ]
    assert set(rt.overlays) == {(False, False)} and rt.ViewportButtonMgr.EnableButtons
    # The 1400x900 viewport is fitted into the frame at its own aspect, never stretched.
    assert rt.fits[0] == ("shotCam.0001.jpg", (1920, 1080), False) and len(rt.fits) == 4
    assert rt.view.camera is None and rt.view.type == "view_persp_user"
    assert rt.view.tm == "user tm" and rt.sliderTime.frame == 12
    assert [n.name for n in rt.selection] == ["hero_body"]

    plugin, context, out = make(
        registry, "extractor", "preview", tmp_path, settings={"cameras": ["nope"]}
    )
    with pytest.raises(PluginFailure, match="camera not found: nope"):
        plugin.extract(out, context)
    rt.net_server = True
    with pytest.raises(PluginSkipped, match="render node"):
        plugin.extract(out, context)


def test_runner_publishes_every_extract(registry, rt, tmp_path):
    scene(rt)
    MaxHandler().save_as(str(tmp_path / "hero_v001.max"))
    runner = PublishRunner(registry, "3dsmax", studio_settings={"preview": {"convert": False}})
    outcomes = runner.extract(
        tmp_path / "v002", runner.context(category="Model", name="hero", publish_version=2)
    )
    states = {o.plugin: o.state for o in outcomes}
    assert set(states.values()) == {"ok"}, [o.message for o in outcomes]
    assert set(states) == EXPECTED["extractor"]


def check(registry, name, tmp_path, **fields):
    plugin, context, _out = make(registry, "validator", name, tmp_path, **fields)
    return plugin.run(context)


def test_validators(registry, rt, tmp_path, monkeypatch):
    result = check(registry, "fps", tmp_path, metadata={"fps": 24})
    assert result.message == "The scene runs at 30 fps; the metadata says 24."
    assert result.fix().passed and rt.frameRate == 24
    metadata = {"start_frame": 1001, "end_frame": 1100}
    result = check(registry, "frame_range", tmp_path, metadata=metadata)
    assert not result.passed and result.fix().passed

    rt.add("box")
    rt.add("box")
    result = check(registry, "unique_names", tmp_path)
    assert result.state.value == "warning" and result.items == ("box",)
    result.select()
    assert [n.name for n in rt.selection] == ["box", "box"]
    assert result.fix().passed and [n.name for n in rt.objects] == ["box", "box001"]

    assert check(registry, "missing_files", tmp_path).passed
    texture = type("Texture", (), {"filename": str(tmp_path / "gone.png")})()
    rt.textures.append(texture)
    rt.add("cache", base=Base("AlembicObject", source=str(tmp_path / "gone.abc")))
    result = check(registry, "missing_files", tmp_path)
    assert result.message == "2 files are missing: gone.png, gone.abc"
    assert result.items == ("cache",)

    # Every object of an XRef'd .max or Alembic import shares one file: stat it once.
    rt.textures.append(type("Texture", (), {"filename": str(tmp_path / "gone.png")})())
    rt.add("cache2", base=Base("AlembicObject", source=str(tmp_path / "gone.abc")))
    stats = []
    exists = os.path.exists
    monkeypatch.setattr(os.path, "exists", lambda p: stats.append(p) or exists(p))
    result = check(registry, "missing_files", tmp_path)
    assert result.message == "2 files are missing: gone.png, gone.abc"
    assert result.items == ("cache", "cache2")
    assert sorted(stats) == sorted({str(tmp_path / "gone.png"), str(tmp_path / "gone.abc")})


def test_relative_paths_resolve_against_the_project_folder(registry, rt, tmp_path, monkeypatch):
    # 3ds Max keeps paths under the project folder relative; Python's cwd is elsewhere.
    project = tmp_path / "show"
    (project / "sceneassets").mkdir(parents=True)
    (project / "sceneassets" / "wood.png").write_bytes(b"png")
    (project / "cache.abc").write_text("abc")
    rt.project_folder = str(project)
    monkeypatch.chdir(tmp_path)
    rt.textures.append(type("Texture", (), {"filename": "sceneassets/wood.png"})())
    rt.add("cache", base=Base("AlembicObject", source="cache.abc"))
    assert check(registry, "missing_files", tmp_path).passed
    assert MaxHandler().read_input_paths() == [str(project / "cache.abc")]

    (project / "sceneassets" / "wood.png").unlink()
    result = check(registry, "missing_files", tmp_path)
    assert result.message == "1 file is missing: wood.png"


def test_ingestors(registry, rt, tmp_path):
    def ingest(name, path, mode="import"):
        plugin = registry.get("ingestor", name, "3dsmax").plugin()
        request = IngestRequest("pv-1", 3, name, Path(path), mode)
        return run_ingest(plugin, request, PluginContext(dcc=MaxHandler(), category="Model"))

    ingest("source", tmp_path / "set.max", "reference")
    ingest("alembic", tmp_path / "anim.abc", "reference")
    ingest("fbx", tmp_path / "rig.fbx")
    ingest("usd", tmp_path / "city.usd")
    bundle = tmp_path / "hero_stl"
    bundle.mkdir()
    for name in ("a.stl", "b.stl"):
        (bundle / name).write_text("solid")
    ingest("stl", bundle)
    layers = sorted(name for name, layer in rt.layers.items() if layer.nodes and name != "0")
    assert layers == ["a", "anim", "b", "city", "rig", "set"]
    assert len(list(MaxHandler().iter_input_stamps())) == 7  # two XRef objects
    assert registry.get("ingestor", "fbx", "3dsmax").plugin().modes == ("import",)


def test_alembic_comes_in_with_the_up_axis_it_was_written_with(registry, rt, tmp_path):
    """A Z-up Alembic was always read as Y-up, so it came in lying down."""
    plugin = registry.get("ingestor", "alembic", "3dsmax").plugin()

    def axis(up_axis="", **metadata):
        path = tmp_path / "anim.abc"
        request = IngestRequest("pv-1", 3, "alembic", path, "import", up_axis=up_axis)
        run_ingest(plugin, request, PluginContext(dcc=MaxHandler(), **metadata))
        return rt.AlembicImport.values["CoordinateSystem"]

    assert axis() == "yup"
    assert axis("z") == "zup"
    # As TM4, the metadata when the publish recorded none: the source's before the task's.
    assert axis(source_metadata={"up_axis": "z"}) == "zup"
    assert axis(source_metadata={"up_axis": "y"}, metadata={"up_axis": "z"}) == "yup"
    assert axis(metadata={"up_axis": "Z"}) == "zup"
    assert axis("y", source_metadata={"up_axis": "z"}) == "yup"

    scene(rt)
    for fields, wanted in (({"settings": {"up_axis": "z"}}, "z"), ({}, "y")):
        extractor, context, out = make(registry, "extractor", "alembic", tmp_path, **fields)
        (element,) = extractor.extract(out, context)
        assert element.meta["up_axis"] == wanted
    metadata = {"up_axis": "z"}
    extractor, context, out = make(registry, "extractor", "alembic", tmp_path, metadata=metadata)
    assert extractor.extract(out, context)[0].meta["up_axis"] == "z"


def test_a_model_fbx_comes_in_without_animation(registry, rt, tmp_path):
    plugin = registry.get("ingestor", "fbx", "3dsmax").plugin()
    for category, wanted in (("Model", False), ("Animation", True), ("Rig", True)):
        request = IngestRequest("pv-1", 3, "fbx", tmp_path / "rig.fbx", "import")
        run_ingest(plugin, request, PluginContext(dcc=MaxHandler(), category=category))
        assert dict(rt.fbx_import)["Animation"] is wanted, category


# -- macros, menus, callbacks and the launcher --------------------------------------------------


def test_menu_on_2025_registers_through_the_menu_manager(rt):
    startup.run()
    startup.run()  # again: nothing doubles
    assert len(rt.macros) == 8
    macro = rt.macros[0]
    assert macro.startswith('macroScript tik_manager5_hub category:"Tik Manager 5"')
    assert "launch.menu_action('show_hub')" in macro
    events = [c[0] for c in rt.callback_scripts]
    assert events == ["cuiRegisterMenus", *startup.EVENTS]
    scripts = {c[0]: c[1] for c in rt.callback_scripts}
    assert scripts["filePostSave"].endswith('startup.on_scene_event(False)"')
    for event in ("filePostOpen", "systemPostNew", "systemPostReset"):
        assert scripts[event].endswith('startup.on_scene_event(True)"')
    menu.register_menus()
    (submenu,) = rt.menu_bar.submenus
    assert submenu.title == "Tik Manager"
    assert submenu.actions[1] == (647394, "tik_manager5_new_version`Tik Manager 5")
    assert submenu.actions[3] == (647394, "tik_manager5_send_to_review`Tik Manager 5")
    assert "launch.menu_action('send_to_review')" in rt.macros[3]
    assert launch.MENU_ACTIONS["send_to_review"] == "send_to_review"
    assert len(set(menu.ITEM_IDS)) == len(menu.ACTIONS)


def test_menu_on_2024_uses_menu_man(monkeypatch):
    rt = use(monkeypatch, 2024)
    menu.install()
    menu.install()
    titles = [item.getTitle() for item in rt.menuMan.main.items]
    assert titles == ["Tik Manager"]
    items = rt.menuMan.registered["Tik Manager"].items
    assert [i.getTitle() for i in items] == [
        "Tik Manager 5`tik_manager5_hub",
        "Tik Manager 5`tik_manager5_new_version",
        "Tik Manager 5`tik_manager5_publish",
        "Tik Manager 5`tik_manager5_send_to_review",
    ]
    assert not [c for c in rt.callback_scripts if c[0] == "cuiRegisterMenus"]


def test_scene_events_and_menu_actions(rt, monkeypatch, project, hubs):
    calls = []
    started = type(
        "S",
        (),
        {
            "notify": lambda s: calls.append("notify"),
            "scene_replaced": lambda s: calls.append("replaced"),
        },
    )()
    monkeypatch.setattr(launch.ATTACH, "started", started)
    startup.on_scene_event()  # a save: the same scene, what it holds stays
    assert calls == ["notify"]
    calls.clear()
    startup.on_scene_event(True)  # an open, new or reset (TM5-175)
    assert calls == ["replaced", "notify"]
    monkeypatch.setattr(launch.ATTACH, "started", None)

    session = Session(project["engine"], MaxHandler())
    assert session.new_work(project["category"].id, "hero", "first").ok
    monkeypatch.setattr(launch, "_ask_notes", lambda title, button: "from the menu")
    monkeypatch.setattr(launch.ATTACH, "ask_notes", launch._ask_notes)
    monkeypatch.setattr(launch.ATTACH, "host", lambda: types.SimpleNamespace(runtime_dir="run"))
    assert launch.menu_action("new_version").ok  # the hub's New Version dialog
    assert hubs.dialogs() == ["increment"]
    no_hub = types.SimpleNamespace(ok=False, message="no hub")
    monkeypatch.setattr(launch.ATTACH, "show_dialog", lambda action: no_hub)
    result = launch.menu_action("new_version")  # no hub: 3ds Max's prompt still saves
    assert result.ok, result.message
    assert result.work_version.body["notes"] == "from the menu"
    assert rt.prompts[-1].startswith("Tik Manager: ")
    monkeypatch.setattr(launch.ATTACH, "ask_notes", lambda title, button: None)
    assert launch.menu_action("publish") is None  # cancelled
    monkeypatch.setattr(launch.ATTACH, "show_hub", lambda: "hub")
    MaxHandler().save_as(str(Path(project["root"]).parent / "elsewhere.max"))
    assert launch.menu_action("publish") is None  # the warning only, no hub
    assert "not a Tik Manager work version" in rt.messages[-1]
    assert launch.call_in_main(lambda: 7) == 7  # the main thread runs it directly


def test_requests_cross_to_the_main_thread_through_qt(rt, monkeypatch):
    import threading

    from tik_bridge import qt

    if not qt.available():
        pytest.skip("no working PySide here")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    # A QApplication, not a QCoreApplication: it outlives the test, and later tests make
    # widgets.
    app = qt.QtCore.QCoreApplication.instance() or qt.QtWidgets.QApplication([])
    monkeypatch.setitem(launch._STATE, "invoker", launch._make_invoker())
    results = []
    worker = threading.Thread(target=lambda: results.append(launch.call_in_main(lambda: 6 * 7)))
    worker.start()
    while worker.is_alive():
        app.processEvents()
    assert results == [42]


# -- tik dcc install ----------------------------------------------------------------------------


def max_host(tmp_path):
    pf = tmp_path / "C" / "Program Files"
    for year, dll in (("2025", "python311.dll"), ("2024", None)):
        folder = pf / "Autodesk" / f"3ds Max {year}"
        folder.mkdir(parents=True)
        (folder / "3dsmax.exe").write_text("")
        if dll:
            (folder / "Python").mkdir()
            (folder / "Python" / dll).write_text("")
    home = tmp_path / "Users" / "artist"
    local = home / "AppData" / "Local"
    (local / "Autodesk" / "3dsMax" / "2026 - 64bit" / "DEU").mkdir(parents=True)
    return Host(
        system="windows",
        home=home,
        env={"LOCALAPPDATA": str(local)},
        program_files=(pf,),
        registry=lambda dcc: [],
    )


def test_detect_and_install_3dsmax(tmp_path):
    host = max_host(tmp_path)
    found = detect(host, ["3dsmax"])
    assert [(i.version, i.python, i.python_from) for i in found] == [
        ("2025", "3.11", "files"),
        ("2024", "3.10", "release"),
    ]
    assert found[0].label == "3ds Max 2025"
    engine = str(tmp_path / "engine")
    actions = install(host, ["3dsmax"], found, BRIDGE, engine)
    assert [(a.label, a.status) for a in actions] == [
        ("3ds Max 2024", "installed"),
        ("3ds Max 2025", "installed"),
        ("3ds Max 2026 DEU", "installed"),
    ]
    base = Path(host.env["LOCALAPPDATA"]) / "Autodesk" / "3dsMax"
    scripts = base / "2025 - 64bit" / "ENU" / "scripts"
    launcher = scripts / "tik_manager5_startup.py"
    startup_ms = scripts / "startup" / "tik_manager5.ms"
    assert [Path(p) for p in actions[1].paths] == [launcher, startup_ms]
    assert f'python.ExecuteFile @"{launcher}"' in startup_ms.read_text()
    text = launcher.read_text()
    ast.parse(text, feature_version=(3, 9))
    assert repr(str(BRIDGE).replace("\\", "/")) in text and "startup.run()" in text
    assert all(is_installed(host, i) for i in found)
    removed = uninstall(host, ["3dsmax"], found, BRIDGE)
    assert [a.status for a in removed] == ["removed"] * 3
    assert not launcher.exists() and not is_installed(host, found[0])


def test_install_writes_a_non_ascii_bridge_path_as_unicode(tmp_path, monkeypatch):
    """On Windows a launcher written in the ANSI code page failed on characters outside it
    (or could not be compiled as UTF-8); the .ms carries a BOM so 3ds Max reads Unicode."""
    import builtins

    from tik_bridge import max_setup

    monkeypatch.setattr(max_setup, "open", _ansi_open(builtins.open), raising=False)
    bridge = "C:/Users/Jos\u00e9 \u015een/bridge"
    launcher, startup_ms = max_setup.install(str(tmp_path / "scripts"), bridge, "")
    data = Path(launcher).read_bytes()
    compile(data, launcher, "exec")
    assert repr(bridge) in data.decode("utf-8")
    ms = Path(startup_ms).read_bytes()
    assert ms.startswith(b"\xef\xbb\xbf")
    assert launcher in ms.decode("utf-8-sig")


def _ansi_open(real_open):
    """``open`` as on Windows, where a text file with no encoding is in the ANSI code page."""

    def opener(file, mode="r", *args, **kwargs):
        if "b" not in mode and not args and "encoding" not in kwargs:
            kwargs["encoding"] = "cp1252"
        return real_open(file, mode, *args, **kwargs)

    return opener


def test_hub_knows_3dsmax_scenes():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hub"))
    try:
        from tik_manager5_hub import dccs
    finally:
        sys.path.pop(0)
    assert dccs.dcc_for_file("C:/shots/a.max") == "3dsmax"
    assert dccs.normalise_dcc("Max") == "3dsmax"
    assert dccs.version_in_path(r"C:\Program Files\Autodesk\3ds Max 2025\3dsmax.exe") == "2025"


def test_export_selection_saves_the_selected_nodes(rt, tmp_path):
    saved = []
    rt.saveNodes = lambda nodes, path, quiet=False: saved.append((nodes, path, quiet)) or True
    handler = MaxHandler()
    target = tmp_path / "props_v001.max"
    with pytest.raises(RuntimeError, match="Nothing is selected"):
        handler.save_selection(str(target))
    rt.selection.append("lamp")
    assert handler.save_selection(str(target)) == str(target)
    assert saved == [(["lamp"], str(target), True)]
    rt.saveNodes = lambda nodes, path, quiet=False: False
    with pytest.raises(RuntimeError, match="could not save the selection"):
        handler.save_selection(str(target))


def test_batch_max_tells_changes_without_save_required(rt, tmp_path):
    """3dsmaxbatch keeps getSaveRequired() false whatever changes; the handler compares
    the scene with what it saved or opened, so a headless publish never copies a stale
    file as its source."""
    rt.quiet = True
    handler = MaxHandler()
    target = handler.save_as(str(tmp_path / "main_v001.max"))
    assert not handler.is_modified()

    crate = rt.add("crate")
    assert handler.is_modified() and not rt.getSaveRequired()
    handler.save(target)
    assert not handler.is_modified()

    crate.name = "crate_renamed"
    assert handler.is_modified()
    handler.open(target)
    assert not handler.is_modified()

    rt.maxFilePath, rt.maxFileName = str(tmp_path) + "/", "elsewhere.max"  # not opened by Tik
    assert handler.is_modified()

    rt.quiet = False  # the GUI trusts getSaveRequired()
    rt.dirty = False
    assert not handler.is_modified()
