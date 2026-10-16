"""A short-lived advisory lock file with stale-lock expiry.

Used only around tiny critical sections: a pointer's read-compare-replace and
an actor's event append. It is created with ``O_CREAT|O_EXCL`` and removed on
release.

Staleness is judged without comparing clocks between machines: a waiter
breaks the lock only after it has watched the *same* lock content for
``stale_after`` seconds of its own monotonic clock. A holder that crashed
leaves such a lock behind; a live holder finishes in milliseconds.

Breaking is a rename to a unique name, so of several waiters that decide the
lock is stale only one wins. There is one accepted hole: if the holder
releases and a new holder takes the lock between a waiter's last read and its
rename, the waiter removes a fresh lock and two writers can overlap once. That
needs a holder stalled for ``stale_after`` seconds first, and everything these
locks protect is either recomputable (pointers) or re-checked (event seq).
"""

from __future__ import annotations

import os
import random
import secrets
import socket
import time
from pathlib import Path
from types import TracebackType

from tik_manager5.core import canonical
from tik_manager5.core.errors import StoreBusy
from tik_manager5.store.fs import atomic

__all__ = ["FileLock"]

_O_BINARY = getattr(os, "O_BINARY", 0)


class FileLock:
    def __init__(
        self,
        path: Path,
        *,
        stale_after: float = 10.0,
        timeout: float | None = None,
    ):
        self.path = path
        self.stale_after = stale_after
        self.timeout = stale_after + 5.0 if timeout is None else timeout
        self._content: bytes | None = None

    def acquire(self) -> None:
        token = secrets.token_hex(8)
        content = canonical.dumps(
            {"token": token, "host": socket.gethostname(), "pid": os.getpid()}
        )
        start = time.monotonic()
        seen: bytes | None = None
        seen_since = start
        attempt = 0
        while True:
            try:
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o644)
            except FileExistsError:
                pass
            except PermissionError:
                # Windows answers access denied, not "exists", while a released lock
                # file is still pending deletion (another process has it open). Wait.
                if os.name != "nt":
                    raise
            else:
                try:
                    os.write(fd, content)
                finally:
                    os.close(fd)
                self._content = content
                return

            # Checked on every pass: on an SMB share a lock file can stay pending
            # deletion for good (create denied, read failing), and every path below
            # must still end at the timeout.
            if time.monotonic() - start >= self.timeout:
                raise StoreBusy(f"lock {self.path} is held by someone else")
            try:
                current = atomic.read_bytes_shared(self.path)
            except FileNotFoundError:
                continue  # released between our create and read: try again at once
            except OSError:
                current = seen  # transiently unreadable: count it as unchanged
            now = time.monotonic()
            if current != seen:
                seen, seen_since = current, now
            elif now - seen_since >= self.stale_after:
                self._break()
                # A break that could not rename the file must not be retried at once:
                # watch it for another ``stale_after`` first.
                seen, seen_since = None, now
                continue
            time.sleep(min(0.05, 0.001 * (2**attempt)) * (0.5 + random.random() / 2))
            attempt += 1

    def _break(self) -> None:
        tomb = self.path.with_name(f".{self.path.name}.{secrets.token_hex(6)}.stale")
        try:
            os.rename(self.path, tomb)
        except OSError:
            return  # someone else broke or released it first
        try:
            os.unlink(tomb)
        except OSError:
            pass

    def release(self) -> None:
        content, self._content = self._content, None
        if content is None:
            return
        try:
            current = atomic.read_bytes_shared(self.path)
        except FileNotFoundError:
            return  # broken as stale by a waiter
        if current != content:
            return  # not ours any more
        try:
            atomic.retry_busy(lambda: os.unlink(self.path), what=f"releasing {self.path}")
        except FileNotFoundError:
            pass

    def __enter__(self) -> FileLock:
        self.acquire()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.release()
