"""Bring an image sequence, a still or a movie in with a Read node (TM4's
``ingest/sequence.py``).

As TM4: the Read gets the sequence's frame range and the colourspace the publish
recorded. Fixed from TM4: no ``fileseq`` package is needed (the publish recorded the
range, TM5-166); a single still is not turned into a sequence; the Read's format follows
the image instead of TM4's broken ``addFormat`` call (it read the metadata before the file
was loaded); a bundle (one sequence per Write node) comes in whole, one Read per piece.

Python 3.9 syntax: this runs inside Nuke.
"""

from __future__ import annotations

import os
import re

from tik_bridge.plugins.nuke import _nuke
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext
from tik_manager5.plugins.api import PluginFailure

IMAGE_EXTENSIONS = (".exr", ".dpx", ".tif", ".tiff", ".png", ".jpg", ".jpeg", ".tga", ".hdr")
MOVIE_EXTENSIONS = (".mov", ".mp4", ".mxf", ".avi")
_FRAME = re.compile(r"^(?P<base>.+?)\.(?P<frame>-?\d+)\.(?P<ext>[^.]+)$")


def _sequences(folder: str):
    """``{pattern: (first, last)}`` of the numbered files in ``folder``."""
    found = {}
    for name in sorted(os.listdir(folder)):
        match = _FRAME.match(name)
        if not match or "." + match.group("ext").lower() not in IMAGE_EXTENSIONS:
            continue
        digits = match.group("frame").lstrip("-")
        pattern = "%s.%s.%s" % (match.group("base"), "#" * len(digits), match.group("ext"))
        frame = int(match.group("frame"))
        first, last = found.get(pattern, (frame, frame))
        found[pattern] = (min(first, frame), max(last, frame))
    return found


class Sequence(Ingestor):
    name = "sequence"
    label = "Ingest Sequence"
    dcc = "nuke"
    roles = ()
    extensions = IMAGE_EXTENSIONS + MOVIE_EXTENSIONS
    modes = ("import", "reference")

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        path = str(request.path)
        dcc = _nuke.handler(context)
        reads = []
        if os.path.isdir(path):
            sequences = _sequences(path)
            if not sequences:
                raise PluginFailure("%s holds no image sequence." % os.path.basename(path))
            for pattern, (first, last) in sequences.items():
                reads.append(self._read(os.path.join(path, pattern), first, last, request))
        elif request.sequential and request.frames:
            frames = request.frames
            pattern = os.path.join(os.path.dirname(path), str(frames["pattern"]))
            reads.append(self._read(pattern, int(frames["first"]), int(frames["last"]), request))
        else:
            if not os.path.exists(path):
                raise PluginFailure("Cannot find %s." % os.path.basename(path), path)
            reads.append(self._read(path, None, None, request))
        for read in reads:
            dcc.write_input_stamp(read, request.publish_version_id, request.number)
        return self.stamp(request)

    def _read(self, path, first, last, request):
        node = _nuke.nuke().nodes.Read()
        node["file"].fromUserText(path.replace("\\", "/"))
        if first is not None:
            for knob in ("first", "origfirst"):
                node[knob].setValue(first)
            for knob in ("last", "origlast"):
                node[knob].setValue(last)
        if request.colorspace:  # recorded at publish (TM5-166)
            node["colorspace"].setValue(request.colorspace)
        return node
