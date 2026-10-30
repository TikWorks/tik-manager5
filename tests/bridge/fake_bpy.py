"""A scripted fake ``bpy`` for the Blender handler, setup and plugin tests.

Datablocks are dicts (custom properties are their items). Objects live in collections;
the view layer holds every object in the scene's collection tree. Operators record their
calls, write the files Blender would (exports, renders) and make objects (imports), and
answer ``get_rna_type()`` with the options they take, so the handler's version filter
runs for real. ``bpy.fail`` names an operator whose next run is cancelled.
"""

from __future__ import annotations

import contextlib
import os
import re
import types
from pathlib import Path


class ID(dict):
    """A datablock: custom properties are its dict items."""

    def __init__(self, name, library=None, **attrs):
        super().__init__()
        self.name = name
        self.library = library
        self.__dict__.update(attrs)

    __hash__ = object.__hash__
    __eq__ = object.__eq__

    def __bool__(self):  # a datablock is there even without custom properties
        return True

    def __repr__(self):
        return f"<{self.name}>"


class Library(ID):
    def __init__(self, name, filepath, parent=None):
        super().__init__(name, filepath=filepath, parent=parent)
        self.reloads = 0

    def reload(self):
        self.reloads += 1


class Object(ID):
    def __init__(self, name, type="MESH", library=None, data=None, **attrs):
        attrs.setdefault("users_collection", [])
        attrs.setdefault("modifiers", [])
        attrs.setdefault("constraints", [])
        attrs.setdefault("material_slots", [])
        super().__init__(name, library=library, type=type, data=data, **attrs)
        self.selected = False
        self.hidden = False

    def select_set(self, state):
        self.selected = bool(state)

    def select_get(self):
        return self.selected

    def visible_get(self):
        return not self.hidden


class ObjectLinks:
    def __init__(self, owner):
        self.owner, self.items = owner, []

    def __iter__(self):
        return iter(list(self.items))

    def link(self, item):
        if item in self.items:
            raise RuntimeError("already linked")
        self.items.append(item)
        if hasattr(item, "users_collection"):
            item.users_collection.append(self.owner)

    def unlink(self, item):
        self.items.remove(item)
        if hasattr(item, "users_collection"):
            item.users_collection.remove(self.owner)


class Collection(ID):
    def __init__(self, name, library=None):
        super().__init__(name, library=library)
        self.objects = ObjectLinks(self)
        self.children = ObjectLinks(self)

    @property
    def children_recursive(self):
        found = []
        for child in self.children.items:
            found.append(child)
            found.extend(child.children_recursive)
        return found

    @property
    def all_objects(self):
        found = list(self.objects.items)
        for child in self.children_recursive:
            found.extend(o for o in child.objects.items if o not in found)
        return found


def make_collection(name, library=None):
    return Collection(name, library=library)


class Blocks(list):
    """``bpy.data.<type>``: a list that also finds datablocks by name."""

    def __init__(self, bpy, kind):
        super().__init__()
        self.bpy, self.kind = bpy, kind

    def __contains__(self, item):
        if isinstance(item, str):
            return any(b.name == item for b in self)
        return any(b is item for b in self)

    def __getitem__(self, key):
        if isinstance(key, str):
            for block in self:
                if block.name == key:
                    return block
            raise KeyError(key)
        return super().__getitem__(key)

    def get(self, name, default=None):
        return self[name] if name in self else default

    def new(self, name):
        block = make_collection(name)
        self.append(block)
        return block

    def remove(self, block, do_unlink=True):
        self.bpy.calls.append(("remove", self.kind, block.name))
        list.remove(self, block)
        if self.kind == "libraries":
            data = self.bpy.data
            for kind in ("objects", "collections"):
                for linked in [b for b in getattr(data, kind) if b.library is block]:
                    getattr(data, kind).remove(linked)
        for owner in list(getattr(block, "users_collection", [])):
            owner.objects.unlink(block)
        for coll in self.bpy.data.collections:
            if block in coll.children.items:
                coll.children.unlink(block)
        scene = self.bpy.context.scene.collection
        if block in scene.children.items:
            scene.children.unlink(block)

    @contextlib.contextmanager
    def load(self, filepath, link=False):
        bpy = self.bpy
        bpy.calls.append(("libraries.load", filepath, link))
        data_from = types.SimpleNamespace(collections=["Rig"], objects=["body", "eyes"])
        data_to = types.SimpleNamespace(collections=[], objects=[])
        yield data_from, data_to
        library = None
        if link:  # Blender gives back what an earlier link of the same file made
            existing = next((lib for lib in bpy.data.libraries if lib.filepath == filepath), None)
            if existing is not None:
                data_to.collections = [
                    c
                    for n in data_to.collections
                    for c in bpy.data.collections
                    if c.library is existing and c.name == n
                ]
                return
            library = Library(os.path.basename(filepath), filepath)
            bpy.data.libraries.append(library)
        made = [make_collection(n, library) for n in data_to.collections]
        bpy.data.collections.extend(made)
        objects = [Object(n, library=library, data=mesh([4])) for n in data_to.objects]
        if link:  # a linked collection holds its file's objects
            objects = [Object(n, library=library, data=mesh([4])) for n in data_from.objects]
            for coll in made:
                for obj in objects:
                    coll.objects.link(obj)
        data_to.collections = made
        if not link:
            data_to.objects = objects
        bpy.data.objects.extend(objects)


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

    def remove(self, image):
        self.bpy.removed_images.append(image)


class LayerObjects:
    """``view_layer.objects``: every object in the scene's collection tree."""

    def __init__(self, bpy):
        self.bpy = bpy
        self._active = None

    @property
    def active(self):
        return self._active

    @active.setter
    def active(self, obj):
        if obj is not None and obj not in self._all():  # as Blender does
            raise RuntimeError(f"ViewLayer does not contain object {obj!r}")
        self._active = obj

    def _all(self):
        scene = self.bpy.context.scene.collection
        found = list(scene.all_objects)
        return found

    def __iter__(self):
        return iter(self._all())

    def __contains__(self, item):
        return item in self._all()

    def __len__(self):
        return len(self._all())


class Operator:
    """A ``bpy.ops`` operator: records calls, checks its options as Blender does."""

    def __init__(self, bpy, name, options, run=None):
        self.bpy, self.name, self.options, self.run = bpy, name, set(options), run

    def get_rna_type(self):
        props = {k: None for k in self.options}
        return types.SimpleNamespace(properties=props)

    def __call__(self, **kwargs):
        unknown = set(kwargs) - self.options
        if unknown:
            raise TypeError(f"{self.name}: unknown keyword {sorted(unknown)}")
        self.bpy.calls.append((self.name, kwargs, len(self.bpy.overrides)))
        if self.bpy.fail == self.name:
            self.bpy.fail = None
            raise RuntimeError(f"Error: {self.name} could not finish")
        if self.run is not None:
            self.run(**kwargs)
        return {"FINISHED"}


_SUFFIX = {"JPEG": ".jpg", "PNG": ".png", "OPEN_EXR": ".exr"}


def make_bpy(version=(4, 2, 1)):
    bpy = types.ModuleType("bpy")
    bpy.calls = []
    bpy.fail = None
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
        camera=None,
    )
    overrides = []

    @contextlib.contextmanager
    def temp_override(**kwargs):
        overrides.append(kwargs)
        yield

    bpy.overrides = overrides
    region_3d = types.SimpleNamespace(view_perspective="PERSP")
    area = types.SimpleNamespace(
        type="VIEW_3D",
        spaces=types.SimpleNamespace(active=types.SimpleNamespace(region_3d=region_3d)),
        regions=[types.SimpleNamespace(type="HEADER"), types.SimpleNamespace(type="WINDOW")],
    )
    bpy.area = area
    window = types.SimpleNamespace(screen=types.SimpleNamespace(areas=[area]))
    bpy.context = types.SimpleNamespace(
        scene=scene,
        window_manager=types.SimpleNamespace(windows=[window]),
        copy=lambda: {"copied": True},
        temp_override=temp_override,
    )
    bpy.context.view_layer = types.SimpleNamespace(objects=LayerObjects(bpy))
    scene.objects = bpy.context.view_layer.objects
    bpy.data = types.SimpleNamespace(is_dirty=False, filepath="")
    for kind in (
        "libraries",
        "collections",
        "objects",
        "cache_files",
        "sounds",
        "movieclips",
        "fonts",
        "volumes",
    ):
        setattr(bpy.data, kind, Blocks(bpy, kind))
    bpy.data.images = Images(bpy)
    bpy.removed_images = []
    timers, kept = [], []

    def register(fn, first_interval=0, persistent=False):
        timers.append(fn)
        if persistent:
            kept.append(fn)

    bpy.app = types.SimpleNamespace(
        version=version,
        background=False,
        timers=types.SimpleNamespace(
            registered=timers,
            persistent=kept,  # the ones that survive loading another file
            register=register,
            is_registered=lambda fn: fn in timers,
        ),
    )

    def abspath(path, library=None):
        if path.startswith("//"):
            base = os.path.dirname(bpy.data.filepath) or os.getcwd()
            return os.path.join(base, path[2:])
        return path

    bpy.path = types.SimpleNamespace(abspath=abspath)

    def save_as_mainfile(filepath, copy=False, relative_remap=True):
        Path(filepath).parent.mkdir(parents=True, exist_ok=True)
        Path(filepath).write_text("BLENDER")
        if not copy:
            bpy.data.filepath, bpy.data.is_dirty = filepath, False

    def save_mainfile():
        bpy.data.is_dirty = False

    def open_mainfile(filepath, display_file_selector=True):
        bpy.data.filepath = filepath

    def importer(names, cache=False):
        def run(filepath, **_kwargs):
            cache_file = None
            if cache:
                cache_file = ID(os.path.basename(filepath), filepath=filepath)
                bpy.data.cache_files.append(cache_file)
            for name in names:
                modifiers = []
                if cache_file is not None:
                    modifiers.append(
                        types.SimpleNamespace(type="MESH_SEQUENCE_CACHE", cache_file=cache_file)
                    )
                obj = Object(name, modifiers=modifiers, data=mesh([4, 4]))
                scene.collection.objects.link(obj)
                bpy.data.objects.append(obj)

        return run

    def writer(**kwargs):
        path = Path(kwargs["filepath"])
        path.parent.mkdir(parents=True, exist_ok=True)
        picked = [o.name for o in scene.objects if o.selected]
        path.write_text(f"{path.suffix} {','.join(picked)} {scene.frame_start}-{scene.frame_end}")

    def opengl(write_still=False, animation=False, view_context=True):
        image = scene.render.image_settings
        if animation:
            pattern = render.filepath
            suffix = _SUFFIX[image.file_format]
            for frame in range(scene.frame_start, scene.frame_end + 1):
                name = re.sub("#+", lambda m, f=frame: str(f).zfill(len(m.group())), pattern)
                Path(name + suffix).write_bytes(b"frame")
            bpy.renders.append(
                (
                    scene.camera.name if scene.camera else None,
                    region_3d.view_perspective,
                    (render.resolution_x, render.resolution_y),
                    image.file_format,
                    (scene.frame_start, scene.frame_end),
                )
            )
            return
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

    bpy.renders = []
    usd_textures = ["export_textures"] if version < (5, 0, 0) else []
    usd_textures += ["export_textures_mode"] if version >= (4, 3, 0) else []
    usd_orientation = (
        ["convert_orientation", "export_global_up_selection"] if version >= (4, 2, 0) else []
    )
    op = Operator
    bpy.ops = types.SimpleNamespace(
        wm=types.SimpleNamespace(
            save_as_mainfile=op(
                bpy, "save_as_mainfile", ["filepath", "copy", "relative_remap"], save_as_mainfile
            ),
            save_mainfile=op(bpy, "save_mainfile", [], save_mainfile),
            open_mainfile=op(
                bpy, "open_mainfile", ["filepath", "display_file_selector"], open_mainfile
            ),
            alembic_import=op(
                bpy,
                "alembic_import",
                ["filepath", "set_frame_range", "as_background_job"],
                importer(["pCube1", "pCube2"], cache=True),
            ),
            alembic_export=op(
                bpy,
                "alembic_export",
                [
                    "filepath",
                    "selected",
                    "start",
                    "end",
                    "xsamples",
                    "gsamples",
                    "uvs",
                    "normals",
                    "as_background_job",
                ],
                writer,
            ),
            usd_import=op(
                bpy,
                "usd_import",
                ["filepath", "import_usd_preview", "set_frame_range"],
                importer(["Stage"], cache=False),
            ),
            usd_export=op(
                bpy,
                "usd_export",
                [
                    "filepath",
                    "selected_objects_only",
                    "export_animation",
                    "export_uvmaps",
                    "export_hair",
                    "export_materials",
                    "export_mesh_colors",
                ]
                + usd_textures
                + usd_orientation,
                writer,
            ),
        ),
        export_scene=types.SimpleNamespace(
            fbx=op(
                bpy,
                "export_fbx",
                [
                    "filepath",
                    "use_selection",
                    "apply_unit_scale",
                    "bake_space_transform",
                    "bake_anim",
                    "bake_anim_use_all_bones",
                    "bake_anim_force_startend_keying",
                ],
                writer,
            )
        ),
        import_scene=types.SimpleNamespace(
            fbx=op(
                bpy,
                "import_fbx",
                ["filepath", "use_custom_normals", "use_anim"],
                importer(["Armature", "Body"]),
            )
        ),
        render=types.SimpleNamespace(opengl=opengl),
    )
    return bpy


def add_object(bpy, name, type="MESH", collection=None, **attrs):
    """An object linked into ``collection`` (default: the scene's)."""
    obj = Object(name, type=type, **attrs)
    (collection or bpy.context.scene.collection).objects.link(obj)
    bpy.data.objects.append(obj)
    return obj


def mesh(sides):
    """Mesh data with one polygon per entry of ``sides``."""
    polygons = [types.SimpleNamespace(vertices=list(range(n))) for n in sides]
    return types.SimpleNamespace(polygons=polygons, library=None)
