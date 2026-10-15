"""Texture Bundle: every channel of every object, one file per UDIM, in one bundle
folder (TM4's ``extract/texture_bundle.py``).

TM4 always wrote ``$ENTITY/$CHANNEL.$UDIM.exr``. Here the file template and format are
settings, and the bundle lists each channel once with the UDIM tiles it wrote.

Python 3.9 syntax: this runs inside Mari.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins import _frames
from tik_bridge.plugins.mari import _mari
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext, PluginFailure
from tik_manager5.plugins.settings import Setting

FORMATS = ("exr", "tif", "png", "tga", "jpg")
_UDIM = re.compile(r"(?<!\d)(1\d{3})(?!\d)")


def bundle_info(folder: Path, files: List[str]) -> Dict[str, Dict[str, Any]]:
    """One entry per channel: ``body/Base Color`` -> ``body/Base Color.<UDIM>.exr``."""
    info: Dict[str, Dict[str, Any]] = {}
    for path in sorted(files):
        relative = os.path.relpath(path, str(folder)).replace("\\", "/")
        tiles = _UDIM.findall(os.path.basename(relative))
        pattern = relative
        if tiles:
            head, name = os.path.split(relative)
            pattern = "/".join(filter(None, [head, _UDIM.sub("<UDIM>", name, count=1)]))
        stem, extension = os.path.splitext(pattern)
        key = stem.replace(".<UDIM>", "").replace("<UDIM>", "").rstrip("._")
        entry = info.setdefault(
            key, {"extension": extension, "path": pattern, "sequential": False, "udims": []}
        )
        if tiles:
            entry["udims"].append(int(tiles[0]))
    for entry in info.values():
        entry["udims"] = sorted(set(entry["udims"]))
    return info


class Textures(Extractor):
    name = "textures"
    label = "Texture Bundle"
    dcc = "mari"
    role = "textures"
    uses_publish_version = False
    settings: Dict[str, Any] = {
        "template": Setting(
            "$ENTITY/$CHANNEL.$UDIM",
            type="str",
            label="File Template",
            help="Mari's export tokens; the format's extension is added.",
        ),
        "file_format": Setting("exr", type="str", label="File Format", choices=FORMATS),
    }

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        values = _frames.category_settings(self, context, None, lambda: [])
        folder = _frames.output_folder(self, output_dir, context)
        template = "%s.%s" % (
            str(values.get("template") or "$ENTITY/$CHANNEL.$UDIM"),
            str(values.get("file_format") or "exr"),
        )
        dcc = _mari.handler(context)
        files = _mari.run(self.label, lambda: dcc.export_textures(str(folder), template))
        if not files:
            raise PluginFailure("%s failed: no texture was written" % self.label)
        return [self.element(folder, bundled=True, bundle_info=bundle_info(folder, files))]
