"""Video conversion for previews (TM5-105, TM5-152): image sequences to video with ffmpeg.

TM4 converted playblasts with ffmpeg through its own ``ffmpeg_wrapper``, hard-coded
``-crf 23`` whatever its CRF setting said, ignored its Codec setting and opened a console
window on Windows. Here ffmpeg is found once (the ``preview.ffmpeg_path`` setting, then
``TIK_FFMPEG``, then an ``ffmpeg`` folder beside the running Python, where an install can
bundle one, then ``PATH``), runs without a window, the codec (``h264``, ``h265`` or
``prores``) and CRF come from the preview settings, and a missing ffmpeg is not an error:
the preview keeps its images and says why there is no video. Standard library only, so
the bridge can call it inside a DCC.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

__all__ = [
    "CODECS",
    "FFMPEG_MISSING",
    "MediaError",
    "VIDEO_EXTENSIONS",
    "codec_of",
    "extract_frames",
    "find_ffmpeg",
    "probe",
    "sequence_to_video",
    "video_extension",
]

#: Files a viewer plays as video (the hub's Play preview picks these first).
VIDEO_EXTENSIONS = (".mp4", ".mov", ".avi", ".mkv", ".webm")


#: The codecs a preview converts to: ffmpeg's arguments (``{crf}`` filled in) and the file
#: extension. H.264 plays everywhere; H.265 is smaller; ProRes is for editorial.
CODECS: dict[str, tuple[tuple[str, ...], str]] = {
    "h264": (("-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "{crf}"), ".mp4"),
    "h265": (
        ("-c:v", "libx265", "-pix_fmt", "yuv420p", "-crf", "{crf}", "-tag:v", "hvc1"),
        ".mp4",
    ),
    "prores": (("-c:v", "prores_ks", "-profile:v", "2", "-pix_fmt", "yuv422p10le"), ".mov"),
}
FFMPEG_MISSING = (
    "ffmpeg was not found: set Settings > Preview > ffmpeg path, or TIK_FFMPEG, or put "
    "ffmpeg on PATH. The preview keeps its images."
)


def codec_of(value: Any) -> str:
    """A known codec name for the ``preview.codec`` setting; TM4's values (``png``,
    ``H.264``...) and anything unknown become ``h264``."""
    name = str(value or "").lower().replace(".", "").replace("-", "")
    if name in ("hevc", "x265"):
        name = "h265"
    if name == "x264":
        name = "h264"
    return name if name in CODECS else "h264"


def video_extension(codec: Any) -> str:
    """``.mp4`` or ``.mov`` for a codec."""
    return CODECS[codec_of(codec)][1]


class MediaError(RuntimeError):
    """ffmpeg is missing or failed; the message says which, in a person's words."""


def find_ffmpeg(configured: str | None = None) -> str | None:
    """The ffmpeg to use: ``configured`` (a file, or a folder holding it or a ``bin``
    folder with it; quotes around it are ignored), then the
    ``TIK_FFMPEG`` environment variable, then a bundled one (an ``ffmpeg`` folder beside
    the running Python, or beside its ``bin`` folder), then ``PATH``. None when there is
    none."""
    name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    here = Path(sys.executable).resolve().parent
    # Only an ``ffmpeg`` folder counts as bundled: an ffmpeg file beside a system Python
    # (``/usr/bin``) is the system's, found through PATH like any other.
    bundled = [str(f) for f in (here / "ffmpeg", here.parent / "ffmpeg") if f.is_dir()]
    for candidate in (configured, os.environ.get("TIK_FFMPEG"), *bundled):
        # Windows' Copy as path wraps the path in quotes.
        text = str(candidate or "").strip().strip('"').strip("'").strip()
        if not text:
            continue
        path = Path(os.path.expandvars(os.path.expanduser(text)))
        # A folder may hold ffmpeg itself, or be an ffmpeg download with it under bin.
        for found in (path / name, path / "bin" / name) if path.is_dir() else (path,):
            if found.is_file():
                return str(found)
    return shutil.which("ffmpeg")


def sequence_to_video(
    sequence: Mapping[str, Any],
    folder: str | os.PathLike[str],
    output: str | os.PathLike[str],
    *,
    fps: float = 24.0,
    crf: int = 23,
    codec: str = "h264",
    ffmpeg: str | None = None,
    timeout: float = 600.0,
) -> Path:
    """Convert one recorded sequence (``tik_manager5.engine.sequences``: ``pattern``,
    ``first``, ``padding``) found in ``folder`` to a video at ``output`` in ``codec``
    (:data:`CODECS`). Odd sizes are padded to even ones (H.264 and H.265 need them) and
    the pixel format is one every player opens. Raises :class:`MediaError`."""
    ffmpeg = ffmpeg or find_ffmpeg()
    if not ffmpeg:
        raise MediaError(FFMPEG_MISSING)
    arguments = [
        a.replace("{crf}", str(min(51, max(0, int(crf))))) for a in CODECS[codec_of(codec)][0]
    ]
    pattern = str(sequence["pattern"])
    padding = int(sequence.get("padding") or pattern.count("#") or 4)
    numbered = pattern.replace("#" * padding, "%0" + str(padding) + "d", 1)
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-framerate",
        _number(fps),
        "-start_number",
        str(int(sequence.get("first", 0))),
        "-i",
        str(Path(folder) / numbered),
        *arguments,
        "-vf",
        "pad=ceil(iw/2)*2:ceil(ih/2)*2",
        "-movflags",
        "+faststart",
        str(target),
    ]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console window on Windows
    try:
        done = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",  # ffmpeg writes paths as UTF-8, whatever the locale
            errors="replace",  # an undecodable byte must not escape as a ValueError
            timeout=timeout,
            creationflags=flags,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        target.unlink(missing_ok=True)
        raise MediaError(f"ffmpeg could not convert {pattern}: {exc}") from exc
    if done.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
        target.unlink(missing_ok=True)  # never leave a broken video behind
        detail = (done.stderr or "").strip().splitlines()
        reason = detail[-1] if detail else "no output"
        raise MediaError(f"ffmpeg could not convert {pattern}: {reason}")
    return target


def probe(
    path: str | os.PathLike[str], ffmpeg: str | None = None, timeout: float = 30
) -> tuple[int | None, float | None]:
    """``(frames, fps)`` of a movie (:data:`VIDEO_EXTENSIONS`), its frames counted without
    decoding them. ``(None, None)`` when ffmpeg is missing or fails, or the file is not a
    movie. Never raises."""
    ffmpeg = ffmpeg or find_ffmpeg()
    if not ffmpeg or not str(path).lower().endswith(VIDEO_EXTENSIONS):
        return None, None
    try:
        done = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostdin", "-i", str(path)]
            + ["-map", "0:v:0", "-c", "copy", "-f", "framecrc", "-"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, None
    # framecrc writes a line per frame after its "#" header. ffmpeg's own "frame=" count
    # is not printed for a copied stream since ffmpeg 6.
    frames = sum(1 for line in done.stdout.splitlines() if line and not line.startswith("#"))
    rate = re.search(r"Stream #0:.*Video:.*?([\d.]+) fps", done.stderr)
    if done.returncode != 0 or not frames or rate is None:
        return None, None
    return frames, float(rate[1])


def extract_frames(
    movie: str | os.PathLike[str],
    folder: str | os.PathLike[str],
    start: int,
    count: int,
    *,
    height: int = 1080,
    ffmpeg: str | None = None,
    timeout: float = 120,
) -> list[str]:
    """Write frames ``start`` to ``start + count - 1`` of ``movie`` (counted from 0) into
    ``folder`` as ``000000.jpg``, named by frame number, and return their paths; fewer, or
    none, when the movie ends first. Frames are picked by number, never by seeking to a
    time, so each file is exactly the frame it is named after. Pictures taller than
    ``height`` are scaled down. A frame appears in ``folder`` only once it is whole.
    Raises :class:`MediaError` when ffmpeg is missing or fails, or the movie cannot be read."""
    ffmpeg = ffmpeg or find_ffmpeg()
    if not ffmpeg:
        raise MediaError(FFMPEG_MISSING)
    name = Path(movie).name
    if os.path.dirname(ffmpeg):
        ffmpeg = os.path.abspath(ffmpeg)  # it runs in another folder below
    # Readers of a JPEG, Qt too, take its colours as full range BT.601 whatever the movie's
    # own are (BT.709 for most HD), so they are converted to that.
    scale = f"scale=-1:'min({height},ih)':out_color_matrix=bt601:out_range=pc"
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-i",
        os.path.abspath(movie),
        "-map",
        "0:v:0",
        "-vf",
        f"select='between(n,{start},{start + count - 1})',{scale}",
        "-vsync",
        "0",
        "-frames:v",  # stop there instead of decoding the rest of the movie
        str(count),
        "-q:v",
        "2",
        "-start_number",
        str(start),
        "%06d.jpg",  # relative: a "%" in the folder's own path would be read as a number
    ]
    try:
        Path(folder).mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".pull-", dir=folder) as pulled:
            done = subprocess.run(
                command,
                cwd=pulled,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
            if done.returncode != 0:
                detail = (done.stderr or "").strip().splitlines()
                reason = detail[-1] if detail else "no output"
                raise MediaError(f"ffmpeg could not read frames of {name}: {reason}")
            pictures = sorted(Path(pulled).iterdir())
            return [str(p.replace(Path(folder) / p.name)) for p in pictures]
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise MediaError(f"ffmpeg could not read frames of {name}: {exc}") from exc


def _number(value: float) -> str:
    value = float(value)
    return str(int(value)) if value.is_integer() else repr(value)
