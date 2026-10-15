"""Image: the document flattened to a jpg, png, tif or tga (TM4's ``extract/image.py``).

TM4's settings, with the same defaults: format (png), quality for jpg (12), embedding
the color profile for jpg, png and tif, alpha channels and layers for tif. Saved as a
copy, so the open document is left as it was. Settings can differ per category (a
Concept category publishing jpg, a Texture category tif).

Python 3.9 syntax.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.photoshop import _photoshop
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext
from tik_manager5.plugins.settings import Setting

FORMATS = ("png", "jpg", "tif", "tga")


class Image(Extractor):
    """Save a flattened copy of the document as an image."""

    name = "image"
    label = "Image"
    dcc = "photoshop"
    role = "image"
    extensions = tuple("." + f for f in FORMATS)
    uses_publish_version = False
    settings: Dict[str, Any] = {
        "file_format": Setting("png", type="str", label="Format", choices=FORMATS),
        "quality": Setting(12, type="int", label="Quality (jpg)", help="0 to 12."),
        "embed_profile": Setting(
            True, type="bool", label="Embed Color Profile", help="jpg, png and tif."
        ),
        "alpha": Setting(True, type="bool", label="Alpha Channels (tif)"),
        "layers": Setting(False, type="bool", label="Layers (tif)"),
    }

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        values = _frames.category_settings(self, context, None, lambda: [])
        file_format = str(values.get("file_format") or "png")
        target = _frames.output_file(self, output_dir, context, "." + file_format)
        dcc = _photoshop.handler(context)
        _photoshop.run(
            self.label,
            lambda: dcc.save_image(
                str(target),
                file_format,
                quality=int(values.get("quality", 12)),
                embed_profile=bool(values.get("embed_profile", True)),
                alpha=bool(values.get("alpha", True)),
                layers=bool(values.get("layers", False)),
            ),
        )
        return [self.element(target)]
