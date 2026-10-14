"""Playblast previews, one image sequence per camera, in one bundle folder (TM4's
``extract/preview.py`` and ``dcc/maya/panels.py``).

Fixed from TM4: batch mode (mayapy, farm) skips cleanly instead of failing on a missing
viewport; the temporary playblast window and panel are removed even when a playblast
fails; HUDs are switched with ``headsUpDisplay`` (TM4 set a ``hud`` flag ``modelEditor``
does not have); the selection is cleared during the playblast (no highlight in the
images) and put back with the current frame and timeline; cameras sharing a short name
get unique sequence names; startup cameras are recognised by Maya, not by name.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins.maya import _extract, _maya
from tik_manager5.plugins.api import (
    ExtractedElement,
    Extractor,
    PluginContext,
    PluginFailure,
    PluginSkipped,
)
from tik_manager5.plugins.settings import Setting

#: Image formats ``playblast`` writes here (TM4's choices).
FORMATS = ("jpg", "png", "iff", "tga")

_FRAME = re.compile(r"^(?P<base>.+)\.(?P<frame>-?\d+)\.(?P<ext>[^.]+)$")


class Preview(Extractor):
    """Playblast every non-startup camera to an image sequence."""

    name = "preview"
    label = "Multi Preview"
    dcc = "maya"
    role = "preview"
    extensions = tuple("." + f for f in FORMATS)
    uses_publish_version = False
    settings = {
        "cameras": Setting(
            [], type="list", label="Cameras", help="Empty: every camera but the startup ones."
        ),
        "start_frame": Setting(
            None, type="float", label="Start Frame", help="Empty: the timeline's start."
        ),
        "end_frame": Setting(
            None, type="float", label="End Frame", help="Empty: the timeline's end."
        ),
        "resolution": Setting([1920, 1080], type="vector2Int", label="Resolution"),
        "file_format": Setting("jpg", type="str", label="Format", choices=FORMATS),
        "display_huds": Setting(False, type="bool", label="Display HUDs"),
    }

    def default_settings(self) -> Dict[str, Any]:
        values = _extract.fill_frame_defaults(super().default_settings())
        try:
            values["cameras"] = self.collect()
        except Exception:  # no Maya here
            pass
        return values

    @staticmethod
    def collect() -> List[str]:
        """Every camera transform (long name) but Maya's startup cameras."""
        cmds = _maya.cmds()
        found: List[str] = []
        for shape in cmds.ls(type="camera", long=True) or []:
            if cmds.camera(shape, query=True, startupCamera=True):
                continue
            transform = _maya.transform_of(shape)
            if transform not in found:
                found.append(transform)
        return found

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        cmds = _maya.cmds()
        if cmds.about(batch=True):
            raise PluginSkipped("Previews need Maya's viewport; batch mode has none.")
        values = _extract.category_settings(self, context)
        cameras = list(values.get("cameras") or [])
        if not cameras:
            raise PluginSkipped("There is no camera to playblast (startup cameras are left out).")
        missing = [c for c in cameras if not cmds.objExists(c)]
        if missing:
            raise PluginFailure("Preview camera not found: %s." % ", ".join(missing))
        start, end = _extract.frame_range(values)
        width, height = (int(v) for v in values.get("resolution") or (1920, 1080))
        image_format = values.get("file_format") or "jpg"
        if image_format not in FORMATS:
            raise PluginFailure("Preview format must be one of %s." % ", ".join(FORMATS))
        folder = _extract.output_folder(self, output_dir, context)
        bundle: Dict[str, Dict[str, Any]] = {}
        with _extract.keep_modified(), _extract.keep_time(), _maya.keep_selection():
            cmds.select(clear=True)
            for camera in cameras:
                stem = _unique(camera.split("|")[-1].replace(":", "_"), bundle)
                playblast(
                    camera,
                    (folder / stem).as_posix(),
                    start,
                    end,
                    (width, height),
                    image_format,
                    bool(values.get("display_huds", False)),
                )
                bundle[stem] = sequence_info(folder, stem, image_format)
        return [self.element(folder, bundled=True, bundle_info=bundle)]


def playblast(camera, filename, start, end, resolution, image_format, huds) -> None:
    """Playblast ``camera`` through a temporary panel that is always removed."""
    cmds = _maya.cmds()
    width, height = resolution
    window = cmds.window(
        title="Tik Manager Preview",
        widthHeight=(width, height + 40),
        menuBarVisible=False,
    )
    panel = None
    try:
        cmds.paneLayout()
        panel = cmds.modelPanel(camera=camera, menuBarVisible=False)
        cmds.modelEditor(
            panel,
            edit=True,
            displayAppearance="smoothShaded",
            displayTextures=True,
            polymeshes=True,
            imagePlane=True,
            headsUpDisplay=huds,
        )
        cmds.showWindow(window)
        cmds.playblast(
            format="image",
            filename=filename,
            widthHeight=(width, height),
            percent=100,
            compression=image_format,
            quality=100,
            forceOverwrite=True,
            viewer=False,
            offScreen=True,
            showOrnaments=huds,
            editorPanelName=panel,
            startTime=start,
            endTime=end,
        )
    except RuntimeError as exc:
        raise _extract.failure("Preview", exc) from exc
    finally:
        if panel and cmds.modelPanel(panel, exists=True):
            cmds.deleteUI(panel, panel=True)
        if cmds.window(window, exists=True):
            cmds.deleteUI(window)


def sequence_info(folder: Path, stem: str, image_format: str) -> Dict[str, Any]:
    """TM4's bundle entry for ``<stem>.<frame>.<ext>`` files, e.g. ``cam.1001-1100#.jpg``."""
    frames = []
    padding = 4
    for path in folder.glob("%s.*.%s" % (stem, image_format)):
        match = _FRAME.match(path.name)
        if match and match.group("base") == stem:
            frames.append(int(match.group("frame")))
            padding = len(match.group("frame").lstrip("-"))
    if not frames:
        raise PluginFailure("The playblast of %s wrote no images." % stem)
    pad = "#" if padding == 4 else "@" * padding
    first, last = min(frames), max(frames)
    span = str(first) if first == last else "%d-%d" % (first, last)
    return {
        "extension": "." + image_format,
        "path": "%s.%s%s.%s" % (stem, span, pad, image_format),
        "sequential": True,
    }


def _unique(base: str, taken) -> str:
    stem, counter = base, 0
    while stem in taken:
        counter += 1
        stem = "%s_%d" % (base, counter)
    return stem
