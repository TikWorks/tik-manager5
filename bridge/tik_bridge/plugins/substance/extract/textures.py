"""Texture Bundle: every texture set exported through an export preset, in one bundle
folder (TM4's ``extract/texture_bundle.py``).

TM4 offered the file format, bit depth and resolution but always used the "PBR Metallic
Roughness" starter preset. Here the preset, the shelf it comes from and the
dilation (padding) are settings too, so a studio can point every publish at its own
preset. An empty resolution keeps each texture set's own.

Python 3.9 syntax: this runs inside Substance Painter.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.substance import _substance
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext, PluginFailure
from tik_manager5.plugins.settings import Setting

FORMATS = (
    "exr",
    "png",
    "tif",
    "tga",
    "jpg",
    "bmp",
    "hdr",
    "psd",
    "webp",
)
RESOLUTIONS = ("", "128", "256", "512", "1024", "2048", "4096", "8192")
PADDING = ("infinite", "passthrough", "color", "transparent", "diffusion")


def bundle_info(folder: Path, files: List[str]) -> Dict[str, Dict[str, Any]]:
    """The bundle's contents, one entry per texture, keyed by file name stem."""
    info: Dict[str, Dict[str, Any]] = {}
    for path in sorted(files):
        relative = os.path.relpath(path, str(folder)).replace("\\", "/")
        stem, extension = os.path.splitext(relative)
        info[stem] = {"extension": extension, "path": relative, "sequential": False}
    return info


class Textures(Extractor):
    name = "textures"
    label = "Texture Bundle"
    dcc = "substance"
    role = "textures"
    uses_publish_version = False
    settings: Dict[str, Any] = {
        "preset": Setting("PBR Metallic Roughness", type="str", label="Export Preset"),
        "preset_context": Setting(
            "starter_assets",
            type="str",
            label="Preset Shelf",
            help="Where the preset lives: starter_assets, your_assets or a shelf name.",
        ),
        "file_format": Setting("exr", type="str", label="File Format", choices=FORMATS),
        "bit_depth": Setting("16", type="str", label="Bit Depth", choices=("8", "16", "32")),
        "resolution": Setting("", type="str", label="Texture Resolution", choices=RESOLUTIONS),
        "padding": Setting("infinite", type="str", label="Dilation", choices=PADDING),
    }

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        values = _frames.category_settings(self, context, None, lambda: [])
        folder = _frames.output_folder(self, output_dir, context)
        dcc = _substance.handler(context)
        files = _substance.run(
            self.label,
            lambda: dcc.export_textures(
                str(folder),
                str(values.get("preset") or "PBR Metallic Roughness"),
                str(values.get("preset_context") or "starter_assets"),
                str(values.get("file_format") or "exr"),
                str(values.get("bit_depth") or "16"),
                int(values["resolution"]) if values.get("resolution") else None,
                str(values.get("padding") or "infinite"),
            ),
        )
        if not files:
            raise PluginFailure("%s failed: no texture was written" % self.label)
        return [self.element(folder, bundled=True, bundle_info=bundle_info(folder, files))]
