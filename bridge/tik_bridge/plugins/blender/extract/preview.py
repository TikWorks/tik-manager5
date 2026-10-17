"""Viewport previews, one image sequence per camera, in one bundle folder, plus an H.264
mp4 per camera for review (TM4's ``extension/preview.py``, as an extractor: TM5-105).

As Maya's and Houdini's preview extractors: any category with a camera gets one through
its workflow; its resolution and frame range come from the task's metadata and the
project's preview settings (Settings > Preview), a value set on the category winning over
both; the images stay for ingest and the mp4s (``review``) are what people play.

Better than TM4: the scene's camera and range, the render settings and the viewport's
view are put back after each camera, also when a render fails (TM4 left the viewport
looking through the last camera); background Blender skips cleanly; the mp4 is made from
the images with the project's ffmpeg settings instead of Blender's movie writer.

Python 3.9 syntax: this runs inside Blender.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins import _frames, _preview
from tik_bridge.plugins.blender import _blender
from tik_manager5.plugins.api import (
    ExtractedElement,
    Extractor,
    PluginContext,
    PluginFailure,
    PluginSkipped,
)
from tik_manager5.plugins.settings import Setting

FORMATS = ("jpg", "png", "exr")


class Preview(Extractor):
    """Render the viewport through every camera to an image sequence, and convert each
    to an mp4 when ffmpeg is there."""

    name = "preview"
    label = "Multi Preview"
    dcc = "blender"
    role = "preview"
    produces = ("preview", "review")
    extensions = tuple("." + f for f in FORMATS)
    uses_publish_version = False
    settings = {
        "cameras": Setting([], type="list", label="Cameras", placeholder="Empty: every camera"),
        "start_frame": Setting(
            None,
            type="float",
            label="Start Frame",
            help="Empty: the scene's start.",
            from_metadata="start_frame",
        ),
        "end_frame": Setting(
            None,
            type="float",
            label="End Frame",
            help="Empty: the scene's end.",
            from_metadata="end_frame",
        ),
        "resolution": Setting(
            list(_preview.DEFAULT_RESOLUTION),
            type="vector2Int",
            label="Resolution",
            help="Kept at 1920x1080: the task's metadata, then the project's preview size.",
            from_metadata="resolution",
        ),
        "file_format": Setting("jpg", type="str", label="Format", choices=FORMATS),
        "convert": Setting(
            None,
            type="bool",
            label="Convert to mp4",
            help="Empty: the project's Convert after playblast.",
        ),
    }

    def default_settings(self) -> Dict[str, Any]:
        values = _blender.fill_frame_defaults(super().default_settings())
        try:
            values["cameras"] = _blender.handler().cameras()
        except Exception:  # no Blender here
            pass
        return values

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        bpy = _blender.bpy()
        if bpy.app.background:
            raise PluginSkipped("Previews need Blender's viewport; background Blender has none.")
        dcc = _blender.handler(context)
        values = _blender.category_settings(self, context)
        cameras = list(values.get("cameras") or dcc.cameras())
        if not cameras:
            raise PluginSkipped("There is no camera to render a preview through.")
        known = dcc.cameras()
        missing = [c for c in cameras if c not in known]
        if missing:
            raise PluginFailure("Preview camera not found: %s." % ", ".join(missing))
        start, end = _frames.frame_range(values)
        image_format = values.get("file_format") or "jpg"
        if image_format not in FORMATS:
            raise PluginFailure("Preview format must be one of %s." % ", ".join(FORMATS))
        size = _preview.size(values, context)
        folder = _frames.output_folder(self, output_dir, context)
        bundle: Dict[str, Dict[str, Any]] = {}
        for camera in cameras:
            stem = _preview.unique(camera.replace(" ", "_"), bundle)
            pattern = (folder / ("%s.####" % stem)).as_posix()
            try:
                dcc.playblast(pattern, camera, (start, end), size, image_format)
            except RuntimeError as exc:
                raise PluginFailure("Preview of %s failed: %s" % (camera, exc), str(exc)) from exc
            bundle[stem] = _preview.sequence_info(folder, stem, image_format)
        elements = [self.element(folder, bundled=True, bundle_info=bundle)]
        if _preview.converts(values, context):
            project = dict(context.preview or {})
            options = {
                "ffmpeg_path": str(project.get("ffmpeg_path") or ""),
                "crf": int(project.get("crf_value", 23)),
            }
            fps = float((context.metadata or {}).get("fps") or dcc.get_fps() or 24.0)
            review = _preview.convert(folder, bundle, output_dir, self, context, options, fps)
            if review is not None:
                elements.append(review)
        return elements
