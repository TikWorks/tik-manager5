"""Previews of a Nuke script (TM5-152): what the active Viewer shows, rendered to a jpg
sequence through a temporary Write, plus a video for review, as the other DCCs'
preview extractors.

TM4 had no Nuke preview. Here Create Preview and a publish's preview work in Nuke too:
the Viewer's input (or the nodes named in Sources) is reformatted to the preview size
and rendered over the frame range; the temporary nodes are removed and the script's
modified flag is put back, also when a render fails.

Python 3.9 syntax: this runs inside Nuke.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins import _frames, _preview
from tik_bridge.plugins.nuke import _nuke
from tik_manager5.plugins.api import (
    ExtractedElement,
    Extractor,
    PluginContext,
    PluginFailure,
    PluginSkipped,
)
from tik_manager5.plugins.settings import Setting

DEFAULT_RESOLUTION = _preview.DEFAULT_RESOLUTION


def viewer_sources() -> List[str]:
    """The node the active Viewer shows, as a one-item list (empty without a Viewer)."""
    source = _nuke.handler()._viewer_input()
    return [source.fullName()] if source is not None else []


class Preview(Extractor):
    """Render what the Viewer shows to an image sequence, and convert it to a video."""

    name = "preview"
    label = "Viewer Preview"
    dcc = "nuke"
    role = "preview"
    produces = ("preview", "review")
    extensions = (".jpg",)
    uses_publish_version = False
    #: A comp's publish renders its Writes; the Viewer preview is the artist's choice.
    optional = True
    settings = {
        # Named "cameras" as every preview extractor's, so Create Preview lists them.
        "cameras": Setting(
            [], type="list", label="Sources", help="Empty: what the active Viewer shows."
        ),
        "start_frame": Setting(
            None,
            type="float",
            label="Start Frame",
            help="Empty: the script's first frame.",
            from_metadata="start_frame",
        ),
        "end_frame": Setting(
            None,
            type="float",
            label="End Frame",
            help="Empty: the script's last frame.",
            from_metadata="end_frame",
        ),
        "resolution": Setting(
            list(DEFAULT_RESOLUTION),
            type="vector2Int",
            label="Resolution",
            help="Kept at 1920x1080: the task's metadata, then the project's preview size.",
            from_metadata="resolution",
        ),
        "convert": Setting(
            None,
            type="bool",
            label="Convert to video",
            help="Empty: the project's Format and Convert after playblast.",
        ),
    }

    def default_settings(self) -> Dict[str, Any]:
        values = _nuke.fill_frame_defaults(super().default_settings())
        try:
            values["cameras"] = viewer_sources()
        except Exception:  # no Nuke here
            pass
        return values

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        nuke = _nuke.nuke()
        if not getattr(nuke, "GUI", True):
            raise PluginSkipped("Previews need Nuke's Viewer; Nuke without its interface has none.")
        values = _nuke.category_settings(self, context)
        names = list(values.get("cameras") or viewer_sources())
        if not names:
            raise PluginSkipped("Open a Viewer on what to preview: there is nothing to render.")
        pairs = [(n, nuke.toNode(n)) for n in names]
        missing = [n for n, node in pairs if node is None]
        if missing:
            raise PluginFailure("Preview source not found: %s." % ", ".join(missing))
        start, end = _frames.frame_range(values)
        width, height = _preview.size(values, context)
        folder = _frames.output_folder(self, output_dir, context)
        bundle: Dict[str, Dict[str, Any]] = {}
        was_modified = nuke.modified()
        try:
            for name, source in pairs:
                stem = _preview.unique(name.replace(".", "_"), bundle)
                pattern = (folder / ("%s.####.jpg" % stem)).as_posix()
                _render(nuke, source, pattern, int(start), int(end), width, height)
                bundle[stem] = _preview.sequence_info(folder, stem, "jpg")
        finally:
            nuke.root().setModified(was_modified)
        elements = [self.element(folder, bundled=True, bundle_info=bundle)]
        if _preview.converts(values, context):
            project = dict(context.preview or {})
            options = {
                "ffmpeg_path": str(project.get("ffmpeg_path") or ""),
                "crf": int(project.get("crf_value", 23)),
            }
            fps = (context.metadata or {}).get("fps") or nuke.root()["fps"].value() or 24.0
            review = _preview.convert(folder, bundle, output_dir, self, context, options, fps)
            if review is not None:
                elements.append(review)
        return elements


def _render(nuke, source, pattern: str, start: int, end: int, width: int, height: int) -> None:
    """Render ``source`` reformatted to ``width`` x ``height`` through a temporary Write."""
    reformat = nuke.nodes.Reformat()
    write = None
    try:
        reformat["type"].setValue(1)  # to box
        reformat["box_fixed"].setValue(True)
        reformat["box_width"].setValue(width)
        reformat["box_height"].setValue(height)
        reformat["black_outside"].setValue(True)
        reformat.setInput(0, source)
        write = nuke.nodes.Write()
        write.setInput(0, reformat)
        write["file"].setValue(pattern)
        write["file_type"].setValue("jpeg")
        write["_jpeg_quality"].setValue(0.9)
        try:
            nuke.execute(write, start, end)
        except RuntimeError as exc:
            message = "Preview of %s failed: %s" % (source.fullName(), exc)
            raise PluginFailure(message, str(exc)) from exc
    finally:
        if write is not None:
            nuke.delete(write)
        nuke.delete(reformat)
