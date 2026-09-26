"""``DccHandler``: what the bridge needs from a DCC.

It implements the engine's ``SceneHandler`` protocol (``tik.engine.versions``):
``dcc_name``, ``dcc_version``, ``file_formats``, ``save_as(abs_path)``,
``save(abs_path)``, ``capture_thumbnail(abs_path, width, height)`` and
``read_input_stamps()``. On top of that it carries the part of TM4's
``MainCore`` the five-action panel uses: ``open``, ``is_modified``,
``current_scene``, frame ranges and fps, and the input stamp writer that
ingest calls.

It also answers to the plugin API's handler protocol (``tik.plugins.dcc``:
``name``, ``formats``, ``get_scene_file``, ``thumbnail``, ``get_fps``,
``version()``), so one handler object serves both the engine and the
validators and extractors.

Subclasses override the underscore hooks (``_save_as``, ``_save``, ...) and
the queries. Every DCC import happens inside those methods, so a handler
module imports in any Python.

Python 3.9 syntax: this file runs inside DCCs.
"""

from __future__ import annotations

import logging
import os
from typing import List, NamedTuple, Optional

__all__ = ["DccHandler", "FrameRanges", "STAMP_ID_ATTR", "STAMP_NUMBER_ATTR"]

LOG = logging.getLogger(__name__)

#: Attribute names of an input stamp on a DCC node.
STAMP_ID_ATTR = "tikPublishId"
STAMP_NUMBER_ATTR = "tikPublishNumber"


class FrameRanges(NamedTuple):
    """Timeline ranges, in TM4's order: animation start, user min, user max, animation end."""

    start: float
    min: float
    max: float
    end: float

    @classmethod
    def from_list(cls, values) -> FrameRanges:
        start, lo, hi, end = values
        return cls(float(start), float(lo), float(hi), float(end))

    def to_list(self) -> List[float]:
        return [self.start, self.min, self.max, self.end]


def _norm(path) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(str(path))))


class DccHandler:
    """Base DCC handler. Subclass per DCC; the defaults suit a DCC with no scene."""

    #: DCC id, matched against ``work.body.dcc`` (case-insensitively).
    dcc_name = "standalone"
    #: Extensions this DCC saves, preferred first.
    file_formats: List[str] = []
    #: TM4's ``preview_enabled``: whether a thumbnail can be captured at all.
    thumbnails_enabled = False

    # -- identity ------------------------------------------------------------

    @property
    def dcc_version(self) -> str:
        """The DCC's version string, recorded on every version."""
        return self.get_dcc_version()

    def get_dcc_version(self) -> str:
        return ""

    # -- engine SceneHandler protocol ------------------------------------------

    def save_as(self, abs_path: str) -> str:
        """Save the open scene to ``abs_path``; return the path actually written."""
        abs_path = str(abs_path)
        ext = os.path.splitext(abs_path)[1].lower()
        formats = [f.lower() for f in self.file_formats]
        if formats and ext not in formats:
            raise ValueError("%s cannot save %r files; it saves %s" % (self.dcc_name, ext, formats))
        parent = os.path.dirname(abs_path)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        self.pre_save()
        written = self._save_as(abs_path)
        self.post_save()
        return str(written or abs_path)

    def save(self, abs_path: Optional[str] = None) -> None:
        """Save the open scene over ``abs_path`` (the current scene when omitted).

        The engine calls this for a plain save of an existing version. If the
        open scene is not ``abs_path`` it is renamed first, like TM4's save_as.
        """
        target = str(abs_path) if abs_path else self.current_scene()
        if not target:
            raise RuntimeError("the scene has never been saved; there is nothing to save over")
        self.pre_save()
        current = self.current_scene()
        if current and _norm(current) == _norm(target):
            self._save(target)
        else:
            self._save_as(target)
        self.post_save()

    def capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
        """Write a JPEG thumbnail of the viewport to ``abs_path``. False if not possible."""
        if not self.thumbnails_enabled:
            return False
        parent = os.path.dirname(str(abs_path))
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        try:
            written = self._capture_thumbnail(str(abs_path), int(width), int(height))
        except Exception as exc:  # a thumbnail never fails a save
            LOG.warning("%s thumbnail failed: %s", self.dcc_name, exc)
            return False
        return bool(written) and os.path.isfile(str(abs_path))

    def read_input_stamps(self) -> List[str]:
        """Publish ids the open scene loaded or referenced, deduplicated, in scene order."""
        seen: List[str] = []
        for publish_id, _number, _node in self.iter_input_stamps():
            if publish_id and publish_id not in seen:
                seen.append(publish_id)
        return seen

    # -- scene -------------------------------------------------------------------

    def open(self, abs_path: str, force: bool = True) -> None:
        """Open a scene. ``force`` discards unsaved changes."""
        raise NotImplementedError("%s cannot open scenes" % self.dcc_name)

    def is_modified(self) -> bool:
        """True if the open scene has unsaved changes."""
        return False

    def current_scene(self) -> Optional[str]:
        """Absolute path of the open scene, or None when it was never saved."""
        return None

    def get_ranges(self) -> Optional[FrameRanges]:
        return None

    def set_ranges(self, ranges) -> None:
        raise NotImplementedError("%s has no timeline" % self.dcc_name)

    def get_fps(self) -> Optional[float]:
        return None

    def set_fps(self, fps: float) -> None:
        raise NotImplementedError("%s has no frame rate" % self.dcc_name)

    def get_current_frame(self) -> Optional[float]:
        return None

    def main_window(self):
        """The DCC's main Qt window to parent the panel to, or None."""
        return None

    # -- input stamps (ingest) -------------------------------------------------------

    def iter_input_stamps(self):
        """Yield ``(publish_id, number, node)`` for every stamp in the open scene."""
        return iter(())

    def write_input_stamp(self, node, publish_id: str, number: int) -> None:
        """Mark ``node`` (a reference or an imported top node) as coming from a publish."""
        raise NotImplementedError("%s cannot stamp scene nodes" % self.dcc_name)

    # -- hooks, as TM4's MainCore -------------------------------------------------

    def pre_save(self) -> None:
        """Called before every save. Override for studio tweaks."""

    def post_save(self) -> None:
        """Called after every save."""

    def _save_as(self, abs_path: str) -> str:
        raise NotImplementedError("%s cannot save scenes" % self.dcc_name)

    def _save(self, abs_path: str) -> None:
        self._save_as(abs_path)

    def _capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
        return False

    # -- plugin API (tik.plugins.dcc.DccHandler) aliases ------------------------------

    @property
    def name(self) -> str:
        return self.dcc_name

    @property
    def formats(self) -> List[str]:
        return list(self.file_formats)

    def version(self) -> str:
        return self.dcc_version

    def get_scene_file(self):
        return self.current_scene()

    def thumbnail(self, path, width: int, height: int):
        return path if self.capture_thumbnail(str(path), width, height) else None

    def preview(self, path, camera, resolution, frame_range, settings=None):
        return None

    def __repr__(self) -> str:
        return "<%s %s>" % (type(self).__name__, self.dcc_name)
