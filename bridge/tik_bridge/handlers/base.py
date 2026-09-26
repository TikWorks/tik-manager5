"""``DccHandler``: what the bridge needs from a DCC.

It implements the one handler protocol the engine and the plugins share:
``tik.plugins.dcc.DccHandler``, which extends the engine's
``tik.core.dcc.SceneHandler``. The protocol members are ``name``,
``formats``, ``version()``, ``save_as(path) -> str``, ``save(path=None)``,
``thumbnail(path, width, height) -> str or None``, ``read_input_stamps()``,
``open``, ``is_modified``, ``get_scene_file``, ``preview``, frame ranges and
fps. One handler object serves the engine's save flow and the validators and
extractors. On top of that it carries the part of TM4's ``MainCore`` the panel
and ingest use: ``main_window``, ``get_current_frame`` and the input stamp
writer.

Subclasses set ``name`` and ``formats`` and override the hooks:
``get_dcc_version``, ``_save_as``, ``_save``, ``_capture_thumbnail``,
``current_scene`` and the queries. Every DCC import happens inside those
methods, so a handler module imports in any Python.

Older spellings still work, cheaply: ``dcc_name`` and ``file_formats`` (as
class attributes or on instances) alias ``name`` and ``formats``;
``dcc_version`` aliases ``version()``; ``capture_thumbnail`` returns
``thumbnail(...) is not None``.

Python 3.9 syntax: this file runs inside DCCs.
"""

from __future__ import annotations

import logging
import os
from typing import List, NamedTuple, Optional

__all__ = ["DccHandler", "FrameRanges", "STAMP_ID_ATTR", "STAMP_NUMBER_ATTR"]

LOG = logging.getLogger(__name__)

#: Attribute names of an input stamp on a DCC node.
STAMP_ID_ATTR = "tikPublishVersionId"
STAMP_NUMBER_ATTR = "tikPublishVersionNumber"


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

    #: DCC id, matched against ``work.body.dcc`` and plugins' ``dcc`` (case-insensitively).
    name = "standalone"
    #: Extensions this DCC saves, preferred first.
    formats: List[str] = []
    #: TM4's ``preview_enabled``: whether a thumbnail can be captured at all.
    thumbnails_enabled = False

    def __init_subclass__(cls, **kwargs):
        """Accept the older class attribute spellings ``dcc_name``, ``file_formats``
        and ``dcc_version`` in subclasses."""
        super().__init_subclass__(**kwargs)
        for old, new in (("dcc_name", "name"), ("file_formats", "formats")):
            value = cls.__dict__.get(old)
            if value is None or (isinstance(value, property) and value.fset is not None):
                continue
            # A read-only property under an old name (e.g. a computed ``file_formats``)
            # moves to the new name too, or the base class's empty default would win.
            delattr(cls, old)
            if new not in cls.__dict__:
                setattr(cls, new, value)
        fixed = cls.__dict__.get("dcc_version")
        if isinstance(fixed, str):
            delattr(cls, "dcc_version")
            if "get_dcc_version" not in cls.__dict__:
                cls.get_dcc_version = lambda self, _v=fixed: _v

    # -- identity ------------------------------------------------------------

    def version(self) -> str:
        """The DCC's version string, recorded on every work version."""
        return str(self.get_dcc_version() or "")

    def get_dcc_version(self) -> str:
        return ""

    # -- engine save flow (tik.core.dcc.SceneHandler) ---------------------------

    def save_as(self, path) -> str:
        """Save the open scene to ``path``; return the path actually written."""
        abs_path = os.fspath(path)
        ext = os.path.splitext(abs_path)[1].lower()
        formats = [f.lower() for f in self.formats]
        if formats and ext not in formats:
            raise ValueError("%s cannot save %r files; it saves %s" % (self.name, ext, formats))
        parent = os.path.dirname(abs_path)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        self.pre_save()
        written = self._save_as(abs_path)
        self.post_save()
        return str(written or abs_path)

    def save(self, path=None) -> None:
        """Save the open scene over ``path`` (the current scene when omitted).

        The engine calls this for a plain save of an existing work version. If the
        open scene is not ``path`` it is renamed first, like TM4's save_as.
        """
        target = os.fspath(path) if path else self.current_scene()
        if not target:
            raise RuntimeError("the scene has never been saved; there is nothing to save over")
        self.pre_save()
        current = self.current_scene()
        if current and _norm(current) == _norm(target):
            self._save(target)
        else:
            self._save_as(target)
        self.post_save()

    def thumbnail(self, path, width: int, height: int) -> Optional[str]:
        """Write a JPEG thumbnail of the viewport to ``path``; return it, or None."""
        if not self.thumbnails_enabled:
            return None
        abs_path = os.fspath(path)
        parent = os.path.dirname(abs_path)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        try:
            written = self._capture_thumbnail(abs_path, int(width), int(height))
        except Exception as exc:  # a thumbnail never fails a save
            LOG.warning("%s thumbnail failed: %s", self.name, exc)
            return None
        return abs_path if written and os.path.isfile(abs_path) else None

    def read_input_stamps(self) -> List[str]:
        """Publish version ids the open scene loaded or referenced, deduplicated, in scene order."""
        seen: List[str] = []
        for publish_version_id, _number, _node in self.iter_input_stamps():
            if publish_version_id and publish_version_id not in seen:
                seen.append(publish_version_id)
        return seen

    def get_scene_file(self) -> Optional[str]:
        """Absolute path of the open scene, or None when it was never saved."""
        return self.current_scene()

    def preview(self, path, camera, resolution, frame_range, settings=None) -> Optional[str]:
        return None

    # -- scene -------------------------------------------------------------------

    def open(self, path, force: bool = True) -> None:
        """Open a scene. ``force`` discards unsaved changes."""
        raise NotImplementedError("%s cannot open scenes" % self.name)

    def is_modified(self) -> bool:
        """True if the open scene has unsaved changes."""
        return False

    def current_scene(self) -> Optional[str]:
        """Hook behind ``get_scene_file``: the open scene's absolute path, or None."""
        return None

    def get_ranges(self) -> Optional[FrameRanges]:
        return None

    def set_ranges(self, ranges) -> None:
        raise NotImplementedError("%s has no timeline" % self.name)

    def get_fps(self) -> Optional[float]:
        return None

    def set_fps(self, fps: float) -> None:
        raise NotImplementedError("%s has no frame rate" % self.name)

    def get_current_frame(self) -> Optional[float]:
        return None

    def main_window(self):
        """The DCC's main Qt window to parent the panel to, or None."""
        return None

    # -- input stamps (ingest) -------------------------------------------------------

    def iter_input_stamps(self):
        """Yield ``(publish_version_id, number, node)`` for every stamp in the open scene."""
        return iter(())

    def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
        """Mark ``node`` (a reference or an imported top node) as coming from a publish version."""
        raise NotImplementedError("%s cannot stamp scene nodes" % self.name)

    # -- hooks, as TM4's MainCore -------------------------------------------------

    def pre_save(self) -> None:
        """Called before every save. Override for studio tweaks."""

    def post_save(self) -> None:
        """Called after every save."""

    def _save_as(self, abs_path: str) -> str:
        raise NotImplementedError("%s cannot save scenes" % self.name)

    def _save(self, abs_path: str) -> None:
        self._save_as(abs_path)

    def _capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
        return False

    # -- older spellings, kept as cheap aliases --------------------------------------

    @property
    def dcc_name(self) -> str:
        return self.name

    @dcc_name.setter
    def dcc_name(self, value: str) -> None:
        self.name = value

    @property
    def file_formats(self) -> List[str]:
        return list(self.formats)

    @file_formats.setter
    def file_formats(self, value) -> None:
        self.formats = list(value)

    @property
    def dcc_version(self) -> str:
        return self.version()

    def capture_thumbnail(self, abs_path: str, width: int, height: int) -> bool:
        return self.thumbnail(abs_path, width, height) is not None

    def __repr__(self) -> str:
        return "<%s %s>" % (type(self).__name__, self.name)
