"""Video conversion for previews (TM5-105): image sequences to H.264 mp4 with ffmpeg.

TM4 converted playblasts with ffmpeg through its own ``ffmpeg_wrapper`` and opened a
console window on Windows while doing it. Here ffmpeg is found once (the
``preview.ffmpeg_path`` setting, then ``TIK_FFMPEG``, then ``PATH``), runs without a
window, and a missing ffmpeg is not an error: the preview keeps its images and says why
there is no video. Standard library only, so the bridge can call it inside a DCC.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

__all__ = ["MediaError", "VIDEO_EXTENSIONS", "find_ffmpeg", "sequence_to_mp4"]

#: Files a viewer plays as video (the hub's Play preview picks these first).
VIDEO_EXTENSIONS = (".mp4", ".mov", ".avi", ".mkv", ".webm")


class MediaError(RuntimeError):
    """ffmpeg is missing or failed; the message says which, in a person's words."""


def find_ffmpeg(configured: str | None = None) -> str | None:
    """The ffmpeg to use: ``configured`` (a file or a folder holding it), then the
    ``TIK_FFMPEG`` environment variable, then ``PATH``. None when there is none."""
    name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    for candidate in (configured, os.environ.get("TIK_FFMPEG")):
        if not candidate:
            continue
        path = Path(os.path.expandvars(os.path.expanduser(str(candidate))))
        if path.is_dir():
            path = path / name
        if path.is_file():
            return str(path)
    return shutil.which("ffmpeg")


def sequence_to_mp4(
    sequence: Mapping[str, Any],
    folder: str | os.PathLike[str],
    output: str | os.PathLike[str],
    *,
    fps: float = 24.0,
    crf: int = 23,
    ffmpeg: str | None = None,
    timeout: float = 600.0,
) -> Path:
    """Convert one recorded sequence (``tik_manager5.engine.sequences``: ``pattern``,
    ``first``, ``padding``) found in ``folder`` to an H.264 mp4 at ``output``. Odd sizes
    are padded to even ones (H.264 needs them) and the pixel format is yuv420p, so
    every player opens it. Raises :class:`MediaError`."""
    ffmpeg = ffmpeg or find_ffmpeg()
    if not ffmpeg:
        raise MediaError("ffmpeg was not found (set Settings > Preview > ffmpeg path).")
    pattern = str(sequence["pattern"])
    padding = int(sequence.get("padding") or pattern.count("#") or 4)
    numbered = pattern.replace("#" * padding, "%0" + str(padding) + "d", 1)
    crf = min(51, max(0, int(crf)))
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
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        str(crf),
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


def _number(value: float) -> str:
    value = float(value)
    return str(int(value)) if value.is_integer() else repr(value)
