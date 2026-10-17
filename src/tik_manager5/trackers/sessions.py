"""One signed-in adapter per server and login, reused across calls (TM5-146).

TM4 logged in to Kitsu again for every call. A sidecar (or any long-lived process) asks
``open_tracker(..., reuse=True)``: the adapter, its token and the statuses it has read are
kept for ``TTL`` seconds, keyed by (tracker, server, login, kind of login). Any call that
the tracker refuses (``TrackerAuthError``) drops the entry, so the next call signs in
afresh; signing in or out drops it too.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from tik_manager5.trackers.credentials import normalize_url
from tik_manager5.trackers.port import TrackerAuthError

__all__ = ["SESSIONS", "SessionCache"]

#: How long a signed-in adapter is reused (seconds).
TTL = 15 * 60.0

Key = tuple[str, str, str, str]


class _Reused:
    """The cached adapter, dropping itself from the cache when the tracker refuses it."""

    def __init__(self, port: Any, drop: Callable[[], None]):
        self._port = port
        self._drop = drop

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._port, name)
        if not callable(value):
            return value

        def call(*args: Any, **kwargs: Any) -> Any:
            try:
                return value(*args, **kwargs)
            except TrackerAuthError:
                self._drop()
                raise

        return call

    def __setattr__(self, name: str, value: Any) -> None:
        if name.startswith("_"):
            object.__setattr__(self, name, value)
        else:
            setattr(self._port, name, value)


class SessionCache:
    def __init__(self, ttl: float = TTL, clock: Callable[[], float] = time.monotonic):
        self.ttl = ttl
        self.clock = clock
        self._lock = threading.Lock()
        self._entries: dict[Key, tuple[Any, float]] = {}

    def get(self, key: Key) -> Any | None:
        with self._lock:
            found = self._entries.get(key)
            if found is None:
                return None
            port, until = found
            if self.clock() >= until:
                del self._entries[key]
                return None
            return port

    def put(self, key: Key, port: Any) -> Any:
        reused = _Reused(port, lambda: self._forget(key))
        with self._lock:
            self._entries[key] = (reused, self.clock() + self.ttl)
        return reused

    def _forget(self, key: Key) -> None:
        with self._lock:
            self._entries.pop(key, None)

    def drop(self, tracker: str, url: str) -> None:
        """Forget every adapter for a server (a sign-in or sign-out there)."""
        server = normalize_url(url)
        with self._lock:
            for key in [k for k in self._entries if k[0] == tracker and k[1] == server]:
                del self._entries[key]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)


#: The process's cache (the sidecar's).
SESSIONS = SessionCache()
