"""Playblast previews, one image sequence per camera, in one bundle folder (TM4's
``extract/preview.py`` and ``dcc/maya/panels.py``), plus an H.264 mp4 per camera for
review (TM5-105).

Better than TM4: TM4 offered previews only for shot tasks and drove them from its own
dialog. Here the preview is an extractor like any other, so any category with a camera
gets one through its workflow, validated, hashed and recorded. Its resolution and frame
range come from the task's metadata, its HUDs, viewport and gates from the project's
preview settings (Settings > Preview), and a value set on the category wins over both.
The images stay for ingest (an image plane); the mp4s (``review``) are what people play.

Fixed from TM4: batch mode (mayapy, farm) skips cleanly instead of failing on a missing
viewport; the temporary playblast window and panel are removed even when a playblast
fails; HUDs are switched with ``headsUpDisplay`` (TM4 set a ``hud`` flag ``modelEditor``
does not have) and put back afterwards, as are camera gates; the selection is cleared
during the playblast (no highlight in the images) and put back with the current frame
and timeline; cameras sharing a short name get unique sequence names; startup cameras
are recognised by Maya, not by name; ffmpeg runs without a console window, and a missing
ffmpeg keeps the images instead of failing the publish.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

import contextlib
import logging
import re
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional

from tik_bridge.plugins.maya import _extract, _maya
from tik_manager5.plugins.api import (
    ExtractedElement,
    Extractor,
    PluginContext,
    PluginFailure,
    PluginSkipped,
)
from tik_manager5.plugins.settings import Setting

LOG = logging.getLogger(__name__)

#: Image formats ``playblast`` writes here (TM4's choices).
FORMATS = ("jpg", "png", "iff", "tga")
#: Declared resolution; a category that keeps it takes metadata's, then the project's.
DEFAULT_RESOLUTION = [1920, 1080]
#: Project preview settings (``preview`` section) that switch Maya's own HUDs.
HUDS = {
    "show_frame_number": "HUDCurrentFrame",
    "show_fps": "HUDFrameRate",
    "show_scene_name": "HUDSceneName",
}
#: Project preview settings that switch camera gates (camera shape attributes).
GATES = {
    "display_field_chart": "displayFieldChart",
    "display_gate_mask": "displayGateMask",
    "display_film_gate": "displayFilmGate",
    "display_film_origin": "displayFilmOrigin",
    "display_film_pivot": "displayFilmPivot",
    "display_resolution": "displayResolution",
    "display_safe_action": "displaySafeAction",
    "display_safe_title": "displaySafeTitle",
}

_FRAME = re.compile(r"^(?P<base>.+)\.(?P<frame>-?\d+)\.(?P<ext>[^.]+)$")


class Preview(Extractor):
    """Playblast every non-startup camera to an image sequence, and convert each to an
    mp4 when ffmpeg is there."""

    name = "preview"
    label = "Multi Preview"
    dcc = "maya"
    role = "preview"
    produces = ("preview", "review")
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
        "resolution": Setting(
            list(DEFAULT_RESOLUTION),
            type="vector2Int",
            label="Resolution",
            help="Kept at 1920x1080: the task's metadata, then the project's preview size.",
        ),
        "file_format": Setting("jpg", type="str", label="Format", choices=FORMATS),
        "display_huds": Setting(
            None, type="bool", label="Display HUDs", help="Empty: the project's preview HUDs."
        ),
        "convert": Setting(
            None,
            type="bool",
            label="Convert to mp4",
            help="Empty: the project's Convert after playblast.",
        ),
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
        options = preview_options(values, context)
        cameras = list(values.get("cameras") or [])
        if not cameras:
            raise PluginSkipped("There is no camera to playblast (startup cameras are left out).")
        missing = [c for c in cameras if not cmds.objExists(c)]
        if missing:
            raise PluginFailure("Preview camera not found: %s." % ", ".join(missing))
        start, end = _extract.frame_range(values)
        image_format = values.get("file_format") or "jpg"
        if image_format not in FORMATS:
            raise PluginFailure("Preview format must be one of %s." % ", ".join(FORMATS))
        folder = _extract.output_folder(self, output_dir, context)
        bundle: Dict[str, Dict[str, Any]] = {}
        selection = _maya.keep_selection() if options["clear_selection"] else _nothing()
        with _extract.keep_modified(), _extract.keep_time(), selection, keep_huds(options):
            if options["clear_selection"]:
                cmds.select(clear=True)
            for camera in cameras:
                stem = _unique(camera.split("|")[-1].replace(":", "_"), bundle)
                with keep_gates(camera, options):
                    playblast(camera, (folder / stem).as_posix(), start, end, image_format, options)
                bundle[stem] = sequence_info(folder, stem, image_format)
        elements = [self.element(folder, bundled=True, bundle_info=bundle)]
        if options["convert"]:
            review = convert(folder, bundle, output_dir, self, context, options)
            if review is not None:
                elements.append(review)
        return elements


def preview_options(values: Mapping[str, Any], context: PluginContext) -> Dict[str, Any]:
    """What the playblast uses: the category's values, then the task's metadata (already
    in ``values``), then the project's preview settings (``context.preview``)."""
    project = dict(context.preview or {})
    metadata = context.metadata or {}
    resolution = list(values.get("resolution") or DEFAULT_RESOLUTION)
    if (
        resolution == DEFAULT_RESOLUTION
        and "resolution" not in metadata
        and project.get("resolution")
    ):
        resolution = list(project["resolution"])
    scale = float(project.get("resolution_percentage") or 100) / 100.0
    width, height = (max(2, int(round(int(v) * scale))) for v in resolution[:2])
    huds = values.get("display_huds")
    if huds is None:
        huds = any(bool(project.get(key)) for key in HUDS) or bool(
            project.get("show_frame_range") or project.get("show_category")
        )
    convert_video = values.get("convert")
    if convert_video is None:
        convert_video = bool(project.get("post_conversion", True))
    return {
        "resolution": (width, height),
        "huds": bool(huds),
        "hud_items": {name: bool(project.get(key)) for key, name in HUDS.items()},
        "gates": {attr: bool(project.get(key)) for key, attr in GATES.items()},
        "percent": int(project.get("percent") or 100),
        "quality": int(project.get("quality") or 100),
        "as_it_is": bool(project.get("viewport_as_it_is")),
        "display_appearance": str(project.get("display_appearance") or "smoothShaded"),
        "display_textures": bool(project.get("display_textures", True)),
        "polygon_only": bool(project.get("polygon_only", True)),
        "wire_on_shaded": bool(project.get("wire_on_shaded", False)),
        "use_default_material": bool(project.get("use_default_material", False)),
        "show_grid": bool(project.get("show_grid", False)),
        "clear_selection": bool(project.get("clear_selection", True)),
        "convert": bool(convert_video),
        "crf": int(project.get("crf_value", 23)),
        "ffmpeg_path": str(project.get("ffmpeg_path") or ""),
        "fps": metadata.get("fps"),
    }


def playblast(camera, filename, start, end, image_format, options) -> None:
    """Playblast ``camera`` through a temporary panel that is always removed."""
    cmds = _maya.cmds()
    width, height = options["resolution"]
    window = cmds.window(
        title="Tik Manager Preview",
        widthHeight=(width, height + 40),
        menuBarVisible=False,
    )
    panel = None
    try:
        cmds.paneLayout()
        panel = cmds.modelPanel(camera=camera, menuBarVisible=False)
        if options["as_it_is"]:
            cmds.modelEditor(panel, edit=True, headsUpDisplay=options["huds"])
        else:
            cmds.modelEditor(
                panel,
                edit=True,
                displayAppearance=options["display_appearance"],
                displayTextures=options["display_textures"],
                wireframeOnShaded=options["wire_on_shaded"],
                useDefaultMaterial=options["use_default_material"],
                grid=options["show_grid"],
                headsUpDisplay=options["huds"],
            )
            if options["polygon_only"]:
                cmds.modelEditor(panel, edit=True, allObjects=False)
                cmds.modelEditor(panel, edit=True, polymeshes=True, imagePlane=True)
        cmds.showWindow(window)
        cmds.playblast(
            format="image",
            filename=filename,
            widthHeight=(width, height),
            percent=options["percent"],
            compression=image_format,
            quality=options["quality"],
            forceOverwrite=True,
            viewer=False,
            offScreen=True,
            showOrnaments=options["huds"],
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


@contextlib.contextmanager
def keep_huds(options: Mapping[str, Any]) -> Iterator[None]:
    """Show the project's HUDs for the playblast and put the artist's back after."""
    cmds = _maya.cmds()
    before: Dict[str, bool] = {}
    if options["huds"]:
        for name, show in options["hud_items"].items():
            try:
                if not cmds.headsUpDisplay(name, exists=True):
                    continue
                before[name] = bool(cmds.headsUpDisplay(name, query=True, visible=True))
                cmds.headsUpDisplay(name, edit=True, visible=show)
            except RuntimeError:
                continue
    try:
        yield
    finally:
        for name, shown in before.items():
            try:
                cmds.headsUpDisplay(name, edit=True, visible=shown)
            except RuntimeError:
                pass


@contextlib.contextmanager
def keep_gates(camera: str, options: Mapping[str, Any]) -> Iterator[None]:
    """Set the camera's gates as the project asks during its playblast, then put back."""
    cmds = _maya.cmds()
    before: Dict[str, Any] = {}
    if not options["as_it_is"]:
        for attr, show in options["gates"].items():
            plug = "%s.%s" % (camera, attr)
            try:
                before[plug] = cmds.getAttr(plug)
                if bool(before[plug]) != show:
                    cmds.setAttr(plug, show)
            except (RuntimeError, ValueError):
                before.pop(plug, None)
    try:
        yield
    finally:
        for plug, value in before.items():
            try:
                cmds.setAttr(plug, value)
            except (RuntimeError, ValueError):
                pass


def convert(folder, bundle, output_dir, extractor, context, options) -> Optional[ExtractedElement]:
    """The ``review`` element: one mp4 per camera (a file for one camera, a folder for
    several). None, with a log line, when ffmpeg is missing or fails: the images stay."""
    from tik_manager5 import media
    from tik_manager5.engine.sequences import find_sequences

    ffmpeg = media.find_ffmpeg(options["ffmpeg_path"])
    if ffmpeg is None:
        LOG.warning("No mp4 preview: ffmpeg was not found (Settings > Preview > ffmpeg path).")
        return None
    fps = options["fps"]
    if not fps:
        try:
            fps = _maya.get_scene_fps()
        except Exception:
            fps = 24.0
    sequences, _rest = find_sequences(p.name for p in Path(folder).iterdir() if p.is_file())
    by_stem = {s.name: s for s in sequences}
    base = _extract.base_name(extractor, context)
    single = len(bundle) == 1
    target = Path(output_dir) / ("%s_review" % base)
    pieces: Dict[str, Dict[str, Any]] = {}
    for stem in bundle:
        sequence = by_stem.get(stem)
        if sequence is None:
            continue
        out = target.with_suffix(".mp4") if single else target / ("%s.mp4" % stem)
        try:
            media.sequence_to_mp4(
                sequence.to_dict(),
                folder,
                out,
                fps=float(fps),
                crf=options["crf"],
                ffmpeg=ffmpeg,
            )
        except media.MediaError as exc:
            LOG.warning("No mp4 preview of %s: %s", stem, exc)
            continue
        pieces[stem] = {"extension": ".mp4", "path": out.name, "sequential": False}
    if not pieces:
        if not single and target.is_dir() and not any(target.iterdir()):
            target.rmdir()
        return None
    if single:
        return extractor.element(target.with_suffix(".mp4"), role="review", preview=True)
    return extractor.element(target, role="review", bundled=True, bundle_info=pieces, preview=True)


@contextlib.contextmanager
def _nothing() -> Iterator[None]:
    yield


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
