"""Blender handler, ported from TM4's ``dcc/blender/main.py``, ``utils.py`` and ``ingest/``.

``bpy`` is imported inside each method, so this module imports outside Blender
(tests inject a fake ``bpy``).

The thumbnail is TM4's: an OpenGL render of the viewport (``render.opengl``
with an overridden 3D View context) at a multiple of the thumbnail size, then
loaded back, scaled down and saved; every render setting it touches is put
back afterwards (TM4's ``keep_scene_settings``, trimmed to what is touched).

Blender has no Qt; ``main_window`` gives Blender's own window on Windows (so the
hub can stay in front of it), else None. The menu and sidebar panel are
Blender-native (``tik_bridge.blender_setup``); see there.

Operators change their options between Blender versions (``export_textures``
became ``export_textures_mode`` in 5.0, USD orientation options came in 4.2):
``call_operator`` passes only the options the running Blender has, so the
export and import methods here, and the plugins that call them, work from 3.1
to 5.x.

Input stamps are two custom properties, ``tik_publish_version_id`` and
``tik_publish_version_number``:

- a linked (``mode="reference"``) ``.blend`` is stamped on its ``Library``
  datablock, the one local ID that stands for the link (linked collections and
  objects are read-only);
- an appended (``mode="import"``) ``.blend`` or an imported Alembic lands in a
  new collection named after the file, and that collection is stamped.

``read_input_stamps`` skips stamps on linked IDs and on indirect libraries:
those are the inputs of the upstream file, not of this one.

Python 3.9 syntax: this file runs inside Blender.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
from typing import Any, Dict, Iterator, List, Mapping, Optional, Tuple

from tik_bridge.handlers.base import DccHandler, FrameRanges, remap_path

__all__ = [
    "BlenderHandler",
    "STAMP_ID_PROP",
    "STAMP_INGEST_PROP",
    "STAMP_NUMBER_PROP",
    "THUMBNAIL_SUPERSAMPLE",
    "call_operator",
    "selected",
]

STAMP_ID_PROP = "tik_publish_version_id"
STAMP_NUMBER_PROP = "tik_publish_version_number"
#: How a stamped datablock came in (role, mode, ingestor), for the scene inventory.
STAMP_INGEST_PROP = "tik_ingest"

USD_EXTENSIONS = (".usd", ".usda", ".usdc", ".usdz")

#: TM4 rendered the thumbnail 10x larger and scaled it down, for smooth edges; 4x is enough,
#: and less for a big thumbnail: its longer side never renders above ``THUMBNAIL_RENDER_MAX``
#: (or its own size), so a save stays quick (TM5-195).
THUMBNAIL_SUPERSAMPLE = 4
THUMBNAIL_RENDER_MAX = 1920

_IMAGE_FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG"}
#: Preview format -> Blender's image file format.
_PREVIEW_FORMATS = {"jpg": "JPEG", "png": "PNG", "exr": "OPEN_EXR"}


#: Other mounts of the projects root -> this machine's, applied after each load.
_REMAP: Dict[str, str] = {}
#: The data blocks whose ``filepath`` a remap rewrites.
_REMAP_BLOCKS = ("images", "libraries", "cache_files", "movieclips", "sounds", "volumes")


def _persistent(fn):
    """``bpy.app.handlers.persistent``: the handler survives loading another file."""
    try:
        from bpy.app.handlers import persistent
    except ImportError:
        return fn
    return persistent(fn)


@_persistent
def _remap_blend(*_args) -> int:
    """Rewrite file paths under another mount of the projects root; how many changed."""
    if not _REMAP:
        return 0
    data = _bpy().data
    changed = 0
    for kind in _REMAP_BLOCKS:
        for block in getattr(data, kind, None) or []:
            path = getattr(block, "filepath", "")
            mapped = remap_path(path, _REMAP) if path else path
            if mapped != path:
                mapped = _native(mapped)  # remap_path gives forward slashes
                block.filepath = mapped
                changed += 1
                if kind == "libraries":  # a library is only read again when reloaded
                    try:
                        block.reload()
                    except Exception as exc:  # still unreadable: the other paths go on
                        print("tik_bridge: could not reload library %s: %s" % (mapped, exc))
    return changed


def _native(path) -> str:
    """An absolute path as Blender should get it: Blender reads any path that starts
    with ``//`` as relative to the open ``.blend``, so a UNC path keeps its backslashes
    on Windows (``\\\\server\\share``, never ``//server/share``) and extra leading
    slashes are dropped elsewhere. Only for paths TM5 builds, never for ``//`` relative
    paths read back from Blender."""
    text = str(path)
    if os.name == "nt":
        return os.path.normpath(text)
    if text.startswith("//"):
        return "/" + text.lstrip("/")
    return text


def _bpy():
    import bpy

    return bpy


def override_context():
    """A context dict pointing at a 3D View (TM4's ``get_override_context``)."""
    bpy = _bpy()
    context = bpy.context.copy()
    for window in bpy.context.window_manager.windows:
        context["window"] = window
        context["screen"] = window.screen
        for area in window.screen.areas:
            if area.type in ("VIEW_3D", "IMAGE_EDITOR"):
                context["area"] = area
                for region in area.regions:
                    if region.type == "WINDOW":
                        context["region"] = region
                        return context
                return context
    return context


def _view_3d():
    """The first 3D Viewport area of any window, or None."""
    for window in _bpy().context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                return area
    return None


@contextlib.contextmanager
def _viewport_context():
    bpy = _bpy()
    temp_override = getattr(bpy.context, "temp_override", None)
    if temp_override is None:  # Blender < 3.2
        yield
        return
    with temp_override(**override_context()):
        yield


@contextlib.contextmanager
def _kept(owner, *names):
    """Put ``owner``'s attributes ``names`` back afterwards."""
    stored = [(name, getattr(owner, name)) for name in names if hasattr(owner, name)]
    try:
        yield
    finally:
        for name, value in stored:
            setattr(owner, name, value)


def _background_state(bpy) -> str:
    """What background Blender can tell a change by (it has no working ``is_dirty``): the
    scene's frame range, fps and resolution, how many of each kind of data there is, and
    each object's transform, data and keys. Edits inside a mesh with the same counts go
    unseen; validators' fixes and scripts that add, remove or move things do not."""
    parts = []  # type: List[Any]
    scene = bpy.context.scene
    render = getattr(scene, "render", None)
    for owner, attrs in (
        (scene, ("name", "frame_start", "frame_end", "frame_current", "camera")),
        (render, ("fps", "fps_base", "resolution_x", "resolution_y", "resolution_percentage")),
    ):
        for attr in attrs:
            value = getattr(owner, attr, None)
            parts.append(getattr(value, "name", value))
    data = bpy.data
    for kind in (
        "objects", "meshes", "materials", "collections", "libraries", "images", "cameras",
        "lights", "actions", "node_groups", "scenes", "cache_files", "worlds", "texts",
    ):  # fmt: skip
        found = getattr(data, kind, None)
        parts.append((kind, len(found) if found is not None else None))
    for obj in getattr(data, "objects", ()):
        item = [getattr(obj, "name", None), getattr(obj, "type", None)]
        for attr in ("location", "rotation_euler", "scale"):
            item.append(tuple(round(float(v), 6) for v in getattr(obj, attr, ()) or ()))
        own = getattr(obj, "data", None)
        item.append(getattr(own, "name", None))
        for count in ("vertices", "polygons"):
            item.append(len(getattr(own, count, ()) or ()))
        animation = getattr(obj, "animation_data", None)
        action = getattr(animation, "action", None)
        for curve in getattr(action, "fcurves", ()) or ():
            item.append(
                tuple((round(k.co[0], 4), round(k.co[1], 6)) for k in curve.keyframe_points)
            )
        parts.append(tuple(item))
    for library in getattr(data, "libraries", ()):
        parts.append(getattr(library, "filepath", None))
    return repr(parts)


class BlenderHandler(DccHandler):
    name = "blender"
    formats = [".blend"]
    #: What it does (TM5-155; tests/bridge/test_capabilities.py keeps it true).
    CAPABILITIES = frozenset(
        {
            "save_selection",
            "thumbnail",
            "ingest",
            "fps",
            "ranges",
            "resolution",
            "project",
            "cameras",
        }
    )
    thumbnails_enabled = True
    single_range = True

    def get_dcc_version(self) -> str:
        return ".".join(str(v) for v in _bpy().app.version[:3])

    # -- save / open -----------------------------------------------------------------

    #: Background Blender only: (file, state) when this handler last saved or opened it.
    _saved_state = None  # type: Optional[tuple]

    def _mark_saved(self) -> None:
        bpy = _bpy()
        if getattr(bpy.app, "background", False):
            self._saved_state = (bpy.data.filepath, _background_state(bpy))

    def _save_as(self, abs_path: str) -> str:
        _bpy().ops.wm.save_as_mainfile(filepath=abs_path)
        self._mark_saved()
        return abs_path

    def _save(self, abs_path: str) -> None:
        _bpy().ops.wm.save_mainfile()
        self._mark_saved()

    def selection_count(self) -> int:
        return len(_selected_objects())

    def _save_selection(self, abs_path: str) -> str:
        """Write the selected objects (and what they use) to a .blend of their own, in a
        scene with this scene's frame range, fps and resolution. The open file is untouched."""
        bpy = _bpy()
        current = bpy.context.scene
        objects = _selected_objects()
        scene = bpy.data.scenes.new(current.name)
        try:
            for obj in objects:
                scene.collection.objects.link(obj)
            for attr in ("frame_start", "frame_end"):
                setattr(scene, attr, getattr(current, attr))
            for attr in ("fps", "fps_base", "resolution_x", "resolution_y"):
                setattr(scene.render, attr, getattr(current.render, attr))
            if current.camera in objects:
                scene.camera = current.camera
            bpy.data.libraries.write(str(abs_path), {scene}, path_remap="RELATIVE_ALL")
        finally:
            bpy.data.scenes.remove(scene)
        return abs_path

    def open(self, abs_path: str, force: bool = True) -> None:
        # Blender never prompts from Python, so "not force" means refuse.
        if not force and self.is_modified():
            raise RuntimeError("the open file has unsaved changes")
        _bpy().ops.wm.open_mainfile(filepath=str(abs_path), display_file_selector=False)
        self._mark_saved()

    def is_modified(self) -> bool:
        """``bpy.data.is_dirty``, except in background Blender (``blender -b``, headless
        publish), where it is always true: there the scene is compared with what it was
        when this handler last saved or opened it, so a headless publish does not save two
        needless work versions. A file this handler did not open counts as changed."""
        bpy = _bpy()
        if not getattr(bpy.app, "background", False):
            return bool(bpy.data.is_dirty)
        saved = self._saved_state
        if saved is None or saved[0] != bpy.data.filepath:
            return True
        return _background_state(bpy) != saved[1]

    def current_scene(self) -> Optional[str]:
        path = _bpy().data.filepath
        return os.path.abspath(path) if path else None

    # -- thumbnail ------------------------------------------------------------------------

    def _capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
        bpy = _bpy()
        if bpy.app.background:
            return False  # no viewport to render
        scene = bpy.context.scene
        render = scene.render
        image_settings = render.image_settings
        ext = os.path.splitext(abs_path)[1].lower()
        with (
            _kept(
                render,
                "resolution_x",
                "resolution_y",
                "resolution_percentage",
                "filepath",
                "use_file_extension",
            ),
            _kept(image_settings, "media_type", "file_format", "color_mode"),
        ):
            if hasattr(image_settings, "media_type"):  # Blender 5.0+
                image_settings.media_type = "IMAGE"
            image_settings.file_format = _IMAGE_FORMATS.get(ext, "JPEG")
            image_settings.color_mode = "RGB"
            render.filepath = _native(abs_path)
            render.use_file_extension = True
            fits = THUMBNAIL_RENDER_MAX // max(width, height, 1)
            scale = max(1, min(THUMBNAIL_SUPERSAMPLE, fits))
            render.resolution_x = width * scale
            render.resolution_y = height * scale
            render.resolution_percentage = 100
            try:
                with _viewport_context():
                    bpy.ops.render.opengl(write_still=True)
            except TypeError:  # TM4: the override is refused by some versions
                bpy.ops.render.opengl(write_still=True)
        image = bpy.data.images.load(abs_path)
        try:
            image.scale(width, height)
            image.save()
        finally:
            bpy.data.images.remove(image)
        return True

    # -- preview (TM4's extension/preview.py) -------------------------------------------------

    def cameras(self) -> List[str]:
        """The names of the scene's cameras."""
        return [o.name for o in _bpy().context.scene.objects if o.type == "CAMERA"]

    def playblast(self, pattern: str, camera: str, frames, size, file_format: str) -> None:
        """Render the viewport through ``camera`` over ``frames`` (``(start, end)``) to
        ``pattern`` (``.../cam.####``; Blender adds the extension). Everything it changes
        (the scene's camera and range, the render settings, the viewport's view) is put
        back afterwards, also when the render fails."""
        bpy = _bpy()
        scene = bpy.context.scene
        render = scene.render
        image_settings = render.image_settings
        area = _view_3d()
        if area is None:
            raise RuntimeError("there is no 3D Viewport to render the preview from")
        view = area.spaces.active.region_3d
        width, height = size
        with (
            _kept(scene, "camera", "frame_start", "frame_end"),
            _kept(
                render,
                "resolution_x",
                "resolution_y",
                "resolution_percentage",
                "filepath",
                "use_file_extension",
            ),
            _kept(image_settings, "media_type", "file_format", "color_mode"),
            _kept(view, "view_perspective"),
        ):
            scene.camera = bpy.data.objects[camera]
            scene.frame_start, scene.frame_end = int(frames[0]), int(frames[1])
            if hasattr(image_settings, "media_type"):  # Blender 5.0+
                image_settings.media_type = "IMAGE"
            image_settings.file_format = _PREVIEW_FORMATS[file_format]
            image_settings.color_mode = "RGB"
            render.filepath = _native(pattern)
            render.use_file_extension = True
            render.resolution_x, render.resolution_y = int(width), int(height)
            render.resolution_percentage = 100
            view.view_perspective = "CAMERA"
            temp_override = getattr(bpy.context, "temp_override", None)
            region = next((r for r in area.regions if r.type == "WINDOW"), None)
            if temp_override is None:  # Blender < 3.2
                bpy.ops.render.opengl(animation=True, view_context=True)
            else:
                with temp_override(area=area, region=region):
                    bpy.ops.render.opengl(animation=True, view_context=True)

    # -- timeline --------------------------------------------------------------------------

    def get_ranges(self) -> Optional[FrameRanges]:
        # TM4 reported [start, start, end, end]; the preview range, when on, is the inner pair.
        scene = _bpy().context.scene
        start, end = float(scene.frame_start), float(scene.frame_end)
        if getattr(scene, "use_preview_range", False):
            return FrameRanges(
                start, float(scene.frame_preview_start), float(scene.frame_preview_end), end
            )
        return FrameRanges(start, start, end, end)

    def set_ranges(self, ranges) -> None:
        if not isinstance(ranges, FrameRanges):
            ranges = FrameRanges.from_list(ranges)
        scene = _bpy().context.scene
        scene.frame_start = int(ranges.start)
        scene.frame_end = int(ranges.end)
        inner = (ranges.min, ranges.max) != (ranges.start, ranges.end)
        scene.use_preview_range = inner
        if inner:
            scene.frame_preview_start = int(ranges.min)
            scene.frame_preview_end = int(ranges.max)

    def get_fps(self) -> Optional[float]:
        render = _bpy().context.scene.render
        return float(render.fps) / float(render.fps_base or 1.0)

    def set_fps(self, fps: float) -> None:
        # Blender stores fps / fps_base: 29.97 is 30 / 1.001.
        render = _bpy().context.scene.render
        whole = int(round(fps))
        render.fps = whole
        render.fps_base = 1.0 if whole == fps else whole / float(fps)

    def get_resolution(self) -> Optional[Tuple[int, int]]:
        render = _bpy().context.scene.render
        return int(render.resolution_x), int(render.resolution_y)

    def set_resolution(self, width: int, height: int) -> None:
        render = _bpy().context.scene.render
        render.resolution_x = int(width)
        render.resolution_y = int(height)
        render.resolution_percentage = 100

    def get_current_frame(self) -> Optional[float]:
        return float(_bpy().context.scene.frame_current)

    def _set_project_context(self, root: str, remap: Mapping[str, str], done: List[str]):
        """Blender has no project; other mounts of the projects root are remapped in the
        file's images, libraries and caches after each load (and now)."""
        _REMAP.clear()
        _REMAP.update(remap)
        if not remap:
            return
        bpy = _bpy()
        handlers = getattr(bpy.app, "handlers", None)
        if handlers is not None and _remap_blend not in handlers.load_post:
            handlers.load_post.append(_remap_blend)
        changed = _remap_blend()
        if changed:
            plural = "" if changed == 1 else "s"
            done.append("Remapped %d file path%s to this machine" % (changed, plural))

    def main_window(self):
        """Blender has no Qt window; on Windows its own main window, so the hub stays in
        front of it."""
        return _ghost_window()

    # -- input stamps ----------------------------------------------------------------------------

    def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
        node[STAMP_ID_PROP] = str(publish_version_id)
        node[STAMP_NUMBER_PROP] = int(number)

    def iter_input_stamps(self):
        data = _bpy().data
        for collection in (data.libraries, data.collections, data.objects):
            for block in collection:
                if getattr(block, "library", None) is not None:
                    continue  # linked from another file: that file's input
                if getattr(block, "parent", None) is not None and collection is data.libraries:
                    continue  # an indirect library, linked by a linked file
                publish_version_id = block.get(STAMP_ID_PROP)
                if not publish_version_id:
                    continue
                try:
                    number = int(block.get(STAMP_NUMBER_PROP) or 0)
                except (TypeError, ValueError):
                    number = 0
                yield str(publish_version_id), number, block

    # -- the scene inventory ---------------------------------------------------------------------

    def read_input_paths(self) -> List[str]:
        """The files this file links (direct libraries) and its caches read, absolute."""
        data = _bpy().data
        paths = []
        for library in data.libraries:
            if getattr(library, "parent", None) is None:
                paths.append(_abspath(library.filepath))
        for cache in getattr(data, "cache_files", ()):
            if getattr(cache, "library", None) is None and cache.filepath:
                paths.append(_abspath(cache.filepath))
        return paths

    def write_ingest_info(self, node, info: Mapping[str, Any]) -> None:
        node[STAMP_INGEST_PROP] = json.dumps(dict(info))

    def ingest_info(self, node) -> dict:
        try:
            info = json.loads(node.get(STAMP_INGEST_PROP) or "{}")
        except (TypeError, ValueError):
            return {}
        return info if isinstance(info, dict) else {}

    def input_objects(self, node) -> list:
        """The objects a stamped datablock brought in: a Library's linked objects, or a
        collection's objects (nested ones too)."""
        if _is_library(node):
            return [o for o in _bpy().data.objects if getattr(o, "library", None) is node]
        found = getattr(node, "all_objects", None)
        return list(found if found is not None else node.objects)

    def select_nodes(self, nodes) -> None:
        objects = []
        seen = set()
        for node in nodes:
            for o in self.input_objects(node):
                if o not in seen:
                    seen.add(o)
                    objects.append(o)
        select_objects(objects)

    def remove_input(self, node) -> None:
        """Unlink a library (its linked data goes with it), or delete a collection and the
        objects in it."""
        data = _bpy().data
        if _is_library(node):
            data.libraries.remove(node)
            return
        for obj in self.input_objects(node):
            data.objects.remove(obj, do_unlink=True)
        for child in list(getattr(node, "children_recursive", ())):
            data.collections.remove(child)
        data.collections.remove(node)

    def replace_input(self, node, abs_path: str) -> bool:
        """Point a linked library, or the Alembic / USD cache an import reads, at
        ``abs_path`` and reload it; the artist's overrides and modifiers stay. Caches are
        repathed only when ``abs_path`` is itself an Alembic / USD file: appended
        ``.blend`` and FBX imports cannot be repathed."""
        path = _native(abs_path)
        if _is_library(node):
            node.filepath = path
            node.reload()
            return True
        ext = os.path.splitext(path)[1].lower()
        if ext != ".abc" and ext not in USD_EXTENSIONS:
            return False  # an appended .blend's caches read other files
        caches = cache_files(self.input_objects(node))
        if not caches:
            return False
        for cache in caches:
            cache.filepath = path
        return True

    # -- ingest (TM4's ingest/) ---------------------------------------------------------------

    def _new_collection(self, abs_path: str):
        bpy = _bpy()
        name = os.path.splitext(os.path.basename(str(abs_path)))[0]
        collection = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(collection)
        return collection

    def link_blend(self, abs_path: str):
        """Link a ``.blend``'s collections into the scene (TM4). Returns its Library; a
        file that is already linked keeps its Library and collections."""
        bpy = _bpy()
        with bpy.data.libraries.load(str(abs_path), link=True) as (data_from, data_to):
            data_to.collections = list(data_from.collections)
        children = bpy.context.scene.collection.children
        for collection in data_to.collections:
            # Linking a child twice raises; compare datablocks, not names (a local and a
            # linked collection can share a name).
            if collection is not None and not any(c == collection for c in children):
                children.link(collection)
        target = os.path.normcase(os.path.abspath(str(abs_path)))
        for library in bpy.data.libraries:
            path = bpy.path.abspath(library.filepath)
            if os.path.normcase(os.path.abspath(path)) == target:
                return library
        raise RuntimeError("Blender linked %s but no library points at it" % abs_path)

    def append_blend(self, abs_path: str):
        """Append a ``.blend``'s objects (TM4) into a new collection. Returns the collection."""
        bpy = _bpy()
        with bpy.data.libraries.load(str(abs_path), link=False) as (data_from, data_to):
            data_to.objects = list(data_from.objects)
        collection = self._new_collection(abs_path)
        for obj in data_to.objects:
            if obj is not None:
                collection.objects.link(obj)
        return collection

    def _import_into_collection(self, abs_path: str, operator: str, **options):
        """Run an import operator and gather the objects it made into a new collection
        named after the file (TM4 left them loose in the scene)."""
        bpy = _bpy()
        before = set(bpy.data.objects)
        call_operator(operator, filepath=str(abs_path), **options)
        collection = self._new_collection(abs_path)
        for obj in bpy.data.objects:
            if obj in before:
                continue
            for owner in list(obj.users_collection):
                owner.objects.unlink(obj)
            collection.objects.link(obj)
        return collection

    def import_alembic(self, abs_path: str, set_frame_range: bool = False):
        """Import an Alembic (TM4); the scene's frame range stays."""
        return self._import_into_collection(
            abs_path, "wm.alembic_import", set_frame_range=set_frame_range, as_background_job=False
        )

    def import_fbx(self, abs_path: str):
        """Import an FBX with its custom normals and animation (TM4 passed ``bake_anim``,
        which the FBX importer does not have)."""
        return self._import_into_collection(
            abs_path, "import_scene.fbx", use_custom_normals=True, use_anim=True
        )

    def import_usd(self, abs_path: str):
        """Import a USD file with its preview materials; the scene's frame range stays
        (Blender's default changes it)."""
        return self._import_into_collection(
            abs_path, "wm.usd_import", import_usd_preview=True, set_frame_range=False
        )

    def ingest(self, abs_path: str, publish_version_id: str, number: int, mode: str = "reference"):
        """Bring a published file in and stamp it. Returns the stamped datablocks.

        ``.blend``: linked (``mode="reference"``, stamps the Library) or appended
        (``"import"``, stamps the new collection). Alembic, FBX and USD are always
        imported into a new collection, which is stamped.
        """
        if mode not in ("reference", "import"):
            raise ValueError("mode must be 'reference' or 'import', not %r" % mode)
        ext = os.path.splitext(str(abs_path))[1].lower()
        if ext == ".blend":
            block = (
                self.link_blend(abs_path) if mode == "reference" else self.append_blend(abs_path)
            )
        elif ext == ".abc":
            block = self.import_alembic(abs_path)
        elif ext == ".fbx":
            block = self.import_fbx(abs_path)
        elif ext in USD_EXTENSIONS:
            block = self.import_usd(abs_path)
        else:
            raise ValueError("Blender cannot ingest %r files" % ext)
        self.write_input_stamp(block, publish_version_id, number)
        return [block]

    # -- export (the extractors call these) ---------------------------------------------------

    def export_alembic(self, abs_path: str, objects, frames=None) -> None:
        """Write ``objects`` to an Alembic; ``frames`` is ``(start, end, samples)`` or None
        for the current frame."""
        scene = _bpy().context.scene
        start, end, samples = frames or (scene.frame_current, scene.frame_current, 1)
        with selected(objects):
            call_operator(
                "wm.alembic_export",
                filepath=_native(abs_path),
                selected=True,
                start=int(start),
                end=int(end),
                xsamples=int(samples),
                gsamples=int(samples),
                uvs=True,
                normals=True,
                as_background_job=False,
            )

    def export_fbx(self, abs_path: str, objects, frames=None) -> None:
        """Write ``objects`` to an FBX; ``frames`` ``(start, end)`` bakes their animation.
        The FBX exporter bakes the scene's range, so it is set for the export and put
        back (TM4 passed range arguments the exporter does not have)."""
        scene = _bpy().context.scene
        with selected(objects), _kept(scene, "frame_start", "frame_end"):
            if frames:
                scene.frame_start, scene.frame_end = int(frames[0]), int(frames[1])
            call_operator(
                "export_scene.fbx",
                filepath=_native(abs_path),
                use_selection=True,
                apply_unit_scale=True,
                bake_space_transform=True,
                bake_anim=bool(frames),
                bake_anim_use_all_bones=True,
                bake_anim_force_startend_keying=True,
            )

    def export_usd(self, abs_path: str, objects, frames=None) -> None:
        """Write ``objects`` to USD with materials, UVs and hair; ``frames`` ``(start,
        end)`` writes animation over that range (the scene's range, put back after)."""
        scene = _bpy().context.scene
        with selected(objects), _kept(scene, "frame_start", "frame_end"):
            if frames:
                scene.frame_start, scene.frame_end = int(frames[0]), int(frames[1])
            call_operator(
                "wm.usd_export",
                filepath=_native(abs_path),
                selected_objects_only=True,
                export_animation=bool(frames),
                export_uvmaps=True,
                export_hair=True,
                export_materials=True,
                export_mesh_colors=True,
                # Before Blender 5.0 a flag; 4.3 added the mode that replaced it.
                export_textures=True,
                export_textures_mode="NEW",
                convert_orientation=True,
                export_global_up_selection="Y",
            )

    def save_copy(self, abs_path: str) -> None:
        """Save a copy of the open file, relative paths remapped to the copy's folder; the
        open file keeps its name and its unsaved changes."""
        call_operator(
            "wm.save_as_mainfile",
            viewport=False,
            filepath=_native(abs_path),
            copy=True,
            relative_remap=True,
        )


# -- helpers the handler and the plugins share --------------------------------------------------


def _abspath(path: str) -> str:
    return os.path.normpath(os.path.abspath(_bpy().path.abspath(path)))


def _is_library(node) -> bool:
    return hasattr(node, "filepath") and hasattr(node, "reload")


def operator_options(operator: str) -> Optional[set]:
    """The option names Blender's ``operator`` (``"wm.usd_export"``) takes, or None when
    it cannot say."""
    group, name = operator.split(".")
    op = getattr(getattr(_bpy().ops, group), name)
    try:
        return set(op.get_rna_type().properties.keys())
    except Exception:  # an operator without RNA info: pass everything through
        return None


def call_operator(operator: str, viewport: bool = True, **options) -> None:
    """Run ``bpy.ops.<operator>`` with the ``options`` this Blender knows (the names
    change between versions: ``export_textures`` became ``export_textures_mode`` in 5.0),
    inside a 3D View override. A cancelled operator raises ``RuntimeError``."""
    known = operator_options(operator)
    if known is not None:
        options = {k: v for k, v in options.items() if k in known}
    group, name = operator.split(".")
    op = getattr(getattr(_bpy().ops, group), name)
    if viewport:
        with _viewport_context():
            result = op(**options)
    else:
        result = op(**options)
    if result is not None and "FINISHED" not in set(result):
        raise RuntimeError("Blender's %s did not finish (%s)" % (operator, ", ".join(result)))


def _view_layer_objects() -> list:
    bpy = _bpy()
    layer = getattr(bpy.context, "view_layer", None)
    return list(layer.objects) if layer is not None else list(bpy.context.scene.objects)


def _selected_objects() -> list:
    found = []
    for obj in _view_layer_objects():
        try:
            if obj.select_get():
                found.append(obj)
        except RuntimeError:  # not in the view layer
            pass
    return found


def select_objects(objects) -> None:
    """Select exactly ``objects`` (the first in the view layer becomes active); objects
    outside the view layer are skipped."""
    for obj in _view_layer_objects():
        _select(obj, False)
    for obj in objects:
        _select(obj, True)
    layer = getattr(_bpy().context, "view_layer", None)
    if objects and layer is not None:
        in_layer = _view_layer_objects()
        first = next((o for o in objects if o in in_layer), None)
        if first is not None:
            layer.objects.active = first


def _select(obj, state: bool) -> None:
    try:
        obj.select_set(state)
    except RuntimeError:  # not in the view layer
        pass


@contextlib.contextmanager
def selected(objects) -> Iterator[None]:
    """Select ``objects`` for the block, then put the artist's selection back."""
    bpy = _bpy()
    layer = getattr(bpy.context, "view_layer", None)
    before = [o for o in _view_layer_objects() if o.select_get()]
    active = layer.objects.active if layer is not None else None
    select_objects(list(objects))
    try:
        yield
    finally:
        select_objects(before)
        if layer is not None:
            layer.objects.active = active


def cache_files(objects) -> list:
    """The Alembic / USD cache files ``objects`` read through their Mesh Sequence Cache
    modifiers and Transform Cache constraints."""
    found = []
    for obj in objects:
        users = list(getattr(obj, "modifiers", ())) + list(getattr(obj, "constraints", ()))
        for user in users:
            cache = getattr(user, "cache_file", None)
            if cache is not None and cache not in found:
                found.append(cache)
    return found


def _ghost_window():
    """Blender's main window on Windows (a ``GHOST_WindowClass`` window of this process),
    wrapped so ``winId()`` gives its HWND; None elsewhere or when it is not found."""
    if not sys.platform.startswith("win"):
        return None
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    pid = os.getpid()
    found = []

    def visit(hwnd, _param):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, name, 64)
            if name.value == "GHOST_WindowClass":
                found.append(hwnd)
                return False
        return True

    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(visit)
    user32.EnumWindows(callback, 0)
    return _Window(found[0]) if found else None


class _Window:
    def __init__(self, hwnd):
        self.hwnd = hwnd

    def winId(self):  # noqa: N802 - Qt's name, read by hub_attach.main_window_handle
        return int(self.hwnd)
