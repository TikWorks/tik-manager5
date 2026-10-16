"""Render: every enabled Write node, one image sequence each, in one bundle folder (TM4's
``extract/render.py``).

Settings, as TM4: the frame range (empty: the script's), the format (``node``: each
Write's own) and a colourspace (empty: each Write's own).

Fixed from TM4: the Write nodes are put back as the artist left them (TM4 pointed them at
the publish folder for good, so the next render overwrote the publish); the script's
modified flag is kept; Writes sharing a name in different groups get unique sequence
names; each piece records its colourspace, so an ingest reads it back (TM5-166); a script
without Write nodes skips this extractor instead of publishing an empty folder.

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

#: File extension -> the Write node's ``file_type`` (TM4's choices).
FILE_TYPES = {
    "exr": "exr",
    "dpx": "dpx",
    "tif": "tiff",
    "tiff": "tiff",
    "png": "png",
    "jpg": "jpeg",
    "jpeg": "jpeg",
    "tga": "targa",
}
#: A Write's ``file_type`` -> the extension its files get.
EXTENSIONS = {"jpeg": "jpg", "targa": "tga", "tiff": "tif"}
KNOBS = ("file", "file_type", "colorspace")


class Render(Extractor):
    """Render every enabled Write node into the publish version."""

    name = "render"
    label = "Render"
    dcc = "nuke"
    role = "render"
    extensions = tuple("." + e for e in FILE_TYPES)
    uses_publish_version = False
    settings = {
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
        "file_format": Setting(
            "exr",
            type="str",
            label="Format",
            choices=("node",) + tuple(FILE_TYPES),
            help="node: each Write node's own format.",
        ),
        "colorspace": Setting("", type="str", label="Colorspace", help="Empty: each Write's."),
    }

    def default_settings(self) -> Dict[str, Any]:
        return _nuke.fill_frame_defaults(super().default_settings())

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        writes = _nuke.enabled_writes()
        if not writes:
            raise PluginSkipped("There is no enabled Write node to render.")
        values = _nuke.category_settings(self, context)
        start, end = _frames.frame_range(values)
        wanted = str(values.get("file_format") or "node")
        if wanted != "node" and wanted not in FILE_TYPES:
            raise PluginFailure("Render format must be node or one of %s." % ", ".join(FILE_TYPES))
        colorspace = str(values.get("colorspace") or "")
        folder = _frames.output_folder(self, output_dir, context)
        nuke = _nuke.nuke()
        bundle: Dict[str, Dict[str, Any]] = {}
        for write in writes:
            stem = _preview.unique(write.name(), bundle)
            with _nuke.keep_knobs(write, KNOBS):
                if wanted == "node":
                    file_type = str(write["file_type"].value() or "exr")
                    extension = EXTENSIONS.get(file_type, file_type)
                else:
                    file_type, extension = FILE_TYPES[wanted], wanted
                    write["file_type"].setValue(file_type)
                if colorspace:
                    write["colorspace"].setValue(colorspace)
                used_colorspace = str(write["colorspace"].value() or "")
                write["file"].setValue((folder / ("%s.####.%s" % (stem, extension))).as_posix())
                try:
                    nuke.execute(write, int(start), int(end))
                except RuntimeError as exc:
                    raise PluginFailure(
                        "Rendering %s failed: %s" % (write.fullName(), exc), str(exc)
                    ) from exc
            bundle[stem] = _preview.sequence_info(folder, stem, extension)
            if used_colorspace:
                bundle[stem]["colorspace"] = used_colorspace
        return [self.element(folder, bundled=True, bundle_info=bundle)]
