"""``SceneHandler``: the one protocol the engine needs from a DCC.

The engine's save flow (``tik_manager5.engine.work_versions``) calls exactly these members.
The plugin API's ``tik_manager5.plugins.dcc.DccHandler`` extends this protocol with the
rest of the scene surface (open, frame ranges, fps, previews), and the bridge's
``tik_bridge.handlers.base.DccHandler`` implements both, so one handler object
serves the engine, the validators and the extractors.

Names are the plugin API's: ``name``, ``formats``, ``version()``. Paths go in
as ``str`` or ``os.PathLike`` and come back as ``str``.

It lives in ``tik_manager5.core`` because the plugin package and the bridge import it
inside DCCs: Python 3.9 syntax at runtime, standard library only.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Protocol, runtime_checkable

__all__ = ["SceneHandler"]


@runtime_checkable
class SceneHandler(Protocol):
    """The DCC side of a save.

    ``name`` is the DCC id (``"maya"``), matched case-insensitively against
    ``work.body.dcc`` and plugins' ``dcc``. ``formats`` lists the scene
    extensions it saves, preferred first (``[".mb", ".ma"]``).
    """

    name: str
    formats: Sequence[str]

    def version(self) -> str:
        """The DCC's version string, recorded on every work version."""
        ...

    def save_as(self, path: str | os.PathLike[str]) -> str:
        """Save the open scene to ``path``; return the path actually written."""
        ...

    def save(self, path: str | os.PathLike[str] | None = None) -> None:
        """Save the open scene over ``path`` (the open scene's own path when omitted)."""
        ...

    def thumbnail(self, path: str | os.PathLike[str], width: int, height: int) -> str | None:
        """Write a JPEG thumbnail to ``path``; return it, or None when not possible."""
        ...

    def read_input_stamps(self) -> list[str]:
        """Publish version ids the open scene loaded or referenced."""
        ...

    # Optional: ``save_selection(path) -> str`` saves only the selection as a scene of its
    # own (Export Selection as Work), ``can_save_selection`` says whether it works here and
    # ``selection_count()`` how many things are selected (None when unknown).
