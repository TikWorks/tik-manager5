"""Shape Author (``tik.tools.shape_author``), as the scene handler an ingest runs against.

Shape Author is a tool inside Maya, not a DCC the hub drives: its working file is a work of
the tool (``tik_manager5.core.dccs.TOOL_SPECS``). What it ingests is a rig publish's Shape
Joints piece (in the rig's Rig Extras), which it poses and sculpts on. Its own store
(``tik_bridge.trigger3_setup.shape_author``) runs the ingest from its rig-joints entries;
the ingestor hands the piece to :meth:`ShapeAuthorHandler.take_joints`, which keeps it as
the input the working file reads, for the window to load by its reference.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

import os
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from tik_bridge.handlers.base import DccHandler

__all__ = ["JOINTS_NODE", "ShapeAuthorHandler"]

#: The input a working file has from a rig: the joints it poses on (one at a time).
JOINTS_NODE = "shape_joints"


class ShapeAuthorHandler(DccHandler):
    """The open Shape Author document: the working file ``working`` (``""`` for one not
    saved yet). ``take`` (optional) loads the joints file a rig publish's piece is, for a
    caller that has no window of its own to do it."""

    name = "shape_author"
    #: Binary first (what Shape Author writes); text, from before, still read.
    formats = [".usdc", ".usda"]
    CAPABILITIES = frozenset({"ingest"})

    def __init__(self, working: str = "", take: Optional[Callable[[str], Any]] = None):
        self.working = working or ""
        self._take = take
        #: ``{node: (publish version id, number)}``: what came in during this handler's use.
        self.stamps: Dict[str, Tuple[str, int]] = {}
        self.info: Dict[str, dict] = {}
        #: The joints file the last ingest took, or ``""``.
        self.taken = ""

    def current_scene(self) -> Optional[str]:
        return os.path.normpath(self.working) if self.working else None

    def is_modified(self) -> bool:
        return False

    def take_joints(self, path: str, publish_version_id: str, number: int) -> str:
        """Pose on the joints file at ``path`` (a rig publish's Shape Joints piece), and
        stamp it as the working file's joints input."""
        if not str(path).lower().endswith(tuple(self.formats)) or not os.path.isfile(path):
            raise ValueError("Shape Author poses on a Joints file (.usdc or .usda), not %s" % path)
        if self._take is not None:
            self._take(path)
        self.taken = str(path)
        self.write_input_stamp(JOINTS_NODE, publish_version_id, number)
        return JOINTS_NODE

    # -- inputs ----------------------------------------------------------------------------

    def iter_input_stamps(self) -> Iterator[Tuple[str, int, str]]:
        for node, (publish_version_id, number) in self.stamps.items():
            yield publish_version_id, number, node

    def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
        self.stamps[str(node)] = (str(publish_version_id), int(number))

    def write_ingest_info(self, node, info) -> None:
        self.info[str(node)] = dict(info)

    def ingest_info(self, node) -> dict:
        return dict(self.info.get(str(node)) or {})

    def read_input_paths(self) -> List[str]:
        return [self.taken] if self.taken else []
