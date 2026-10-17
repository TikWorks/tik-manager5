"""Viewport previews, one image sequence per camera, in one bundle folder, plus an H.264
mp4 per camera for review (TM4's ``generate_preview``, as an extractor: TM5-105).

As the other DCCs' preview extractors: any category with a camera gets one through its
workflow; its resolution and frame range come from the task's metadata and the project's
preview settings (Settings > Preview), a value set on the category winning over both;
the images stay for ingest and the mp4s (``review``) are what people play.

Better than TM4: every camera, not only the one picked in a dialog; images instead of an
AVI, so the review mp4 is made with the project's ffmpeg settings; the viewport's view,
the time slider and the selection are put back, also when a capture fails; network
rendering skips cleanly.

Python 3.9 syntax: this runs inside 3ds Max.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins import _frames, _max, _preview
from tik_manager5.plugins.api import (
    ExtractedElement,
    Extractor,
    PluginContext,
    PluginFailure,
    PluginSkipped,
)
from tik_manager5.plugins.settings import Setting

FORMATS = ("jpg", "png")


class Preview(Extractor):
    """Capture the viewport through every camera to an image sequence, and convert each
    to an mp4 when ffmpeg is there."""

    name = "preview"
    label = "Multi Preview"
    dcc = "3dsmax"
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
        values = _max.fill_frame_defaults(super().default_settings())
        try:
            values["cameras"] = _max.handler().cameras()
        except Exception:  # no 3ds Max here
            pass
        return values

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        if _max.rt().isNetServer():
            raise PluginSkipped("Previews need 3ds Max's viewport; a render node has none.")
        dcc = _max.handler(context)
        values = _max.category_settings(self, context)
        known = dcc.cameras()
        cameras = list(values.get("cameras") or known)
        if not cameras:
            raise PluginSkipped("There is no camera to capture a preview through.")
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
            try:
                dcc.playblast(str(folder), stem, camera, (start, end), size, image_format)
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
