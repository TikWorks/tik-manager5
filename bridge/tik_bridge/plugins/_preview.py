"""Helpers every DCC's preview extractor shares: the bundle entry of an image sequence and
the H.264 review movies (TM5-105). The loader skips this file: its name starts with ``_``.

Python 3.9 syntax: this runs inside DCCs.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

from tik_bridge.plugins import _frames
from tik_manager5.plugins.api import ExtractedElement, PluginFailure

LOG = logging.getLogger(__name__)

_FRAME = re.compile(r"^(?P<base>.+)\.(?P<frame>-?\d+)\.(?P<ext>[^.]+)$")


#: The declared preview resolution; a category that keeps it takes metadata's, then the
#: project's preview size.
DEFAULT_RESOLUTION = [1920, 1080]


def size(values: Mapping[str, Any], context) -> Tuple[int, int]:
    """``(width, height)``: the category's resolution, then the task's metadata (already
    in ``values``), then the project's preview size; times the project's percentage, even."""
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
    return width, height


def converts(values: Mapping[str, Any], context) -> bool:
    """Whether to make the videos: the category's ``convert``, else the project's: its
    Format (``image`` keeps the images only) and Convert after playblast."""
    found = values.get("convert")
    if found is None:
        project = dict(context.preview or {})
        found = project.get("format", "video") != "image" and bool(
            project.get("post_conversion", True)
        )
    return bool(found)


def convert(
    folder, bundle, output_dir, extractor, context, options: Mapping[str, Any], fps: float
) -> Optional[ExtractedElement]:
    """The ``review`` element: one video per camera (a file for one camera, a folder for
    several), in the project's codec (Settings > Preview > Codec) at its CRF. None, with a
    log line, when ffmpeg is missing or fails: the images stay."""
    from tik_manager5 import media
    from tik_manager5.engine.sequences import find_sequences

    ffmpeg = media.find_ffmpeg(options["ffmpeg_path"])
    if ffmpeg is None:
        LOG.warning("No video preview: %s", media.FFMPEG_MISSING)
        return None
    codec = media.codec_of(dict(context.preview or {}).get("codec"))
    extension = media.video_extension(codec)
    sequences, _rest = find_sequences(p.name for p in Path(folder).iterdir() if p.is_file())
    by_stem = {s.name: s for s in sequences}
    base = _frames.base_name(extractor, context)
    single = len(bundle) == 1
    target = Path(output_dir) / ("%s_review" % base)
    pieces: Dict[str, Dict[str, Any]] = {}
    for stem in bundle:
        sequence = by_stem.get(stem)
        if sequence is None:
            continue
        out = target.with_suffix(extension) if single else target / (stem + extension)
        try:
            media.sequence_to_video(
                sequence.to_dict(),
                folder,
                out,
                fps=float(fps),
                crf=options["crf"],
                codec=codec,
                ffmpeg=ffmpeg,
            )
        except media.MediaError as exc:
            LOG.warning("No video preview of %s: %s", stem, exc)
            continue
        pieces[stem] = {"extension": extension, "path": out.name, "sequential": False}
    if not pieces:
        if not single and target.is_dir() and not any(target.iterdir()):
            target.rmdir()
        return None
    if single:
        return extractor.element(target.with_suffix(extension), role="review", preview=True)
    return extractor.element(target, role="review", bundled=True, bundle_info=pieces, preview=True)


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


def unique(base: str, taken) -> str:
    """``base``, numbered when ``taken`` has it, ignoring case: publish folders on Windows,
    macOS and most NAS shares are case-insensitive."""
    lowered = {key.casefold() for key in taken}
    stem, counter = base, 0
    while stem.casefold() in lowered:
        counter += 1
        stem = "%s_%d" % (base, counter)
    return stem
