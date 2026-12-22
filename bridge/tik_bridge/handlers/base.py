"""``DccHandler``: what the bridge needs from a DCC.

It implements the one handler protocol the engine and the plugins share:
``tik_manager5.plugins.dcc.DccHandler``, which extends the engine's
``tik_manager5.core.dcc.SceneHandler``. The protocol members are ``name``,
``formats``, ``version()``, ``save_as(path) -> str``, ``save(path=None)``,
``thumbnail(path, width, height) -> str or None``, ``read_input_stamps()``,
``open``, ``is_modified``, ``get_scene_file``, ``preview``, frame ranges,
fps and resolution. One handler object serves the engine's save flow and the validators and
extractors. On top of that it carries the part of TM4's ``MainCore`` the hub's
attachment and ingest use: ``main_window``, ``get_current_frame`` and the input stamp
writer.

Subclasses set ``name`` and ``formats`` and override the hooks:
``get_dcc_version``, ``_save_as``, ``_save``, ``_capture_thumbnail``,
``_save_selection`` and ``selection_count`` (Export Selection as Work),
``current_scene`` and the queries. Every DCC import happens inside those
methods, so a handler module imports in any Python.

``apply_metadata`` sets the scene's fps, frame range and resolution from the
project's metadata (TM4's keys ``fps``, ``start_frame``, ``end_frame``,
``resolution``) when a new work starts; ``metadata_mismatches`` is TM4's
metadata pre-check, reported before a save. Both use the hooks above, so a
handler only implements ``set_fps``, ``set_ranges`` and ``set_resolution``.

Older spellings still work, cheaply: ``dcc_name`` and ``file_formats`` (as
class attributes or on instances) alias ``name`` and ``formats``;
``dcc_version`` aliases ``version()``; ``capture_thumbnail`` returns
``thumbnail(...) is not None``.

Python 3.9 syntax: this file runs inside DCCs.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, FrozenSet, List, Mapping, NamedTuple, Optional, Sequence, Tuple

__all__ = [
    "CAPABILITY_NAMES",
    "DccHandler",
    "FrameRanges",
    "PROJECT_ENV",
    "remap_path",
    "repathable",
    "STAMP_ID_ATTR",
    "STAMP_NUMBER_ATTR",
    "STAMP_INGEST_ATTR",
]

LOG = logging.getLogger(__name__)

#: Attribute names of an input stamp on a DCC node.
STAMP_ID_ATTR = "tikPublishVersionId"
STAMP_NUMBER_ATTR = "tikPublishVersionNumber"
#: How the stamped node came in, as JSON: ``{"role", "mode", "ingestor"}``.
STAMP_INGEST_ATTR = "tikIngest"
#: The open project's root, set whenever the bridge points a DCC at a project.
PROJECT_ENV = "TIK_PROJECT"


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


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _resolution(value: Any) -> Optional[Tuple[int, int]]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    width, height = _number(value[0]), _number(value[1])
    if width is None or height is None or width <= 0 or height <= 0:
        return None
    return int(width), int(height)


def _frame(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def remap_path(path, remap: Mapping[str, str]) -> str:
    """``path`` with the longest ``remap`` root it starts with replaced by its target;
    unchanged when none matches. Drive letters and UNC shares match in any case."""
    text = str(path).replace("\\", "/")
    for alias in sorted(remap, key=len, reverse=True):
        root = alias.replace("\\", "/").rstrip("/")
        head = text[: len(root)]
        windows = root[1:2] == ":" or root.startswith("//")
        same = head.lower() == root.lower() if windows else head == root
        if root and same and (len(text) == len(root) or text[len(root)] == "/"):
            return remap[alias].replace("\\", "/").rstrip("/") + text[len(root) :]
    return str(path)


#: TM4's frame range notation in a piece's path: ``cam.1001-1100#.jpg``.
_RANGE = re.compile(r"\d+-\d+[#@]+")


def repathable(abs_path) -> bool:
    """Whether a file reader can be pointed at ``abs_path`` in place: not a folder (a
    bundle, or a sequence's folder) and not a range like ``cam.1001-1100#.jpg``. The
    rest is brought in again by its ingestor, which expands them."""
    return not os.path.isdir(str(abs_path)) and not _RANGE.search(os.path.basename(str(abs_path)))


def _norm(path) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(str(path))))


#: What a handler can declare it does (``DccHandler.CAPABILITIES``).
CAPABILITY_NAMES = (
    "save_selection",
    "thumbnail",
    "import",
    "reference",
    "ingest",
    "fps",
    "ranges",
    "resolution",
    "project",
    "cameras",
    "reload",
)


class DccHandler:
    """Base DCC handler. Subclass per DCC; the defaults suit a DCC with no scene."""

    #: DCC id, matched against ``work.body.dcc`` and plugins' ``dcc`` (case-insensitively).
    name = "standalone"
    #: Extensions this DCC saves, preferred first.
    formats: List[str] = []
    #: TM4's ``preview_enabled``: whether a thumbnail can be captured at all.
    thumbnails_enabled = False
    #: What this DCC can do, declared (TM5-155): names from ``CAPABILITY_NAMES``. The
    #: hub reads them through ``engine.hello`` instead of probing for methods; a test
    #: keeps each declaration true to what the handler implements. None: work it out.
    CAPABILITIES: Optional[FrozenSet[str]] = None
    #: The DCC has one frame range, not an animation range around a playback range
    #: (Nuke, Blender, 3ds Max): a pre-flight compares the range with handles (TM5-153).
    single_range = False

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

    # -- engine save flow (tik_manager5.core.dcc.SceneHandler) ---------------------------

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

    # -- capabilities (TM5-155) -------------------------------------------------------

    def capabilities(self) -> FrozenSet[str]:
        """What this DCC can do: its ``CAPABILITIES``, else what it implements."""
        if self.CAPABILITIES is not None:
            return frozenset(self.CAPABILITIES)
        return self.implemented_capabilities()

    def implemented_capabilities(self) -> FrozenSet[str]:
        """What the handler's methods implement, worked out from what it overrides."""
        cls = type(self)

        def overrides(name: str) -> bool:
            mine = getattr(cls, name, None)
            return mine is not None and mine is not getattr(DccHandler, name, None)

        found = {
            "save_selection": overrides("_save_selection"),
            "thumbnail": bool(getattr(cls, "thumbnails_enabled", False)),
            "import": hasattr(cls, "import_scene"),
            "reference": hasattr(cls, "reference_scene"),
            "ingest": overrides("ingest"),
            "fps": overrides("get_fps"),
            "ranges": overrides("get_ranges"),
            "resolution": overrides("get_resolution"),
            "project": overrides("_set_project_context"),
            "cameras": hasattr(cls, "cameras"),
            "reload": overrides("reload_input"),
        }
        return frozenset(k for k, v in found.items() if v)

    # -- Export Selection as Work (TM4's save_selection) -------------------------------

    @property
    def can_save_selection(self) -> bool:
        """True when this DCC can save its selection as a scene of its own. The hub offers
        Export Selection as Work only then (TM4 offered it everywhere and raised)."""
        return type(self)._save_selection is not DccHandler._save_selection

    def save_selection(self, path) -> str:
        """Save what is selected in the open scene to ``path`` as a scene of its own and
        return the path written. The open scene keeps its name and its unsaved changes."""
        if not self.can_save_selection:
            raise NotImplementedError("%s cannot export the selection" % self.name)
        abs_path = os.fspath(path)
        ext = os.path.splitext(abs_path)[1].lower()
        formats = [f.lower() for f in self.formats]
        if formats and ext not in formats:
            raise ValueError("%s cannot save %r files; it saves %s" % (self.name, ext, formats))
        if self.selection_count() == 0:
            raise RuntimeError("Nothing is selected. Select what to export first.")
        parent = os.path.dirname(abs_path)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        self.pre_save()
        written = self._save_selection(abs_path)
        self.post_save()
        return str(written or abs_path)

    def selection_count(self) -> Optional[int]:
        """How many things are selected, or None when the DCC cannot say."""
        return None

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

    def get_resolution(self) -> Optional[Tuple[int, int]]:
        """The scene's render resolution ``(width, height)``, or None when it has none."""
        return None

    def set_resolution(self, width: int, height: int) -> None:
        raise NotImplementedError("%s has no scene resolution" % self.name)

    def get_current_frame(self) -> Optional[float]:
        return None

    # -- metadata (TM4's fps, frame range and resolution) ---------------------------------

    def apply_metadata(
        self, metadata: Mapping[str, Any], keys: Optional[Sequence[str]] = None
    ) -> List[str]:
        """Set the open scene's fps, frame range and resolution from resolved metadata.

        ``metadata`` is ``Engine.metadata(...).values``; ``keys`` (``fps``,
        ``frame_range``, ``resolution``) limits it to those, as a pre-flight's Fix does.
        Keys the DCC cannot set (no timeline, no resolution) or values of the wrong shape
        are skipped; a failure on one key never stops the others. Returns one line per
        change, for the artist.
        """
        done: List[str] = []
        fps = _number(metadata.get("fps"))
        if keys is not None and "fps" not in keys:
            fps = None
        if fps is not None and fps > 0:
            self._try(done, "fps %s" % _frame(fps), lambda: self.set_fps(fps))
        start = _number(metadata.get("start_frame"))
        end = _number(metadata.get("end_frame"))
        if keys is not None and "frame_range" not in keys:
            start = end = None
        if start is not None or end is not None:
            current = self._query(self.get_ranges)
            if start is None:
                start = current.start if current is not None else None
            if end is None:
                end = current.end if current is not None else None
            if start is not None and end is not None and start <= end:
                # The shot's range with handles plays; the rolls widen the animation range
                # (TM5-153). A DCC with one range takes the range with handles.
                from tik_manager5.engine.preflight import expected_ranges

                full = dict(metadata, start_frame=start, end_frame=end)
                ranges = FrameRanges(*expected_ranges(full, self.single_range))
                text = "frame range %s-%s" % (_frame(ranges.min), _frame(ranges.max))
                if (ranges.start, ranges.end) != (ranges.min, ranges.max):
                    text += " (animation %s-%s)" % (_frame(ranges.start), _frame(ranges.end))
                self._try(done, text, lambda: self.set_ranges(ranges))
        resolution = _resolution(metadata.get("resolution"))
        if keys is not None and "resolution" not in keys:
            resolution = None
        if resolution is not None:
            text = "resolution %dx%d" % resolution
            self._try(done, text, lambda: self.set_resolution(*resolution))
        return done

    def metadata_mismatches(self, metadata: Mapping[str, Any]) -> List[str]:
        """TM4's metadata pre-check: what in the open scene differs from the metadata."""
        out: List[str] = []
        fps = _number(metadata.get("fps"))
        current_fps = self._query(self.get_fps)
        if fps and current_fps and abs(float(current_fps) - fps) > 1e-3:
            out.append(
                "The scene runs at %s fps; the project says %s fps."
                % (_frame(round(float(current_fps), 3)), _frame(fps))
            )
        ranges = self._query(self.get_ranges)
        if ranges is not None:
            from tik_manager5.engine.preflight import preflight

            found = preflight(metadata, dict(self.scene_facts(), fps=None, ranges=tuple(ranges)))
            out += [f.message for f in found if f.key == "frame_range"]
        resolution = _resolution(metadata.get("resolution"))
        current = self._query(self.get_resolution)
        if resolution is not None and current is not None and tuple(current) != resolution:
            out.append(
                "The scene renders at %dx%d; the project says %dx%d."
                % (tuple(current) + resolution)
            )
        return out

    def scene_facts(self) -> Dict[str, Any]:
        """What a pre-flight compares (TM5-153): ``dcc``, ``dcc_version``, ``fps``,
        ``ranges`` (four numbers) and ``single_range``. A query that fails reads as None."""
        ranges = self._query(self.get_ranges)
        fps = self._query(self.get_fps)
        return {
            "dcc": self.name,
            "dcc_version": str(self._query(self.get_dcc_version) or ""),
            "fps": float(fps) if fps else None,
            "ranges": [float(v) for v in ranges] if ranges is not None else None,
            "single_range": bool(self.single_range),
        }

    def _query(self, getter):
        try:
            return getter()
        except Exception as exc:  # a DCC query never breaks a save
            LOG.debug("%s query failed: %s", self.name, exc)
            return None

    def _try(self, done: List[str], text: str, action) -> None:
        try:
            action()
        except NotImplementedError:
            return
        except Exception as exc:  # one key failing never stops the others
            LOG.warning("%s could not set %s: %s", self.name, text, exc)
            done.append("Could not set %s: %s" % (text, exc))
            return
        done.append("Set %s" % text)

    def main_window(self):
        """The DCC's main Qt window, which owns the hub's, or None."""
        return None

    # -- project context (decision 0014, item 9) -------------------------------------

    def set_project_context(
        self, project_root: str, remap: Optional[Mapping[str, str]] = None
    ) -> List[str]:
        """Point the DCC at the project (TM4's set project), run on open, Save New Work and
        save. ``remap`` maps every other mount of the projects root (another OS's drive,
        an old share) to this machine's, so a scene saved elsewhere finds its files.

        ``TIK_PROJECT`` is always set, for paths and expressions that use it. Returns
        what changed, for the artist; empty when the DCC already pointed there.
        DCCs override :meth:`_set_project_context`."""
        root = os.path.normpath(str(project_root)).replace("\\", "/")
        os.environ[PROJECT_ENV] = root
        done: List[str] = []
        try:
            self._set_project_context(root, dict(remap or {}), done)
        except NotImplementedError:
            pass
        except Exception as exc:  # setting the project never breaks an open or a save
            LOG.warning("%s could not set the project: %s", self.name, exc)
            done.append("Could not set the %s project: %s" % (self.name, exc))
        return done

    def _set_project_context(self, root: str, remap: Mapping[str, str], done: List[str]):
        """Set the DCC's project to ``root`` and map ``remap``'s roots; append what changed
        to ``done``."""
        raise NotImplementedError

    # -- input stamps (ingest) -------------------------------------------------------

    @property
    def stamps_inputs(self) -> bool:
        """Whether this DCC stamps what it brings in (it implements ``write_input_stamp``).
        A work version saved from it says so, and an input it does not find stamped is
        then "not found in scene" (kept, never dropped; TM5-175)."""
        return type(self).write_input_stamp is not DccHandler.write_input_stamp

    def iter_input_stamps(self):
        """Yield ``(publish_version_id, number, node)`` for every stamp in the open scene."""
        return iter(())

    def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
        """Mark ``node`` (a reference or an imported top node) as coming from a publish version."""
        raise NotImplementedError("%s cannot stamp scene nodes" % self.name)

    def read_input_paths(self) -> List[str]:
        """Files the open scene reads from outside itself (references, caches), absolute.
        A save maps the ones with no stamp to publish versions by path. Optional."""
        return []

    def write_ingest_info(self, node, info: Mapping[str, Any]) -> None:
        """Note on a stamped ``node`` how it came in (``role``, ``mode``, ``ingestor``), so
        the scene inventory can update or switch it the same way. Optional."""

    def ingest_info(self, node) -> dict:
        """What :meth:`write_ingest_info` noted on ``node``; empty when nothing was."""
        return {}

    def node_label(self, node) -> str:
        """How the scene inventory names a stamped ``node`` (its name in the DCC)."""
        return str(node)

    def select_nodes(self, nodes: List[Any]) -> None:
        """Select ``nodes`` in the scene (the inventory's Select)."""
        raise NotImplementedError("%s cannot select scene nodes" % self.name)

    def remove_input(self, node) -> None:
        """Take a stamped ``node`` out of the scene: unload and remove a reference, delete
        an imported node (the inventory's Remove, and Update when it cannot repath)."""
        raise NotImplementedError("%s cannot remove scene nodes" % self.name)

    def replace_input(self, node, abs_path: str) -> bool:
        """Point a stamped ``node`` at ``abs_path`` in place (a reference or a cache that
        reads a file), keeping the artist's edits on it. False when ``node`` cannot be
        repathed: the inventory then removes it and brings the new version in."""
        return False

    def reload_input(self, node) -> bool:
        """Read a stamped ``node``'s file again from disk (TM4's Reload All References,
        TM5-154): a reference reloads, a cache refreshes. False when ``node`` reads nothing
        that can be reloaded. Declared as the ``reload`` capability."""
        raise NotImplementedError("%s cannot reload scene inputs" % self.name)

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

    def _save_selection(self, abs_path: str) -> str:
        raise NotImplementedError("%s cannot export the selection" % self.name)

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
