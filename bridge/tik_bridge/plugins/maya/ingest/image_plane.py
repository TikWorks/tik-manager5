"""Bring an image or an image sequence in as an image plane (TM4's ``ingest/image_plane.py``).

Import only. A sequence (``request.sequential``) is given as its first frame, or as a
pattern (``plate.####.exr``, ``plate.%04d.exr``, ``plate.@@@@.exr``) whose first frame on
disk is used.

Fixed from TM4:

* TM4 turned the frame extension on for every image, so a single still looked for
  numbered frames; here only a sequence uses it, and it is driven by the current frame;
* TM4 needed the external ``fileseq`` package; the first frame is found with the stdlib;
* a missing frame or file is a clear ``PluginFailure``;
* ``camera`` (setting) attaches the plane to a camera; empty keeps TM4's free plane;
* the plane is named in a unique namespace, carries the input stamp, and the selection
  is kept;
* the colourspace the publish recorded (``request.colorspace``) is set on the plane.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

import os
import re
from typing import Optional

from tik_bridge.plugins.maya import _maya
from tik_manager5.plugins import (
    Ingestor,
    IngestRequest,
    InputStamp,
    PluginContext,
    PluginFailure,
    Setting,
)

#: ``####``, ``@@@@``, ``%04d`` or ``%d`` in a file name.
_PADDING = re.compile(r"#+|@+|%0?(\d*)d")
#: A trailing frame number before the extension: ``plate.1001.exr``.
_FRAME = re.compile(r"^(.+)\.(\d+)$")


def first_frame(path: str) -> Optional[str]:
    """``path`` when it is a file, else the lowest frame on disk matching its pattern."""
    path = str(path)
    if os.path.isfile(path):
        return path
    folder, name = os.path.split(path)
    match = _PADDING.search(name)
    if match is None or not os.path.isdir(folder or "."):
        return None
    head, tail = re.escape(name[: match.start()]), re.escape(name[match.end() :])
    pattern = re.compile("^%s(-?\\d+)%s$" % (head, tail))
    frames = []
    # scandir: the listing carries each entry's type, so a 2000-frame plate on the NAS
    # is not stat-ed frame by frame (is_file follows symlinks, as os.path.isfile does).
    with os.scandir(folder or ".") as entries:
        for entry in entries:
            found = pattern.match(entry.name)
            if found and entry.is_file():
                frames.append((int(found.group(1)), entry.name))
    if not frames:
        return None
    return os.path.join(folder, min(frames)[1])


def plane_name(path: str) -> str:
    """A node name from the file name, frame number and padding left out."""
    stem = os.path.splitext(os.path.basename(str(path)))[0]
    stem = _PADDING.sub("", stem).rstrip("._")
    match = _FRAME.match(stem)
    if match:
        stem = match.group(1)
    return _maya.namespace_from(stem or "imagePlane")


class ImagePlane(Ingestor):
    name = "image_plane"
    label = "Ingest Image Plane"
    dcc = "maya"
    roles = ("image", "preview", "render", "snapshot")
    extensions = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".exr", ".tga")
    modes = ("import",)
    settings = {
        "width": Setting(12.0, "float", "Image plane width"),
        "camera": Setting("", "str", "Attach to this camera (empty: a free image plane)"),
    }

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        image = first_frame(str(request.path))
        if image is None:
            raise PluginFailure(
                "%s cannot find %s." % (self.label, os.path.basename(str(request.path))),
                str(request.path),
            )
        name = plane_name(image)
        namespace = _maya.unique_namespace(request.namespace or name)
        settings = context.settings
        camera = str(settings.get("camera") or "")
        made = []

        def action():
            c = _maya.cmds()
            if camera and not c.objExists(camera):
                raise PluginFailure("%s cannot find the camera %s." % (self.label, camera))
            flags = {"name": name}
            if camera:
                flags["camera"] = camera
            with _maya.in_namespace(namespace):
                transform, shape = c.imagePlane(**flags)[:2]
            c.setAttr(shape + ".imageName", image.replace("\\", "/"), type="string")
            c.setAttr(shape + ".useFrameExtension", bool(request.sequential))
            if request.sequential and not c.listConnections(shape + ".frameExtension"):
                c.expression(string="%s.frameExtension = frame;" % shape)
            c.setAttr(shape + ".width", float(settings.get("width", 12.0)))
            if request.colorspace:  # recorded at publish (TM5-166)
                c.setAttr(shape + ".colorSpace", request.colorspace, type="string")
            made.append(transform)

        with _maya.keep_selection(), _maya.undo_chunk():
            try:
                action()
            except RuntimeError as exc:
                raise PluginFailure(
                    "%s could not bring in %s: %s"
                    % (self.label, os.path.basename(image), str(exc).strip()),
                    repr(exc),
                ) from exc
        _maya.write_stamps(context, made, request)
        return self.stamp(request)
