"""BlenderHandler against a fake ``bpy`` injected into ``sys.modules``."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from tik_bridge.handlers import handler_for
from tik_bridge.handlers.blender import (
    STAMP_ID_PROP,
    STAMP_NUMBER_PROP,
    THUMBNAIL_SUPERSAMPLE,
    BlenderHandler,
)
from tik_bridge.session import Session

from .fake_bpy import Library, make_bpy


@pytest.fixture
def bpy(monkeypatch):
    module = make_bpy()
    monkeypatch.setitem(sys.modules, "bpy", module)
    return module


def test_module_imports_without_blender():
    handler = handler_for("Blender")
    assert isinstance(handler, BlenderHandler)
    assert handler.file_formats == [".blend"]
    assert handler.main_window() is None


def test_save_open_and_state(bpy, tmp_path):
    handler = BlenderHandler()
    assert handler.current_scene() is None
    target = tmp_path / "shot" / "main_v001.blend"
    assert handler.save_as(str(target)) == str(target)
    assert bpy.calls[-1][:2] == ("save_as_mainfile", {"filepath": str(target)})
    assert handler.current_scene() == str(target)
    bpy.calls.clear()
    handler.save(str(target))
    assert [c[0] for c in bpy.calls] == ["save_mainfile"]
    with pytest.raises(ValueError, match=r"\.ma"):
        handler.save_as(str(tmp_path / "x.ma"))

    bpy.data.is_dirty = True
    assert handler.is_modified()
    with pytest.raises(RuntimeError, match="unsaved"):
        handler.open(str(tmp_path / "b.blend"), force=False)
    handler.open(str(tmp_path / "b.blend"))
    assert bpy.calls[-1][:2] == (
        "open_mainfile",
        {"filepath": str(tmp_path / "b.blend"), "display_file_selector": False},
    )


def test_background_blender_tells_changes_without_is_dirty(bpy, tmp_path):
    """blender -b keeps ``is_dirty`` true even right after a save; the handler compares the
    scene with what it saved or opened instead, so a headless publish saves no needless
    work versions."""
    bpy.app.background = True
    handler = BlenderHandler()
    target = tmp_path / "main_v001.blend"
    handler.save_as(str(target))
    bpy.data.is_dirty = True  # what background Blender reports
    assert not handler.is_modified()

    bpy.context.scene.render.fps = 25  # a validator's fix
    assert handler.is_modified()
    handler.save(str(target))
    assert not handler.is_modified()

    bpy.context.scene.frame_end = 100
    assert handler.is_modified()
    handler.open(str(target))
    assert not handler.is_modified()

    bpy.data.filepath = str(tmp_path / "opened_elsewhere.blend")  # not opened by Tik
    assert handler.is_modified()

    bpy.app.background = False  # the GUI trusts is_dirty
    bpy.data.is_dirty = False
    assert not handler.is_modified()


def test_thumbnail_renders_viewport_and_restores_settings(bpy, tmp_path):
    path = tmp_path / "thumbs" / "main_v001.jpg"
    assert BlenderHandler().capture_thumbnail(str(path), 220, 124)
    ((_, write_still, filepath, resolution, image, overrides),) = [
        c for c in bpy.calls if c[0] == "opengl"
    ]
    assert write_still is True
    assert filepath == str(path)
    assert resolution == (220 * THUMBNAIL_SUPERSAMPLE, 124 * THUMBNAIL_SUPERSAMPLE, 100)
    assert image == ("IMAGE", "JPEG", "RGB")
    assert overrides == 1  # rendered inside a 3D View override
    assert ("image.scale", 220, 124) in bpy.calls
    assert path.read_bytes() == b"small jpg"
    assert len(bpy.removed_images) == 1
    render = bpy.context.scene.render
    assert (render.resolution_x, render.resolution_y, render.resolution_percentage) == (
        1920,
        1080,
        50,
    )
    assert render.filepath == "//render/"
    assert render.image_settings.file_format == "FFMPEG"
    assert render.image_settings.media_type == "VIDEO"


@pytest.mark.parametrize(
    ("size", "rendered"),
    [((220, 124), (880, 496)), ((960, 540), (1920, 1080)), ((2048, 1152), (2048, 1152))],
)
def test_a_big_thumbnail_is_not_rendered_four_times_its_size(bpy, tmp_path, size, rendered):
    assert BlenderHandler().capture_thumbnail(str(tmp_path / "t.jpg"), *size)
    (render,) = [c for c in bpy.calls if c[0] == "opengl"]
    assert render[3] == (*rendered, 100)
    assert ("image.scale", *size) in bpy.calls


def test_thumbnail_skipped_in_background(bpy, tmp_path):
    bpy.app.background = True
    assert BlenderHandler().capture_thumbnail(str(tmp_path / "t.jpg"), 10, 10) is False


def test_ranges_fps_and_version(bpy):
    handler = BlenderHandler()
    scene = bpy.context.scene
    assert handler.get_ranges().to_list() == [1.0, 1.0, 250.0, 250.0]
    handler.set_ranges([1001, 1010, 1090, 1100])
    assert (scene.frame_start, scene.frame_end) == (1001, 1100)
    assert scene.use_preview_range
    assert handler.get_ranges().to_list() == [1001.0, 1010.0, 1090.0, 1100.0]
    handler.set_ranges([1, 1, 50, 50])
    assert not scene.use_preview_range
    assert handler.get_fps() == 24.0
    handler.set_fps(25)
    assert (scene.render.fps, scene.render.fps_base) == (25, 1.0)
    handler.set_fps(29.97)
    assert scene.render.fps == 30
    assert handler.get_fps() == pytest.approx(29.97)
    assert handler.dcc_version == "4.2.1"
    assert handler.get_current_frame() == 42.0


def test_stamps_round_trip_and_ingest(bpy, tmp_path):
    handler = BlenderHandler()
    rig = str(tmp_path / "SOURCE_rig_v004.blend")
    (library,) = handler.ingest(rig, "pub-rig", 4, mode="reference")
    assert bpy.calls[-1] == ("libraries.load", rig, True)
    assert library.filepath == rig
    assert library[STAMP_ID_PROP] == "pub-rig"
    assert library[STAMP_NUMBER_PROP] == 4
    linked = [c for c in bpy.data.collections if c.library is library]
    assert linked and linked[0] in bpy.context.scene.collection.children.items

    (appended,) = handler.ingest(str(tmp_path / "SOURCE_set_v002.blend"), "pub-set", 2, "import")
    assert appended.name == "SOURCE_set_v002"
    assert [o.name for o in appended.objects.items] == ["body", "eyes"]
    assert appended in bpy.context.scene.collection.children.items

    (abc,) = handler.ingest(str(tmp_path / "ALEMBIC_fx_v001.abc"), "pub-fx", 1)
    (call,) = [c for c in bpy.calls if c[0] == "alembic_import"]
    assert call[1]["set_frame_range"] is False and call[2] == 1  # range kept, in an override
    assert [o.name for o in abc.objects.items] == ["pCube1", "pCube2"]
    assert bpy.context.scene.collection.objects.items == []  # moved into the new collection

    # Stamps on linked datablocks belong to the upstream file: skipped.
    linked[0][STAMP_ID_PROP] = "pub-model"
    indirect = Library("indirect.blend", "/x/indirect.blend", parent=library)
    indirect[STAMP_ID_PROP] = "pub-indirect"
    bpy.data.libraries.append(indirect)

    assert handler.read_input_stamps() == ["pub-rig", "pub-set", "pub-fx"]
    handler.write_input_stamp(appended, "pub-set", 3)
    assert ("pub-set", 3, appended) in list(handler.iter_input_stamps())

    with pytest.raises(ValueError, match="mode"):
        handler.ingest(rig, "x", 1, mode="sublayer")
    with pytest.raises(ValueError, match=r"\.obj"):
        handler.ingest("/x/a.obj", "x", 1)


def test_referencing_a_linked_file_again_reuses_its_library(bpy, tmp_path):
    """Blender gives back the collections a file already linked; linking them into the
    scene again raised "already in collection" and the ingest failed."""
    handler = BlenderHandler()
    rig = str(tmp_path / "SOURCE_rig_v004.blend")
    (library,) = handler.ingest(rig, "pub-rig", 4, mode="reference")
    (again,) = handler.ingest(rig, "pub-rig", 4, mode="reference")
    assert again is library
    assert [lib for lib in bpy.data.libraries if lib.filepath == rig] == [library]
    linked = [c for c in bpy.data.collections if c.library is library]
    assert len(linked) == 1
    assert bpy.context.scene.collection.children.items.count(linked[0]) == 1
    assert library[STAMP_ID_PROP] == "pub-rig" and library[STAMP_NUMBER_PROP] == 4


def test_unc_paths_never_reach_blender_as_blend_relative(bpy, monkeypatch):
    """Blender reads ``//...`` as relative to the open file: a UNC path handed to it as
    ``//server/share/...`` pointed into the work file's folder."""
    import ntpath
    import posixpath

    from tik_bridge.handlers import blender as blender_handler

    monkeypatch.setattr(blender_handler, "os", types.SimpleNamespace(name="posix", path=posixpath))
    assert blender_handler._native("//nas/x/rig.blend") == "/nas/x/rig.blend"
    assert blender_handler._native("/a/b.blend") == "/a/b.blend"

    monkeypatch.setattr(blender_handler, "os", types.SimpleNamespace(name="nt", path=ntpath))
    unc = r"\\nas\projects\show\rig_v002.blend"
    assert blender_handler._native("//nas/projects/show/rig_v002.blend") == unc
    library = Library("rig_v001.blend", r"\\nas\projects\show\rig_v001.blend")
    assert BlenderHandler().replace_input(library, unc)
    assert library.filepath == unc and library.reloads == 1

    # A remap onto a UNC root: remap_path gives forward slashes, Blender gets backslashes.
    moved = Library("tex.blend", "/mnt/projects/show/tex.blend")
    bpy.data.libraries.append(moved)
    monkeypatch.setattr(blender_handler, "_REMAP", {"/mnt/projects": r"\\nas\projects"})
    assert blender_handler._remap_blend() == 1
    assert moved.filepath == r"\\nas\projects\show\tex.blend"
    assert moved.reloads == 1


def test_session_over_blender_handler(bpy, project):
    handler = BlenderHandler()
    session = Session(project["engine"], handler)
    result = session.new_work(project["category"].id, "layout", "from blender")
    assert result.ok, result.message
    assert result.work_version.body["file_format"] == ".blend"
    assert result.work_version.body["dcc_version"] == "4.2.1"
    assert result.work_version.body["thumbnail"]
    assert Path(bpy.data.filepath).name == "anim_Animation_layout_v001.blend"
    assert session.context().label == "anim / Animation / v001, yours"

    abc = project["root"] / "ALEMBIC_fx_v001.abc"
    abc.write_text("abc")  # Missing Files checks the cache is there
    handler.ingest(str(abc), "pub-fx", 1)
    up = session.increment_version("with fx")
    assert up.ok, up.message
    assert up.work_version.body["inputs"] == ["pub-fx"]
    assert session.publish("first").ok


def test_blender_context_label_and_addon_install(bpy, project, tmp_path, monkeypatch):
    import ast

    from tik_bridge import blender_setup
    from tik_bridge.blender_setup import actions, launch

    monkeypatch.setenv("TIK_PROJECT_ROOT", str(project["root"]))
    monkeypatch.setattr(actions, "_STATE", dict(actions._STATE))
    monkeypatch.setattr(launch.ATTACH, "_engines", {})
    handler = BlenderHandler()
    assert actions.context_label(handler, refresh=True) == "Untitled scene"
    session = Session(project["engine"], handler)
    assert session.new_work(project["category"].id, "main", "first").ok
    assert actions.context_label(handler) == "Untitled scene"  # cached until a refresh
    assert actions.refresh(handler).startswith("anim / Animation / v001")

    path = blender_setup.install_addon(str(tmp_path / "addons"))
    text = Path(path).read_text()
    tree = ast.parse(text, feature_version=(3, 9))
    assign = next(
        n for n in tree.body if isinstance(n, ast.Assign) and n.targets[0].id == "TIK_PATHS"
    )
    paths = ast.literal_eval(assign.value)
    assert Path(paths[0], "tik_bridge").is_dir()
    assert any(isinstance(n, ast.Assign) and n.targets[0].id == "bl_info" for n in tree.body)


def test_addon_install_writes_a_non_ascii_bridge_path_as_utf8(tmp_path, monkeypatch):
    """Blender compiles the add-on as UTF-8: written in Windows' ANSI code page, a bridge
    under a non-ASCII user folder failed to install or to load."""
    import builtins

    from tik_bridge import blender_setup

    monkeypatch.setattr(blender_setup, "open", _ansi_open(builtins.open), raising=False)
    bridge = "C:/Users/Jos\u00e9 \u015een/bridge"
    path = blender_setup.install_addon(str(tmp_path / "addons"), bridge, "")
    data = Path(path).read_bytes()
    compile(data, path, "exec")
    assert repr(bridge) in data.decode("utf-8")
    enabler = blender_setup.install_enabler(str(tmp_path / "startup"))
    compile(Path(enabler).read_bytes(), enabler, "exec")


def _ansi_open(real_open):
    """``open`` as on Windows, where a text file with no encoding is in the ANSI code page."""

    def opener(file, mode="r", *args, **kwargs):
        if "b" not in mode and not args and "encoding" not in kwargs:
            kwargs["encoding"] = "cp1252"
        return real_open(file, mode, *args, **kwargs)

    return opener


def test_blender_panel_shares_the_menu_actions_engine(bpy, project, monkeypatch):
    from tik_bridge import hub_attach
    from tik_bridge.blender_setup import actions, launch
    from tik_bridge.session import EngineUnavailable

    monkeypatch.setenv("TIK_PROJECT_ROOT", str(project["root"]))
    monkeypatch.setattr(actions, "_STATE", dict(actions._STATE))
    monkeypatch.setattr(launch.ATTACH, "_engines", {})
    monkeypatch.setattr(launch, "_LOG", {"messages": []})
    opened = []
    real_open = hub_attach.open_engine

    def counting_open(root):
        opened.append(root)
        return real_open(root)

    monkeypatch.setattr(hub_attach, "open_engine", counting_open)
    handler = BlenderHandler()
    monkeypatch.setattr(launch.ATTACH, "handler_factory", lambda: handler)
    assert actions.refresh(handler) == "Untitled scene"
    assert launch.ATTACH.session().engine is actions._STATE["session"].engine
    assert len(opened) == 1  # one full read of the project, not one each

    # another machine's write (a second Engine on the same root) still shows
    other = Session(project["engine"], handler)
    assert other.new_work(project["category"].id, "main", "first").ok
    assert actions.refresh(handler).startswith("anim / Animation / v001")
    assert len(opened) == 1

    def unavailable(root):
        raise EngineUnavailable("no engine here")

    monkeypatch.setattr(launch.ATTACH, "_engines", {})
    monkeypatch.setattr(hub_attach, "open_engine", unavailable)
    monkeypatch.setattr(actions, "_STATE", dict(actions._STATE, session=None, root=None))
    assert actions.make_session(handler) == (None, "no engine here")
    assert launch._LOG["messages"] == []  # the panel's line says nothing in the console
    assert launch.ATTACH._engines == {}  # a failure is not kept


def test_addon_registers_with_fake_bpy(bpy, monkeypatch):
    import importlib.util

    from tik_bridge import blender_setup
    from tik_bridge.blender_setup import launch

    registered, menus = [], []
    bpy.types = types.SimpleNamespace(
        Operator=type("Operator", (), {}),
        Panel=type("Panel", (), {}),
        Menu=type("Menu", (), {}),
        WindowManager=type("WindowManager", (), {}),
        TOPBAR_MT_editor_menus=types.SimpleNamespace(append=menus.append, remove=menus.remove),
    )
    bpy.props = types.SimpleNamespace(
        EnumProperty=lambda **kw: ("enum", kw), StringProperty=lambda **kw: ("string", kw)
    )
    bpy.utils = types.SimpleNamespace(
        register_class=registered.append, unregister_class=registered.remove
    )
    bpy.app.handlers = types.SimpleNamespace(persistent=lambda f: f, load_post=[], save_post=[])

    spec = importlib.util.spec_from_file_location("tik_manager5_addon", blender_setup.ADDON_SOURCE)
    addon = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(addon)
    assert addon.bl_info["name"] == "Tik Manager 5"
    assert set(addon.TIK_OT_publish.__annotations__) == {"notes"}
    addon.register()
    assert registered == list(addon.CLASSES)
    assert [c.bl_label for c in addon.CLASSES[:4]] == [
        "Tik Manager",
        "New Version",
        "Publish Scene",
        "Send to Review",
    ]
    assert len(menus) == 1 and len(bpy.app.handlers.load_post) == 1
    # The hub starts Blender on a scene; loading it must not drop the attach timer.
    assert addon._attach_on_start in bpy.app.timers.persistent

    # A load (new files too) drops the ingests held for the file before; a save keeps them.
    from tik_bridge.blender_setup import actions

    calls = []
    monkeypatch.setattr(actions, "refresh", lambda: calls.append("refresh"))
    monkeypatch.setattr(launch, "notify", lambda: calls.append("notify"))
    monkeypatch.setattr(launch, "scene_replaced", lambda: calls.append("replaced"))
    (on_save,) = bpy.app.handlers.save_post
    on_save(None)
    assert calls == ["refresh", "notify"]
    calls.clear()
    (on_load,) = bpy.app.handlers.load_post
    on_load(None)
    assert calls == ["replaced", "refresh", "notify"]

    from tik_bridge import actions as shelf

    # The operators report what the attachment said; the dialog's notes reach the action.
    ran, reports = [], []
    monkeypatch.setattr(launch, "run_action", lambda action, notes: ran.append((action, notes)))
    operator = addon.TIK_OT_publish()
    operator.notes = "ready"
    operator.report = lambda level, message: reports.append((level, message))
    assert operator.execute(types.SimpleNamespace()) == {"FINISHED"}
    assert ran == [("publish", "ready")]
    review = addon.TIK_OT_send_to_review()  # sends nothing itself: it has no notes to give
    assert review.execute(types.SimpleNamespace()) == {"FINISHED"}
    assert ran[-1] == ("send_to_review", None)
    drawn = []
    layout = types.SimpleNamespace(operator=lambda name, text: drawn.append((name, text)))
    addon._draw_actions(layout)
    assert drawn[2:] == [("tik.publish", "Publish Scene"), ("tik.send_to_review", "Send to Review")]
    assert set(addon._OPERATORS) == {a.key for a in shelf.SHELF_ACTIONS}
    monkeypatch.setattr(launch, "show_hub", lambda: launch._tell("Tik Manager needs a hub"))
    hub = addon.TIK_OT_hub()
    hub.report = lambda level, message: reports.append((level, message))
    assert hub.execute(types.SimpleNamespace()) == {"CANCELLED"}
    assert reports == [({"ERROR"}, "Tik Manager needs a hub")]

    addon.unregister()
    assert registered == [] and menus == [] and bpy.app.handlers.load_post == []
    assert bpy.app.handlers.save_post == []


def test_enabler_timer_survives_loading_the_start_up_file(bpy):
    from tik_bridge import blender_setup

    enabler = {}
    exec(blender_setup.enabler_text(), enabler)
    enabler["register"]()
    assert bpy.app.timers.persistent == [enabler["_enable"]]


def test_apply_metadata_sets_fps_range_and_resolution(bpy):
    handler = BlenderHandler()
    scene = bpy.context.scene
    done = handler.apply_metadata(
        {"fps": 23.976, "start_frame": 1001, "end_frame": 1100, "resolution": [3840, 2160]}
    )
    assert done == ["Set fps 23.976", "Set frame range 1001-1100", "Set resolution 3840x2160"]
    assert handler.get_fps() == pytest.approx(23.976)
    assert (scene.frame_start, scene.frame_end, scene.use_preview_range) == (1001, 1100, False)
    render = scene.render
    assert (render.resolution_x, render.resolution_y, render.resolution_percentage) == (
        3840,
        2160,
        100,
    )
    assert handler.metadata_mismatches({"resolution": [1920, 1080]}) == [
        "The scene renders at 3840x2160; the project says 1920x1080."
    ]
    # Only one end of the range: the other stays as the scene has it.
    handler.apply_metadata({"end_frame": 1200})
    assert (scene.frame_start, scene.frame_end) == (1001, 1200)
    # Values of the wrong shape are skipped.
    assert handler.apply_metadata({"fps": "fast", "resolution": [0, 1]}) == []


def test_export_selection_writes_the_selected_objects(bpy, tmp_path):
    from .fake_bpy import add_object

    written = []
    scenes = []

    class Scene:  # hashable, as Blender's datablocks
        def __init__(self, name):
            self.name, self.camera = name + ".001", None
            links = types.SimpleNamespace(link=lambda o: linked.append(o.name))
            self.collection = types.SimpleNamespace(objects=links)
            self.render = types.SimpleNamespace()

    def new_scene(name):
        scenes.append(Scene(name))
        return scenes[-1]

    linked: list[str] = []
    bpy.data.scenes = types.SimpleNamespace(new=new_scene, remove=lambda s: scenes.remove(s))
    current = bpy.context.scene
    current.name, current.camera = "Scene", None
    for attr, value in (("fps", 25), ("fps_base", 1.0), ("resolution_x", 1920)):
        setattr(current.render, attr, value)
    current.render.resolution_y = 1080

    def write(path, blocks, path_remap="NONE"):
        (scene,) = blocks
        written.append((path, scene.name, path_remap, scene.render.fps, scene.frame_start))
        Path(path).write_text("BLEND")

    bpy.data.libraries.write = write
    handler = BlenderHandler()
    target = tmp_path / "props_v001.blend"
    with pytest.raises(RuntimeError, match="Nothing is selected"):
        handler.save_selection(str(target))
    add_object(bpy, "lamp").select_set(True)
    add_object(bpy, "floor")
    assert handler.save_selection(str(target)) == str(target)
    assert linked == ["lamp"]
    assert written == [(str(target), "Scene.001", "RELATIVE_ALL", 25, current.frame_start)]
    assert scenes == []  # the helper scene is gone from the open file
    assert bpy.data.filepath == ""  # the open file was not renamed
