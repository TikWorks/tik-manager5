"""Blender attached to the hub (TM5-48): the built-in validators, extractors and
ingestors, the handler's scene-inventory methods and the main-thread queue the hub's
requests run through, against the scripted fake ``bpy`` in ``fake_bpy``."""

from __future__ import annotations

import os
import sys
import threading
import types
from pathlib import Path

import pytest

from tik_bridge.blender_setup import launch
from tik_bridge.handlers.blender import STAMP_ID_PROP, BlenderHandler
from tik_bridge.plugins import builtin_folders
from tik_bridge.session import Session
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

from .fake_bpy import ID, Object, add_object, make_bpy, make_collection, mesh

EXPECTED = {
    "validator": {"fps", "frame_range", "ngons", "missing_files"},
    "extractor": {"source", "alembic", "fbx", "usd", "preview"},
    "ingestor": {"source", "alembic", "fbx", "usd"},
}


@pytest.fixture
def bpy(monkeypatch):
    module = make_bpy()
    monkeypatch.setitem(sys.modules, "bpy", module)
    monkeypatch.delenv("TIK_PROJECT_ROOT", raising=False)
    return module


@pytest.fixture
def registry(bpy):
    found = PluginRegistry()
    load_plugin_folders(found, builtin_folders("blender"), "blender")
    assert not found.errors, [e.message for e in found.errors]
    return found


def make(registry, kind, name, tmp_path, **fields):
    plugin = registry.get(kind, name, "blender").plugin()
    settings = plugin.default_settings()
    settings.update(fields.pop("settings", {}))
    fields.setdefault("name", "hero")
    fields.setdefault("dcc", BlenderHandler())
    context = PluginContext(**fields).with_settings(settings)
    out = tmp_path / "publish"
    out.mkdir(exist_ok=True)
    return plugin, context, out


def calls(bpy, name):
    return [c[1] for c in bpy.calls if c[0] == name]


def test_every_plugin_loads_from_the_builtin_folder(registry):
    for kind, names in EXPECTED.items():
        found = {i.name for i in registry.plugins(kind, "blender")}
        assert names <= found, (kind, found)


def test_without_blender_nothing_loads(monkeypatch):
    monkeypatch.setitem(sys.modules, "bpy", None)
    assert builtin_folders("blender") == []


# -- extracts ------------------------------------------------------------------------------


def scene_objects(bpy):
    props = make_collection("props")
    bpy.context.scene.collection.children.link(props)
    bpy.data.collections.append(props)
    body = add_object(bpy, "hero_body", data=mesh([4]))
    add_object(bpy, "chair", collection=props, data=mesh([4]))
    hidden = add_object(bpy, "proxy", data=mesh([4]))
    hidden.hidden = True
    add_object(bpy, "shotCam", type="CAMERA")
    body.select_set(True)  # the artist's selection
    bpy.context.view_layer.objects.active = body
    return body


def test_alembic_exports_visible_objects_per_category(registry, bpy, tmp_path):
    body = scene_objects(bpy)
    plugin, context, out = make(registry, "extractor", "alembic", tmp_path, category="Model")
    (element,) = plugin.extract(out, context)
    assert element.path == out / "hero.abc"
    assert element.path.read_text() == ".abc hero_body,shotCam,chair 1-250"
    (options,) = calls(bpy, "alembic_export")
    assert (options["start"], options["end"], options["selected"]) == (42, 42, True)
    # The artist's selection is back.
    assert [o.name for o in bpy.context.scene.objects if o.selected] == ["hero_body"]
    assert bpy.context.view_layer.objects.active is body

    settings = {"Animation": {"end_frame": 120, "sub_steps": 2}, "objects": "props hero_*"}
    plugin, context, out = make(
        registry, "extractor", "alembic", tmp_path, category="Animation", settings=settings
    )
    plugin.extract(out, context)
    options = calls(bpy, "alembic_export")[-1]
    assert (options["start"], options["end"], options["xsamples"]) == (1, 120, 2)
    assert (out / "hero.abc").read_text().split()[1] == "hero_body,chair"


def test_layout_reads_its_own_range(registry, bpy, tmp_path):
    scene_objects(bpy)
    settings = {"Animation": {"end_frame": 10}, "Layout": {"end_frame": 99}}
    plugin, context, out = make(
        registry, "extractor", "alembic", tmp_path, category="Layout", settings=settings
    )
    plugin.extract(out, context)
    options = calls(bpy, "alembic_export")[-1]
    assert (options["end"], options["xsamples"]) == (99, 1)


def test_nothing_to_export(registry, bpy, tmp_path):
    plugin, context, out = make(registry, "extractor", "alembic", tmp_path)
    with pytest.raises(PluginSkipped, match="no visible object"):
        plugin.extract(out, context)
    scene_objects(bpy)
    plugin, context, out = make(
        registry, "extractor", "alembic", tmp_path, settings={"objects": "ghost*"}
    )
    with pytest.raises(PluginFailure, match="No object or collection .* matches ghost"):
        plugin.extract(out, context)


def test_fbx_bakes_the_category_range_and_puts_the_scene_back(registry, bpy, tmp_path):
    scene_objects(bpy)
    settings = {"Animation": {"start_frame": 1001, "end_frame": 1010}}
    plugin, context, out = make(
        registry, "extractor", "fbx", tmp_path, category="Animation", settings=settings
    )
    (element,) = plugin.extract(out, context)
    assert element.path.read_text() == ".fbx hero_body,shotCam,chair 1001-1010"
    (options,) = calls(bpy, "export_fbx")
    assert options["bake_anim"] is True and options["use_selection"] is True
    scene = bpy.context.scene
    assert (scene.frame_start, scene.frame_end) == (1, 250)

    settings = {"Animation": {"bake_animation": False}}
    plugin, context, out = make(
        registry, "extractor", "fbx", tmp_path, category="Animation", settings=settings
    )
    plugin.extract(out, context)
    assert calls(bpy, "export_fbx")[-1]["bake_anim"] is False


@pytest.mark.parametrize(
    "version, textures",
    [((3, 6, 0), {"export_textures"}), ((4, 4, 0), {"export_textures", "export_textures_mode"})]
    + [((5, 0, 0), {"export_textures_mode"})],
)
def test_usd_options_follow_the_blender_version(monkeypatch, tmp_path, version, textures):
    bpy = make_bpy(version)
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    registry = PluginRegistry()
    load_plugin_folders(registry, builtin_folders("blender"), "blender")
    scene_objects(bpy)
    plugin, context, out = make(registry, "extractor", "usd", tmp_path, category="Lighting")
    (element,) = plugin.extract(out, context)
    assert element.path == out / "hero.usd"
    (options,) = calls(bpy, "usd_export")
    assert {k for k in options if k.startswith("export_textures")} == textures
    assert options["export_animation"] is True
    assert ("convert_orientation" in options) == (version >= (4, 2, 0))


def test_export_failure_is_clear(registry, bpy, tmp_path):
    scene_objects(bpy)
    bpy.fail = "usd_export"
    plugin, context, out = make(registry, "extractor", "usd", tmp_path)
    with pytest.raises(PluginFailure, match="USD export failed: Error: usd_export"):
        plugin.extract(out, context)
    assert [o.name for o in bpy.context.scene.objects if o.selected] == ["hero_body"]


def test_source_saves_a_copy(registry, bpy, tmp_path):
    work = tmp_path / "hero_v003.blend"
    BlenderHandler().save_as(str(work))
    bpy.data.is_dirty = True
    plugin, context, out = make(registry, "extractor", "source", tmp_path)
    (element,) = plugin.extract(out, context)
    assert element.path == out / "hero.blend" and element.path.is_file()
    (options,) = calls(bpy, "save_as_mainfile")[-1:]
    assert options["copy"] is True and options["relative_remap"] is True
    assert bpy.data.filepath == str(work) and bpy.data.is_dirty  # the open file is as it was


def test_preview_renders_each_camera_and_puts_the_view_back(registry, bpy, tmp_path):
    scene_objects(bpy)
    add_object(bpy, "side cam", type="CAMERA")
    region = bpy.area.spaces.active.region_3d
    settings = {"start_frame": 1, "end_frame": 3, "convert": False}
    plugin, context, out = make(
        registry, "extractor", "preview", tmp_path, settings=settings, metadata={"fps": 25}
    )
    assert plugin.default_settings()["cameras"] == ["shotCam", "side cam"]
    (element,) = plugin.extract(out, context)
    assert element.path == out / "hero_preview"
    assert element.meta["bundle_info"] == {
        "shotCam": {"extension": ".jpg", "path": "shotCam.1-3#.jpg", "sequential": True},
        "side_cam": {"extension": ".jpg", "path": "side_cam.1-3#.jpg", "sequential": True},
    }
    assert bpy.renders == [
        ("shotCam", "CAMERA", (1920, 1080), "JPEG", (1, 3)),
        ("side cam", "CAMERA", (1920, 1080), "JPEG", (1, 3)),
    ]
    scene = bpy.context.scene
    assert scene.camera is None and region.view_perspective == "PERSP"
    assert (scene.frame_start, scene.frame_end, scene.render.resolution_x) == (1, 250, 1920)
    assert scene.render.image_settings.file_format == "FFMPEG"


def test_preview_skips_and_fails_clearly(registry, bpy, tmp_path):
    plugin, context, out = make(registry, "extractor", "preview", tmp_path)
    with pytest.raises(PluginSkipped, match="no camera"):
        plugin.extract(out, context)
    plugin, context, out = make(
        registry, "extractor", "preview", tmp_path, settings={"cameras": ["nope"]}
    )
    with pytest.raises(PluginFailure, match="camera not found: nope"):
        plugin.extract(out, context)
    bpy.app.background = True
    with pytest.raises(PluginSkipped, match="background"):
        plugin.extract(out, context)


def test_runner_publishes_every_extract(registry, bpy, tmp_path):
    scene_objects(bpy)
    BlenderHandler().save_as(str(tmp_path / "hero_v001.blend"))
    runner = PublishRunner(registry, "blender", studio_settings={"preview": {"convert": False}})
    outcomes = runner.extract(
        tmp_path / "v002", runner.context(category="Model", name="hero", publish_version=2)
    )
    states = {o.plugin: o.state for o in outcomes}
    assert states == {
        "source": "ok",
        "alembic": "ok",
        "fbx": "ok",
        "usd": "ok",
        "preview": "ok",
    }, [o.message for o in outcomes]


def test_export_objects_keeps_first_seen_order_once_and_in_the_layer(bpy):
    from tik_bridge.plugins.blender import _blender

    props = make_collection("props")
    bpy.context.scene.collection.children.link(props)
    cup = add_object(bpy, "cup", collection=props)
    plate = add_object(bpy, "plate", collection=props)
    plate_b = add_object(bpy, "plate_b")
    stray = Object("plate_stray")  # in bpy.data, not in the view layer
    bpy.data.objects.append(stray)
    bpy.data.collections.append(props)
    assert _blender.export_objects({"objects": "props plate*"}) == [cup, plate, plate_b]
    assert _blender.export_objects({"objects": "plate* props"}) == [cup, plate, plate_b]


# -- validators ------------------------------------------------------------------------------


def check(registry, name, tmp_path, **fields):
    plugin, context, _out = make(registry, "validator", name, tmp_path, **fields)
    return plugin.run(context)


def test_fps_and_frame_range_check_and_fix(registry, bpy, tmp_path):
    assert check(registry, "fps", tmp_path).passed
    result = check(registry, "fps", tmp_path, metadata={"fps": 29.97})
    assert result.message == "The scene runs at 24 fps; the metadata says 29.97."
    assert result.fix().passed
    result = check(
        registry, "frame_range", tmp_path, metadata={"start_frame": 1001, "end_frame": 1100}
    )
    assert not result.passed and result.fix().passed
    assert (bpy.context.scene.frame_start, bpy.context.scene.frame_end) == (1001, 1100)


def test_ngons_names_meshes_and_selects_them(registry, bpy, tmp_path):
    add_object(bpy, "clean", data=mesh([4, 3]))
    add_object(bpy, "messy", data=mesh([5, 6, 4]))
    add_object(bpy, "cam", type="CAMERA")
    result = check(registry, "ngons", tmp_path)
    assert result.state.value == "warning"
    assert result.message == "2 faces with more than four sides in 1 mesh: messy"
    result.select()
    assert [o.name for o in bpy.context.scene.objects if o.selected] == ["messy"]


def test_missing_files(registry, bpy, tmp_path):
    from .fake_bpy import ID

    BlenderHandler().save_as(str(tmp_path / "shot.blend"))
    (tmp_path / "tex").mkdir()
    (tmp_path / "tex" / "wood.png").write_bytes(b"x")
    bpy.data.images.append(ID("wood", filepath="//tex/wood.png", source="FILE", packed_file=None))
    bpy.data.images.append(ID("Render Result", filepath="", source="VIEWER", packed_file=None))
    assert check(registry, "missing_files", tmp_path).passed
    bpy.data.images.append(
        ID("gone", filepath="/nowhere/gone.png", source="FILE", packed_file=None)
    )
    handler = BlenderHandler()
    handler.ingest(str(tmp_path / "cache.abc"), "pv", 1)  # its cache is not on disk
    result = check(registry, "missing_files", tmp_path)
    assert not result.passed
    assert result.message == "2 files are missing: gone.png, cache.abc"
    assert result.items == ("pCube1", "pCube2")


def test_missing_files_walks_a_shared_material_once(registry, bpy, tmp_path):
    BlenderHandler().save_as(str(tmp_path / "shot.blend"))
    gone = ID("gone", filepath="/nowhere/gone.png", source="FILE", packed_file=None)
    bpy.data.images.append(gone)
    reads = []

    class Material(ID):
        @property
        def node_tree(self):
            reads.append(self.name)
            return types.SimpleNamespace(nodes=[types.SimpleNamespace(image=self.image)])

    shared = Material("shared", image=gone)
    clean = Material("clean", image=None)
    for name, material in (("a", shared), ("b", clean), ("c", shared), ("d", shared)):
        slots = [types.SimpleNamespace(material=None), types.SimpleNamespace(material=material)]
        add_object(bpy, name, material_slots=slots)
    result = check(registry, "missing_files", tmp_path)
    assert result.items == ("a", "c", "d")
    assert sorted(reads) == ["clean", "shared"]


# -- ingest and the scene inventory -----------------------------------------------------------


def ingest(registry, name, path, mode="import", role=None):
    plugin = registry.get("ingestor", name, "blender").plugin()
    request = IngestRequest("pv-1", 3, role or name, Path(path), mode)
    return run_ingest(plugin, request, PluginContext(dcc=BlenderHandler(), category="Model"))


def test_ingestors_bring_files_into_collections(registry, bpy, tmp_path):
    ingest(registry, "fbx", tmp_path / "rig.fbx")
    ingest(registry, "usd", tmp_path / "set.usdc", "reference")
    ingest(registry, "alembic", tmp_path / "anim.abc", "reference")
    ingest(registry, "source", tmp_path / "model.blend", "reference")
    stamped = [b.name for b in bpy.data.collections if b.get(STAMP_ID_PROP)]
    assert stamped == ["rig", "set", "anim"]
    assert [b.name for b in bpy.data.libraries if b.get(STAMP_ID_PROP)] == ["model.blend"]
    assert calls(bpy, "usd_import")[0]["set_frame_range"] is False
    assert calls(bpy, "import_fbx")[0]["use_anim"] is True
    assert registry.get("ingestor", "fbx", "blender").plugin().modes == ("import",)


def test_inventory_methods(bpy, tmp_path):
    handler = BlenderHandler()
    (abc,) = handler.ingest(str(tmp_path / "anim.abc"), "pv-1", 1)
    (library,) = handler.ingest(str(tmp_path / "rig.blend"), "pv-2", 1)
    (fbx,) = handler.ingest(str(tmp_path / "prop.fbx"), "pv-3", 1)
    handler.write_ingest_info(abc, {"role": "alembic", "mode": "import", "ingestor": "alembic"})
    assert handler.ingest_info(abc)["ingestor"] == "alembic"
    assert handler.ingest_info(fbx) == {}
    assert handler.read_input_paths() == [str(tmp_path / "rig.blend"), str(tmp_path / "anim.abc")]

    # Caches and libraries repath in place; an FBX import cannot.
    assert handler.replace_input(abc, str(tmp_path / "v2" / "anim.abc"))
    # Blender gets native separators (a UNC path must never start with "//").
    assert bpy.data.cache_files[0].filepath == os.path.normpath(tmp_path / "v2" / "anim.abc")
    assert handler.replace_input(library, str(tmp_path / "v2" / "rig.blend"))
    assert library.reloads == 1 and library.filepath.endswith(os.path.join("v2", "rig.blend"))
    assert handler.replace_input(fbx, "/x.fbx") is False

    handler.select_nodes([library])
    assert sorted(o.name for o in bpy.context.scene.objects if o.selected) == ["body", "eyes"]
    # A linked object outside the view layer (a bone widget) is skipped, never made active.
    widget = Object("a_widget", library=library)
    bpy.data.objects.insert(0, widget)
    handler.select_nodes([library])
    assert bpy.context.view_layer.objects.active.name == "body"
    bpy.data.objects.remove(widget)
    handler.remove_input(fbx)
    assert "prop" not in bpy.data.collections and "Body" not in bpy.data.objects
    handler.remove_input(library)
    assert not bpy.data.libraries and "body" not in bpy.data.objects
    assert [pv for pv, _n, _node in handler.iter_input_stamps()] == ["pv-1"]


def test_an_appended_blend_is_not_repathed_through_its_caches(bpy, tmp_path):
    handler = BlenderHandler()
    (appended,) = handler.ingest(str(tmp_path / "shot.blend"), "pv-1", 1, mode="import")
    cache = ID("anim.abc", filepath="/caches/anim.abc")
    obj = next(iter(handler.input_objects(appended)))
    obj.modifiers.append(types.SimpleNamespace(type="MESH_SEQUENCE_CACHE", cache_file=cache))
    # Its caches read other files: the session removes it and appends the new version.
    assert handler.replace_input(appended, str(tmp_path / "v2" / "shot.blend")) is False
    assert cache.filepath == "/caches/anim.abc"
    assert handler.replace_input(appended, "/caches/v2/anim.abc")


# -- the hub's requests on Blender's main thread ------------------------------------------------


def test_requests_from_the_hub_run_in_the_timer(bpy):
    assert launch.call_in_main(lambda: "here") == "here"  # already on the main thread
    results = []
    worker = threading.Thread(target=lambda: results.append(launch.call_in_main(lambda: 41 + 1)))
    worker.start()
    while launch._REQUESTS.empty():
        pass
    assert launch.pump() == launch.PUMP_INTERVAL
    worker.join(2)
    assert results == [42]

    def boom():
        raise RuntimeError("bpy said no")

    errors = []

    def call():
        try:
            launch.call_in_main(boom)
        except RuntimeError as exc:
            errors.append(str(exc))

    worker = threading.Thread(target=call)
    worker.start()
    while launch._REQUESTS.empty():
        pass
    launch.pump()
    worker.join(2)
    assert errors == ["bpy said no"]


def test_host_starts_the_timer_and_new_version_runs(bpy, monkeypatch, project, tmp_path):
    session = Session(project["engine"], BlenderHandler())
    assert session.new_work(project["category"].id, "hero", "first").ok
    monkeypatch.setattr(launch.ATTACH, "started", None)
    level, message = launch.report(lambda: launch.run_action("increment_version", "menu"))
    assert level == "INFO" and "v002" in message
    started = object()
    monkeypatch.setattr(launch.HubAttach, "host", lambda self: started)
    assert launch.ATTACH.host() is started
    assert bpy.app.timers.is_registered(launch.pump)
    BlenderHandler().save_as(str(tmp_path / "elsewhere.blend"))  # a scene outside the project
    monkeypatch.setattr(launch.ATTACH, "show_hub", lambda: None)
    level, message = launch.report(lambda: launch.run_action("publish", "x"))
    assert level == "ERROR" and "not a Tik Manager work version" in message
