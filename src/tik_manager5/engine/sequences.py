"""Frame sequences in publish elements (TM5-166, sequence-aware ingest).

A render, a plate or a playblast is a folder of numbered files. When a folder element is
published, the files are grouped into sequences (``beauty.1001.exr`` ...
``beauty.1100.exr``) and each one is recorded on the element: its pattern, first and last
frame, padding, count and the frames missing in between. An ingestor then gets the frame
range, padding and colourspace explicitly instead of guessing from the file names.

Better than TM4: TM4 needed the external ``fileseq`` package inside each ingestor and
recorded nothing at publish time, so a Nuke Read or a Maya image plane re-scanned the
network folder on every ingest. Here the scan happens once, on the publishing machine,
with the standard library, and holes in a sequence are visible before anyone loads it.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = ["Sequence", "describe_folder", "find_sequences", "frame_ranges", "split_frame"]

#: ``<head><frame><tail>``: the frame is the last run of digits before the extension,
#: after ``.`` or ``_`` (``beauty.1001.exr``, ``plate_0101.dpx``). A frame may be negative.
_FRAMED = re.compile(r"^(?P<head>.*?[._])(?P<frame>-?\d+)(?P<tail>\.[^.\\/]+)$")
#: How many missing frames are listed before the list is cut.
MAX_MISSING = 200


def split_frame(name: str) -> tuple[str, str, str] | None:
    """``("beauty.", "1001", ".exr")`` for ``beauty.1001.exr``; None without a frame."""
    match = _FRAMED.match(name)
    if match is None:
        return None
    return match["head"], match["frame"], match["tail"]


def frame_ranges(frames: Iterable[int]) -> list[list[int]]:
    """``[[1, 3], [7, 7]]`` for ``1, 2, 3, 7``."""
    out: list[list[int]] = []
    for frame in sorted(set(frames)):
        if out and frame == out[-1][1] + 1:
            out[-1][1] = frame
        else:
            out.append([frame, frame])
    return out


@dataclass
class Sequence:
    head: str
    tail: str
    padding: int
    frames: list[int] = field(default_factory=list)

    @property
    def pattern(self) -> str:
        """``beauty.####.exr``."""
        return f"{self.head}{'#' * self.padding}{self.tail}"

    @property
    def name(self) -> str:
        """``beauty``: the head without its separator."""
        return self.head.rstrip("._") or self.head

    def file(self, frame: int) -> str:
        sign = "-" if frame < 0 else ""
        return f"{self.head}{sign}{abs(frame):0{self.padding}d}{self.tail}"

    def to_dict(self, folder: str = "") -> dict[str, Any]:
        frames = sorted(set(self.frames))
        first, last = frames[0], frames[-1]
        # Walk the gaps, never the span: ``cache_1`` and ``cache_1729700000`` are two files.
        missing: list[int] = []
        for a, b in zip(frames, frames[1:]):
            if len(missing) >= MAX_MISSING:
                break
            missing.extend(range(a + 1, min(b, a + 1 + MAX_MISSING - len(missing))))
        prefix = f"{folder}/" if folder else ""
        return {
            "pattern": prefix + self.pattern,
            "first_file": prefix + self.file(first),
            "first": first,
            "last": last,
            "padding": self.padding,
            "count": len(frames),
            "missing": frame_ranges(missing),
            "missing_count": (last - first + 1) - len(frames),
        }


def find_sequences(names: Iterable[str]) -> tuple[list[Sequence], list[str]]:
    """Group file names into sequences of two or more frames. Returns ``(sequences,
    other names)``. Frames padded differently (``1.exr`` and ``0001.exr``) are kept
    apart unless the padding is only the frame's own width (``999``, ``1000``)."""
    groups: dict[tuple[str, str, int], list[int]] = {}
    unpadded: dict[tuple[str, str], list[int]] = {}
    rest = []
    for name in names:
        parts = split_frame(name)
        if parts is None:
            rest.append(name)
            continue
        head, digits, tail = parts
        frame = int(digits)
        width = len(digits.lstrip("-"))
        if digits.lstrip("-").startswith("0") or width == 1:
            groups.setdefault((head, tail, width), []).append(frame)
        else:  # 1000, 999: could be any padding up to its width
            unpadded.setdefault((head, tail), []).append(frame)
    for (head, tail), frames in unpadded.items():
        widths = [w for (h, t, w) in groups if h == head and t == tail]
        width = max(widths) if widths else min(len(str(abs(f))) for f in frames)
        groups.setdefault((head, tail, width), []).extend(frames)
    sequences = []
    for (head, tail, width), frames in sorted(groups.items()):
        if len(frames) < 2:
            rest.append(Sequence(head, tail, width, frames).file(frames[0]))
            continue
        sequences.append(Sequence(head, tail, width, sorted(set(frames))))
    return sequences, sorted(rest)


def describe_folder(folder: Path, meta: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """What a folder element holds, for its record: ``sequence`` when the folder is one
    sequence (its files and nothing else), else ``sequences`` (one per pattern) when it
    has any. Folders below are scanned too, their sequences named by relative path."""
    found: list[dict[str, Any]] = []
    others = 0
    for current, dirs, files in os.walk(folder):
        dirs.sort()
        rel = os.path.relpath(current, folder).replace("\\", "/")
        rel = "" if rel == "." else rel
        sequences, rest = find_sequences(files)
        others += len(rest)
        found.extend(s.to_dict(rel) for s in sequences)
    colorspace = str((meta or {}).get("colorspace") or "")
    if colorspace:
        for item in found:
            item["colorspace"] = colorspace
    if len(found) == 1 and not others:
        return {"sequence": found[0]}
    return {"sequences": found} if found else {}
