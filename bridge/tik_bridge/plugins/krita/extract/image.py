"""Image: the flattened document as jpg, png, tga, tif or webp (TM4's
``extract/image.py``), with TM4's settings and defaults.

Python 3.9 syntax: this runs inside Krita.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Mapping

from tik_bridge.plugins import _frames
from tik_bridge.plugins.krita import _krita
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext
from tik_manager5.plugins.settings import Setting

FORMATS = ("png", "jpg", "tga", "tif", "webp")


def export_options(file_format: str, values: Mapping[str, Any]) -> Dict[str, Any]:
    """Krita's export properties for ``file_format`` (TM4's per-format options)."""
    alpha = bool(values.get("alpha", True))
    if file_format == "jpg":
        quality = int(values.get("quality", 90))
        return {"quality": quality, "subsampling": 0, "progressive": False, "optimize": True}
    if file_format == "png":
        return {
            "compression": int(values.get("compression", 6)),
            "alpha": alpha,
            "interlaced": False,
            "indexed": False,
            "saveSRGBProfile": False,
            "forceSRGB": False,
        }
    if file_format == "tga":
        return {"compression": 1, "alpha": alpha}
    if file_format == "tif":
        return {
            "alpha": alpha,
            "flatten": bool(values.get("flatten", True)),
            "compression": 1,
            "saveAsPhotoshop": False,
        }
    return {
        "lossless": bool(values.get("lossless", False)),
        "quality": int(values.get("quality", 90)),
        "alpha": alpha,
    }


class Image(Extractor):
    name = "image"
    label = "Image"
    dcc = "krita"
    role = "image"
    extensions = tuple("." + f for f in FORMATS)
    uses_publish_version = False
    settings: Dict[str, Any] = {
        "file_format": Setting("png", type="str", label="Format", choices=FORMATS),
        "quality": Setting(90, type="int", label="Quality (jpg, webp)"),
        "compression": Setting(6, type="int", label="Compression (png)"),
        "alpha": Setting(True, type="bool", label="Alpha Channel (png, tga, tif, webp)"),
        "flatten": Setting(True, type="bool", label="Flatten Layers (tif)"),
        "lossless": Setting(False, type="bool", label="Lossless (webp)"),
    }

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        values = _frames.category_settings(self, context, None, lambda: [])
        file_format = str(values.get("file_format") or "png")
        target = _frames.output_file(self, output_dir, context, "." + file_format)
        options = export_options(file_format, values)
        dcc = _krita.handler(context)
        _krita.run(self.label, lambda: dcc.export_image(str(target), options))
        return [self.element(target)]
