"""BlenderHandler against a fake ``bpy`` injected into ``sys.modules``."""

from __future__ import annotations

import contextlib
import os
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


class ID(dict):
    """A datablock: custom properties are its dict items."""

    def __init__(self, name, library=None, **attrs):
        super().__init__()
        self.name = name
        self.library = library
        self.__dict__.update(attrs)

    __hash__ = object.__hash__
    __eq__ = object.__eq__


class ObjectLinks:
    def __init__(self, owner):
        self.owner, self.items = owner, []

    def link(self, item):
        if item in self.items:
            raise RuntimeError("already linked")
        self.items.append(item)
        if hasattr(item, "users_collection"):
            item.users_collection.append(self.owner)

    def unlink(self, item):
        self.items.remove(item)
        item.users_collection.remove(self.owner)


def make_collection(name, library=None):
    coll = ID(name, library=library)
    coll.objects = ObjectLinks(coll)
    coll.children = ObjectLinks(coll)
    return coll


class Blocks(list):
    """``bpy.data.<type>``."""

    def __init__(self, bpy, kind):
        super().__init__()
        self.bpy, self.kind = bpy, kind

    def new(self, name):
        block = make_collection(name)
        self.append(block)
        return block

    @contextlib.contextmanager
    def load(self, filepath, link=False):
        bpy = self.bpy
        bpy.calls.append(("libraries.load", filepath, link))
        data_from = types.SimpleNamespace(collections=["Rig"], objects=["body", "eyes"])
        data_to = types.SimpleNamespace(collections=[], objects=[])
        yield data_from, data_to
        library = None
        if link:
            library = ID(os.path.basename(filepath), filepath=filepath, parent=None)
            bpy.data.libraries.append(library)
        data_to.collections = [make_collection(n, library) for n in data_to.collections]
        bpy.data.collections.extend(data_to.collections)
        data_to.objects = [ID(n, library=library, users_collection=[]) for n in data_to.objects]
        bpy.data.objects.extend(data_to.objects)


class Image:
    def __init__(self, bpy, path):
        self.bpy, self.path = bpy, path

    def scale(self, width, height):
        self.bpy.calls.append(("image.scale", width, height))

    def save(self):
        Path(self.path).write_bytes(b"small jpg")


class Images(list):
    def __init__(self, bpy):
        super().__init__()
        self.bpy = bpy

    def load(self, path):
        image = Image(self.bpy, path)
        self.append(image)
        return image


def make_bpy():
    bpy = types.ModuleType("bpy")
    bpy.calls = []
    render = types.SimpleNamespace(
        resolution_x=1920,
        resolution_y=1080,
        resolution_percentage=50,
        filepath="//render/",
        use_file_extension=False,
        fps=24,
        fps_base=1.0,
        image_settings=types.SimpleNamespace(
            media_type="VIDEO", file_format="FFMPEG", color_mode="RGBA"
        ),
    )
    scene = types.SimpleNamespace(
        render=render,
        frame_start=1,
        frame_end=250,
        frame_current=42,
        use_preview_range=False,
        frame_preview_start=1,
        frame_preview_end=250,
        collection=make_collection("Scene Collection"),
    )
    overrides = []

    @contextlib.contextmanager
    def temp_override(**kwargs):
        overrides.append(kwargs)
        yield

    bpy.overrides = overrides
    bpy.context = types.SimpleNamespace(
        scene=scene,
        window_manager=types.SimpleNamespace(windows=[]),
        copy=lambda: {"copied": True},
        temp_override=temp_override,
    )
    bpy.data = types.SimpleNamespace(is_dirty=False, filepath="")
    bpy.data.libraries = Blocks(bpy, "libraries")
    bpy.data.collections = Blocks(bpy, "collections")
    bpy.data.objects = Blocks(bpy, "objects")
    bpy.removed_images = []
    bpy.data.images = types.SimpleNamespace(load=Images(bpy).load, remove=bpy.removed_images.append)
    bpy.app = types.SimpleNamespace(version=(4, 2, 1), background=False)
    bpy.path = types.SimpleNamespace(abspath=lambda p: p)

    def save_as_mainfile(filepath):
        bpy.calls.append(("save_as_mainfile", filepath))
        Path(filepath).write_text("BLENDER")
        bpy.data.filepath, bpy.data.is_dirty = filepath, False

    def save_mainfile():
        bpy.calls.append(("save_mainfile",))
        bpy.data.is_dirty = False

    def open_mainfile(filepath, display_file_selector=True):
        bpy.calls.append(("open_mainfile", filepath, display_file_selector))
        bpy.data.filepath = filepath

    def alembic_import(filepath, set_frame_range=True):
        bpy.calls.append(("alembic_import", filepath, set_frame_range, len(overrides)))
        for name in ("pCube1", "pCube2"):
            obj = ID(name, users_collection=[])
            scene.collection.objects.link(obj)
            bpy.data.objects.append(obj)

    def opengl(write_still=False):
        image = scene.render.image_settings
        bpy.calls.append(
            (
                "opengl",
                write_still,
                render.filepath,
                (render.resolution_x, render.resolution_y, render.resolution_percentage),
                (image.media_type, image.file_format, image.color_mode),
                len(overrides),
            )
        )
        Path(render.filepath).write_bytes(b"big jpg")

    bpy.ops = types.SimpleNamespace(
        wm=types.SimpleNamespace(
            save_as_mainfile=save_as_mainfile,
            save_mainfile=save_mainfile,
            open_mainfile=open_mainfile,
            alembic_import=alembic_import,
        ),
        render=types.SimpleNamespace(opengl=opengl),
    )
    return bpy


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
    assert bpy.calls[-1] == ("save_as_mainfile", str(target))
    assert handler.current_scene() == str(target)
    bpy.calls.clear()
    handler.save(str(target))
    assert bpy.calls == [("save_mainfile",)]
    with pytest.raises(ValueError, match=r"\.ma"):
        handler.save_as(str(tmp_path / "x.ma"))

    bpy.data.is_dirty = True
    assert handler.is_modified()
    with pytest.raises(RuntimeError, match="unsaved"):
        handler.open(str(tmp_path / "b.blend"), force=False)
    handler.open(str(tmp_path / "b.blend"))
    assert bpy.calls[-1] == ("open_mainfile", str(tmp_path / "b.blend"), False)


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
    call = [c for c in bpy.calls if c[0] == "alembic_import"][0]
    assert call[2] is False and call[3] == 1  # no frame range change, inside an override
    assert [o.name for o in abc.objects.items] == ["pCube1", "pCube2"]
    assert bpy.context.scene.collection.objects.items == []  # moved into the new collection

    # Stamps on linked datablocks belong to the upstream file: skipped.
    linked[0][STAMP_ID_PROP] = "pub-model"
    indirect = ID("indirect.blend", filepath="/x/indirect.blend", parent=library)
    indirect[STAMP_ID_PROP] = "pub-indirect"
    bpy.data.libraries.append(indirect)

    assert handler.read_input_stamps() == ["pub-rig", "pub-set", "pub-fx"]
    handler.write_input_stamp(appended, "pub-set", 3)
    assert ("pub-set", 3, appended) in list(handler.iter_input_stamps())

    with pytest.raises(ValueError, match="mode"):
        handler.ingest(rig, "x", 1, mode="sublayer")
    with pytest.raises(ValueError, match=r"\.usd"):
        handler.ingest("/x/a.usd", "x", 1)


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

    handler.ingest(str(project["root"] / "ALEMBIC_fx_v001.abc"), "pub-fx", 1)
    up = session.increment_version("with fx")
    assert up.ok, up.message
    assert up.work_version.body["inputs"] == ["pub-fx"]
    assert session.publish("first").ok


def test_blender_actions_and_addon_install(bpy, project, tmp_path, monkeypatch):
    import ast

    from tik_bridge import blender_setup
    from tik_bridge.blender_setup import actions

    monkeypatch.setenv("TIK_PROJECT_ROOT", str(project["root"]))
    monkeypatch.setattr(actions, "_STATE", dict(actions._STATE))
    handler = BlenderHandler()
    items = actions.category_items(handler)
    assert [label for _id, label, _d in items] == ["SEQ01 / SH010 / anim / Animation"]
    assert actions.context_label(handler, refresh=True) == "Untitled scene"
    assert actions.run("save", handler=handler)[0] == "ERROR"
    assert actions.new_work("", "main", handler=handler)[0] == "ERROR"
    level, message = actions.new_work(items[0][0], "main", "first", handler=handler)
    assert (level, message) == ("INFO", "Saved anim_Animation_main v001.")
    assert actions.context_label(handler) == "anim / Animation / v001, yours"
    assert actions.run("publish", "go", handler=handler)[0] == "INFO"
    level, message = actions.run("save", handler=handler)
    assert level == "WARNING" and message.startswith("Save became Increment Version")
    assert actions.context_label(handler) == "anim / Animation / v002, yours"

    path = blender_setup.install_addon(str(tmp_path / "addons"))
    text = Path(path).read_text()
    tree = ast.parse(text, feature_version=(3, 9))
    assign = next(
        n for n in tree.body if isinstance(n, ast.Assign) and n.targets[0].id == "TIK_PATHS"
    )
    paths = ast.literal_eval(assign.value)
    assert Path(paths[0], "tik_bridge").is_dir()
    assert any(isinstance(n, ast.Assign) and n.targets[0].id == "bl_info" for n in tree.body)


def test_addon_registers_with_fake_bpy(bpy):
    import importlib.util

    from tik_bridge import blender_setup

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
    assert set(addon.TIK_OT_action.__annotations__) == {"action"}
    assert set(addon.TIK_OT_new_work.__annotations__) == {"category", "work_name"}
    addon.register()
    assert registered == list(addon.CLASSES)
    assert len(menus) == 1 and len(bpy.app.handlers.load_post) == 1
    assert bpy.types.WindowManager.tik_notes[0] == "string"
    addon.unregister()
    assert registered == [] and menus == [] and bpy.app.handlers.load_post == []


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
