"""Rotating JSON-lines log files, one per kind of process (TM5-162).

TM4 wrote one plain log that every DCC shared and wiped at 500 KB. Here each kind of
process writes its own file in the user's Tik folder, beside the local cache
(``%LOCALAPPDATA%\\Tik\\logs`` on Windows, ``~/Library/Caches/Tik/logs`` on macOS,
``~/.cache/tik/logs`` elsewhere; ``TIK_LOG_DIR`` overrides it): ``hub.jsonl``,
``sidecar.jsonl`` and one per DCC (``maya.jsonl``, ``houdini.jsonl``...), so DCCs never
fight over one file. A file is rotated at 2 MB and five old ones are kept. Two processes
of one kind (two Maya sessions) share their file, told apart by ``session`` and ``pid``;
while the other one holds it open (Windows refuses the rename), rotation waits and is
tried again a minute later, and lines keep going to the current file.

Each line is one JSON object::

    {"time": "2026-10-16T17:22:05.120Z", "level": "INFO", "logger": "tik_manager5_hub",
     "message": "...", "process": "hub", "session": "3f9c1a7e20b4", "pid": 4120}

plus ``exception`` (the traceback) and any ``extra={"context": {...}}`` given. ``session``
is new for every process, so the lines of one run can be told from the next one's. The
time is this machine's clock, for reading only: these files are not the project's event
log (the data audit) and nothing is ordered by them.

Only Tik's own loggers (``tik_manager5``, ``tik_manager5_hub``, ``tik_bridge``) write
here, never the root logger, so a DCC's own logging is left alone. The level is the
user setting ``general.log_level``.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

__all__ = [
    "LOG_DIR_ENV",
    "LOGGERS",
    "SESSION_ID",
    "JsonLinesFormatter",
    "current_log_file",
    "install_excepthook",
    "log_dir",
    "log_file",
    "set_level",
    "start",
    "user_level",
    "shutdown",
    "current_level",
    "setup",
    "tail",
]

LOG_DIR_ENV = "TIK_LOG_DIR"
#: The loggers that write to the file; never the root logger.
LOGGERS = ("tik_manager5", "tik_manager5_hub", "tik_bridge")
#: This process's run, on every line.
SESSION_ID = uuid.uuid4().hex[:12]
MAX_BYTES = 2_000_000
BACKUPS = 5
#: Seconds before a rotation another process blocked is tried again.
ROTATE_RETRY = 60.0
_SAFE = re.compile(r"[^a-z0-9_-]")
_STATE: dict[str, Any] = {"handler": None, "process": "", "file": None}


def log_dir() -> Path:
    """The logs folder: beside the local cache, or ``TIK_LOG_DIR``."""
    override = os.environ.get(LOG_DIR_ENV)
    if override:
        return Path(override)
    from tik_manager5.cache.location import default_cache_dir

    return default_cache_dir().parent / "logs"


def log_file(process: str, directory: str | os.PathLike[str] | None = None) -> Path:
    """The file a kind of process writes: ``<logs>/<process>.jsonl``."""
    name = _SAFE.sub("_", str(process).strip().lower()) or "tik"
    folder = Path(directory) if directory is not None else log_dir()
    return folder / f"{name}.jsonl"


def _level(level: Any) -> int:
    if isinstance(level, int):
        return level
    return getattr(logging, str(level or "info").upper(), logging.INFO)


class JsonLinesFormatter(logging.Formatter):
    """One JSON object per line, with the process kind and session."""

    def __init__(self, process: str):
        super().__init__()
        self.process = process

    def format(self, record: logging.LogRecord) -> str:
        when = datetime.fromtimestamp(record.created, timezone.utc)
        out: dict[str, Any] = {
            "time": when.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "process": self.process,
            "session": SESSION_ID,
            "pid": record.process,
        }
        context = getattr(record, "context", None)
        if isinstance(context, dict):
            out["context"] = context
        if record.exc_info:
            out["exception"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str, ensure_ascii=False)


class _SharedRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """A rotating file that another process of the same kind may hold open.

    On Windows the rename fails while it does. The stock handler then drops the record,
    prints a traceback and tries again on every later record, so every line was lost.
    Here the file is moved aside first, before the old ones are shifted (so a refused
    rotation costs no old file); when that is refused, lines keep going to the current
    file and rotation is tried again after ``ROTATE_RETRY`` seconds. When shifting the
    old files is refused after the move, the moved file stays as ``<file>.rotating``
    and the next attempt finishes that rotation first, so its lines are never lost.
    Another process's ``.rotating`` is left alone unless it is older than
    ``ROTATE_RETRY`` (abandoned), so two processes never shift the old files twice.
    """

    _retry_at = 0.0
    _pending = False  # this process left "<file>.rotating" behind

    def shouldRollover(self, record: logging.LogRecord) -> bool:
        if time.monotonic() < self._retry_at:
            return False
        return bool(super().shouldRollover(record))

    def doRollover(self) -> None:
        if self.backupCount <= 0:
            super().doRollover()
            return
        if self.stream:
            self.stream.close()
            self.stream = None  # reopened by the next record
        moving = self.baseFilename + ".rotating"
        if os.path.exists(moving):
            # An earlier rotation stopped after moving the file aside: finish it (the
            # current file rotates at a later one) rather than overwrite its lines. Only
            # one this process left, or one abandoned (a crash, a back-off); a fresh one
            # is another process rotating right now and must not be shifted twice.
            if not self._pending and not self._abandoned(moving):
                self._retry_at = time.monotonic() + ROTATE_RETRY
                return
        else:
            try:
                os.replace(self.baseFilename, moving)
            except FileNotFoundError:
                return  # another process just rotated it
            except OSError:
                self._retry_at = time.monotonic() + ROTATE_RETRY
                return
        try:
            for i in range(self.backupCount - 1, 0, -1):
                source = self.rotation_filename(f"{self.baseFilename}.{i}")
                if os.path.exists(source):
                    os.replace(source, self.rotation_filename(f"{self.baseFilename}.{i + 1}"))
            first = self.rotation_filename(self.baseFilename + ".1")
            if os.path.exists(first):
                os.remove(first)
            self.rotate(moving, first)
        except OSError:
            # An old file is held open (a diagnostics bundle, an editor): ".rotating"
            # waits on disk and the next attempt finishes it.
            self._pending = True
            self._retry_at = time.monotonic() + ROTATE_RETRY
            return
        self._pending = False

    @staticmethod
    def _abandoned(path: str) -> bool:
        # Same machine, same file: its age says only whether anyone still works on it.
        try:
            return time.time() - os.path.getmtime(path) > ROTATE_RETRY
        except OSError:
            return False


def setup(
    process: str,
    level: Any = "info",
    *,
    directory: str | os.PathLike[str] | None = None,
    max_bytes: int = MAX_BYTES,
    backups: int = BACKUPS,
) -> Path | None:
    """Send Tik's loggers to ``<logs>/<process>.jsonl`` at ``level``. Calling it again
    replaces the earlier file handler. Returns the file, or None when the folder cannot
    be written (logging must never stop the hub or a DCC)."""
    target = log_file(process, directory)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        handler = _SharedRotatingFileHandler(
            target, maxBytes=max_bytes, backupCount=backups, encoding="utf-8", delay=True
        )
    except OSError:
        return None
    handler.setFormatter(JsonLinesFormatter(process))
    shutdown()
    for name in LOGGERS:
        logger = logging.getLogger(name)
        logger.addHandler(handler)
    _STATE.update(handler=handler, process=process, file=target)
    set_level(level)
    logging.getLogger("tik_manager5").info(
        "%s started (session %s)", process, SESSION_ID, extra={"context": _start_context()}
    )
    return target


def _start_context() -> dict[str, Any]:
    from tik_manager5 import __version__

    return {"engine": __version__, "python": sys.version.split()[0], "platform": sys.platform}


def set_level(level: Any) -> None:
    """The level of Tik's loggers and of the file (the ``general.log_level`` setting)."""
    value = _level(level)
    handler = _STATE.get("handler")
    if handler is not None:
        handler.setLevel(value)
    for name in LOGGERS:
        logging.getLogger(name).setLevel(value)


def shutdown() -> None:
    """Remove the file handler ``setup`` added (tests, a process changing its kind)."""
    handler = _STATE.get("handler")
    if handler is None:
        return
    for name in LOGGERS:
        logger = logging.getLogger(name)
        logger.removeHandler(handler)
        logger.setLevel(logging.NOTSET)
    handler.close()
    _STATE.update(handler=None, process="", file=None)


def user_level() -> str:
    """The ``general.log_level`` user setting; ``info`` when it cannot be read."""
    try:
        from tik_manager5.engine.settings import UserSettings

        return str(UserSettings.load().get("general", "log_level", "info") or "info")
    except Exception:  # noqa: BLE001 - logging must never stop a process
        return "info"


def start(process: str) -> Path | None:
    """``setup`` at the user's level, and the crash handler: what each process calls once."""
    found = setup(process, user_level())
    install_excepthook(process)
    return found


def current_log_file() -> Path | None:
    """The file this process writes, when ``setup`` ran."""
    return _STATE.get("file")


def current_level() -> str:
    return logging.getLevelName(logging.getLogger("tik_manager5").getEffectiveLevel()).lower()


def tail(path: str | os.PathLike[str] | None, lines: int = 40) -> list[str]:
    """The last ``lines`` lines of a log file; [] when it cannot be read."""
    if not path:
        return []
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - max(4096, lines * 600)))
            data = handle.read().decode("utf-8", "replace")
    except OSError:
        return []
    rows = data.splitlines()
    if size > len(data.encode("utf-8", "replace")) and rows:
        rows = rows[1:]  # the first line was cut
    return rows[-lines:] if lines > 0 else []


def install_excepthook(process: str) -> None:
    """Write an uncaught exception to the log before Python reports it as usual."""
    previous = sys.excepthook
    if getattr(previous, "_tik_log", False):
        return

    def hook(kind, value, traceback):  # noqa: ANN001 - sys.excepthook's signature
        if not issubclass(kind, KeyboardInterrupt):
            logging.getLogger("tik_manager5").critical(
                "uncaught exception in %s", process, exc_info=(kind, value, traceback)
            )
        previous(kind, value, traceback)

    hook._tik_log = True  # type: ignore[attr-defined]
    sys.excepthook = hook
