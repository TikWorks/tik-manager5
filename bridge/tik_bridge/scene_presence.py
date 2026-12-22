"""Who has this open, kept current while a hub follows this DCC (TM5-187).

The hub reads ``dcc.state`` after every open, save and new scene, and that read already
works out which work version is open. ``ScenePresence`` keeps that answer and writes the
presence note from its own thread: at once when the scene is another one, then one
heartbeat every ``Session.heartbeat_interval`` seconds. It never asks the DCC anything and
never runs on its main thread, so a busy DCC (a long publish) stays marked and a slow
share never holds the artist up.

A note is held only while a hub follows the DCC (a ``dcc.wait``): without one nobody reads
where the scene is. The note also goes when the DCC stops.

ZBrush runs Python only while a button does, so its host never starts the thread: there
the actions write the note and nothing refreshes it.

Python 3.9 syntax.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, List, NamedTuple, Optional

__all__ = ["ScenePresence"]

LOG = logging.getLogger(__name__)

#: How often a held note checks that the hub is still there, in seconds (no share access).
CHECK_S = 5.0
#: The most a closing DCC waits for a write already on its way to a share that hangs.
STOP_S = 2.0


class _Seen(NamedTuple):
    """The last ``dcc.state`` read: the scene, and where it is in the project asked about."""

    handle: str
    scene: str
    session: Any
    context: Any


class ScenePresence:
    """The presence note of one DCC's open scene.

    ``sessions()`` lists the DCC's sessions, one per project the hub opened;
    ``hub_attached()`` says whether a hub follows the DCC. One scene is open, so at most
    one session holds a note.
    """

    def __init__(
        self,
        sessions: Callable[[], List[Any]],
        hub_attached: Callable[[], bool],
        clock: Callable[[], float] = time.monotonic,
    ):
        self._sessions = sessions
        self._hub_attached = hub_attached
        self._clock = clock
        self._turn = threading.Lock()
        self._wake = threading.Event()
        self._seen = None  # type: Optional[_Seen]
        #: What was seen is still to be applied.
        self._fresh = False
        self._over = False
        self.thread = None  # type: Optional[threading.Thread]

    # -- told by the host: nothing here touches the share ----------------------------------

    def saw(self, handle: str, scene: str, session: Any, context: Any) -> None:
        """``dcc.state`` was read for the project ``handle``: ``context`` is the open
        scene's ``SessionContext`` there, or None."""
        seen = self._seen
        if (
            context is None
            and seen is not None
            and seen.context is not None
            and seen.scene == scene
            and seen.handle != handle
        ):
            return  # the hub shows another project; the scene it knew is still open
        self._seen = _Seen(handle, scene, session, context)
        self._fresh = True
        self._wake.set()

    def wake(self) -> None:
        """A hub started to follow the DCC or left, or an action wrote a note."""
        self._wake.set()

    # -- the thread ------------------------------------------------------------------------

    def start(self) -> None:
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, name="tik-presence", daemon=True)
            self.thread.start()

    def _run(self) -> None:
        while not self._over:
            try:
                left = self.step()
            except Exception:  # presence is advisory; it never breaks the DCC
                LOG.debug("presence failed", exc_info=True)
                left = CHECK_S
            self._wake.wait(left)
            self._wake.clear()

    def step(self) -> Optional[float]:
        """Do what is due now. Returns the seconds until the next turn, None to sleep until
        woken."""
        with self._turn:
            if self._over:
                return None
            if not self._hub_attached():
                self._clear()
                self._fresh = self._seen is not None  # marked again when a hub follows
                return None
            follow, self._fresh = self._fresh, False
            seen = self._seen
            sessions = self._sessions()
            if follow and seen is not None:
                for session in sessions:
                    if session is not seen.session:
                        session.close()
                if seen.session is not None:
                    seen.session.follow(seen.context)
            left = []
            for session in sessions:
                # An open scene that could not be marked (the share was away) is tried again.
                unmarked = session.presence_work is None
                if unmarked and (
                    seen is None or session is not seen.session or seen.context is None
                ):
                    continue
                due = session.presence_at + session.heartbeat_interval
                if self._clock() >= due:
                    if unmarked:
                        session.follow(seen.context)
                    else:
                        session.heartbeat()
                    due = session.presence_at + session.heartbeat_interval
                left.append(due - self._clock())
            return max(0.0, min(left + [CHECK_S])) if left else None

    def _clear(self) -> None:
        for session in self._sessions():
            session.close()

    def stop(self) -> None:
        """The DCC stops: clear the note, and never write one again. A share that hangs
        holds this up for ``STOP_S`` seconds at most (the note then goes stale)."""
        self._over = True
        self._wake.set()
        if self._turn.acquire(timeout=STOP_S):
            try:
                self._clear()
            finally:
                self._turn.release()
