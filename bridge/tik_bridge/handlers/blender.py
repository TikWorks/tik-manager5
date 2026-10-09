"""Blender handler, ported from TM4's ``dcc/blender/main.py``, ``utils.py`` and ``ingest/``.

``bpy`` is imported inside each method, so this module imports outside Blender
(tests inject a fake ``bpy``).

The thumbnail is TM4's: an OpenGL render of the viewport (``render.opengl``
with an overridden 3D View context) at a multiple of the thumbnail size, then
loaded back, scaled down and saved; every render setting it touches is put
back afterwards (TM4's ``keep_scene_settings``, trimmed to what is touched).

Blender has no Qt, so ``main_window`` is None. The panel is a Blender-native
sidebar panel (``tik_bridge.blender_setup``); see there.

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
import os
from typing import Optional, Tuple

from tik_bridge.handlers.base import DccHandler, FrameRanges

__all__ = ["BlenderHandler", "STAMP_ID_PROP", "STAMP_NUMBER_PROP", "THUMBNAIL_SUPERSAMPLE"]

STAMP_ID_PROP = "tik_publish_version_id"
STAMP_NUMBER_PROP = "tik_publish_version_number"

#: TM4 rendered the thumbnail 10x larger and scaled it down; 4x is enough for 220px.
THUMBNAIL_SUPERSAMPLE = 4

_IMAGE_FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG"}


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


class BlenderHandler(DccHandler):
    name = "blender"
    formats = [".blend"]
    thumbnails_enabled = True

    def get_dcc_version(self) -> str:
        return ".".join(str(v) for v in _bpy().app.version[:3])

    # -- save / open -----------------------------------------------------------------

    def _save_as(self, abs_path: str) -> str:
        _bpy().ops.wm.save_as_mainfile(filepath=abs_path)
        return abs_path

    def _save(self, abs_path: str) -> None:
        _bpy().ops.wm.save_mainfile()

    def open(self, abs_path: str, force: bool = True) -> None:
        # Blender never prompts from Python, so "not force" means refuse.
        if not force and self.is_modified():
            raise RuntimeError("the open file has unsaved changes")
        _bpy().ops.wm.open_mainfile(filepath=str(abs_path), display_file_selector=False)

    def is_modified(self) -> bool:
        return bool(_bpy().data.is_dirty)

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
            render.filepath = abs_path
            render.use_file_extension = True
            render.resolution_x = width * THUMBNAIL_SUPERSAMPLE
            render.resolution_y = height * THUMBNAIL_SUPERSAMPLE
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

    def main_window(self):
        return None  # Blender has no Qt main window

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

    # -- ingest (TM4's ingest/source.py and alembic.py) -----------------------------------------

    def _new_collection(self, abs_path: str):
        bpy = _bpy()
        name = os.path.splitext(os.path.basename(str(abs_path)))[0]
        collection = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(collection)
        return collection

    def link_blend(self, abs_path: str):
        """Link a ``.blend``'s collections into the scene (TM4). Returns its Library."""
        bpy = _bpy()
        with bpy.data.libraries.load(str(abs_path), link=True) as (data_from, data_to):
            data_to.collections = list(data_from.collections)
        for collection in data_to.collections:
            if collection is not None:
                bpy.context.scene.collection.children.link(collection)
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

    def import_alembic(self, abs_path: str, set_frame_range: bool = False):
        """Import an Alembic (TM4) and gather its new objects into a new collection."""
        bpy = _bpy()
        before = set(bpy.data.objects)
        with _viewport_context():
            bpy.ops.wm.alembic_import(filepath=str(abs_path), set_frame_range=set_frame_range)
        collection = self._new_collection(abs_path)
        for obj in bpy.data.objects:
            if obj in before:
                continue
            for owner in list(obj.users_collection):
                owner.objects.unlink(obj)
            collection.objects.link(obj)
        return collection

    def ingest(self, abs_path: str, publish_version_id: str, number: int, mode: str = "reference"):
        """Bring a published file in and stamp it. Returns the stamped datablocks.

        ``.blend``: linked (``mode="reference"``, stamps the Library) or appended
        (``"import"``, stamps the new collection). ``.abc`` is always imported.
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
        else:
            raise ValueError("Blender cannot ingest %r files" % ext)
        self.write_input_stamp(block, publish_version_id, number)
        return [block]
