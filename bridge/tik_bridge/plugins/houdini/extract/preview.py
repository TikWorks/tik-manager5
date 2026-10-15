"""Flipbook previews, one image sequence per camera, in one bundle folder, plus an H.264
mp4 per camera for review (TM4's ``extension/preview.py``, as an extractor: TM5-105).

As Maya's preview extractor: any category with a camera gets one through its workflow;
its resolution and frame range come from the task's metadata and the project's preview
settings (Settings > Preview), a value set on the category winning over both; the images
stay for ingest and the mp4s (``review``) are what people play.

Better than TM4: the Scene Viewer's camera and flipbook settings are put back after
each camera, also when a flipbook fails; hython (no viewport) skips cleanly; cameras
sharing a name in different networks get unique sequence names; a missing ffmpeg keeps
the images instead of failing the publish.

Python 3.9 syntax: this runs inside Houdini.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any, Dict, Iterator, List

from tik_bridge.plugins import _frames, _preview
from tik_bridge.plugins.houdini import _houdini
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
    """Flipbook every camera under ``/obj`` to an image sequence, and convert each to an
    mp4 when ffmpeg is there."""

    name = "preview"
    label = "Multi Preview"
    dcc = "houdini"
    role = "preview"
    produces = ("preview", "review")
    extensions = tuple("." + f for f in FORMATS)
    uses_publish_version = False
    settings = {
        "cameras": Setting(
            [], type="list", label="Cameras", help="Empty: every camera under /obj."
        ),
        "start_frame": Setting(
            None,
            type="float",
            label="Start Frame",
            help="Empty: the playbar's start.",
            from_metadata="start_frame",
        ),
        "end_frame": Setting(
            None,
            type="float",
            label="End Frame",
            help="Empty: the playbar's end.",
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
        values = _houdini.fill_frame_defaults(super().default_settings())
        try:
            values["cameras"] = self.collect()
        except Exception:  # no Houdini here
            pass
        return values

    @staticmethod
    def collect() -> List[str]:
        """Every camera object under ``/obj``, by path."""
        return [n.path() for n in _houdini._objects() if n.type().name() == "cam"]

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        hou = _houdini.hou()
        if not hou.isUIAvailable():
            raise PluginSkipped("Previews need Houdini's viewport; hython has none.")
        viewer = hou.ui.curDesktop().paneTabOfType(hou.paneTabType.SceneViewer)
        if viewer is None:
            raise PluginSkipped("Previews need a Scene Viewer; this desktop has none.")
        values = _houdini.category_settings(self, context)
        cameras = list(values.get("cameras") or [])
        if not cameras:
            raise PluginSkipped("There is no camera to flipbook.")
        nodes = [hou.node(c) for c in cameras]
        missing = [cameras[i] for i, n in enumerate(nodes) if n is None]
        if missing:
            raise PluginFailure("Preview camera not found: %s." % ", ".join(missing))
        start, end = _frames.frame_range(values)
        image_format = values.get("file_format") or "jpg"
        if image_format not in FORMATS:
            raise PluginFailure("Preview format must be one of %s." % ", ".join(FORMATS))
        width, height = _preview.size(values, context)
        folder = _frames.output_folder(self, output_dir, context)
        bundle: Dict[str, Dict[str, Any]] = {}
        for camera in nodes:
            stem = _preview.unique(camera.name(), bundle)
            target = (folder / ("%s.$F4.%s" % (stem, image_format))).as_posix()
            with looking_through(viewer, camera):
                settings = viewer.flipbookSettings().stash()
                settings.frameRange((start, end))
                settings.outputToMPlay(False)
                settings.output(target)
                settings.useResolution(True)
                settings.resolution((width, height))
                try:
                    viewer.flipbook(viewer.curViewport(), settings)
                except Exception as exc:  # hou.OperationFailed
                    raise PluginFailure("Preview flipbook failed: %s" % exc, str(exc)) from exc
            bundle[stem] = _preview.sequence_info(folder, stem, image_format)
        elements = [self.element(folder, bundled=True, bundle_info=bundle)]
        if _preview.converts(values, context):
            project = dict(context.preview or {})
            options = {
                "ffmpeg_path": str(project.get("ffmpeg_path") or ""),
                "crf": int(project.get("crf_value", 23)),
            }
            fps = float((context.metadata or {}).get("fps") or hou.fps())
            review = _preview.convert(folder, bundle, output_dir, self, context, options, fps)
            if review is not None:
                elements.append(review)
        return elements


@contextlib.contextmanager
def looking_through(viewer, camera) -> Iterator[None]:
    """Look through ``camera`` in the viewer's viewport, then put its view back."""
    viewport = viewer.curViewport()
    before = viewport.camera()
    view = None if before is not None else viewport.defaultCamera().stash()
    viewport.setCamera(camera)
    try:
        yield
    finally:
        if before is not None:
            viewport.setCamera(before)
        else:
            viewport.setDefaultCamera(view)
