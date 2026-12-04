"""How long the hub takes to come up, step by step, measured from the moment the operating
system started its process (so the Python start and the imports count too).

Off unless ``TIK_HUB_TIMING`` is set: ``1`` prints the steps to stderr, any other value
is a file the steps are appended to as one JSON line per start (what
``hub/tools/bench_startup.py`` reads). ``TIK_HUB_TIMING_EXIT=1`` also quits the hub once
the project is open and nothing is left to load, so a benchmark can start it many times.
``TIK_HUB_PROFILE=FILE`` profiles the UI thread (cProfile) from the hub's first line until
then and saves the statistics to FILE (read them with ``python -m pstats FILE``).

Steps: ``python`` (the interpreter is up and runs the hub's first line), ``imports``
(PySide6, the engine and the hub's modules), ``qt`` (the QApplication and theme),
``window`` (the main window is built), ``painted`` (the first frame is on screen),
``tree`` (the project's tree is shown), ``works`` (the remembered selection's works are
listed), ``idle`` (nothing left loading).
"""

from __future__ import annotations

import json
import os
import sys
import time

__all__ = ["enabled", "mark", "marks", "process_age", "report"]

_marks: list[tuple[str, float]] = []
_reported = False


def enabled() -> bool:
    return bool(os.environ.get("TIK_HUB_TIMING"))


def process_age() -> float | None:
    """Seconds since the operating system created this process, or None if unknown."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            kernel = ctypes.WinDLL("kernel32")  # its own: no other code's prototypes change
            # The pseudo-handle is -1: without a HANDLE restype it is cut to 32 bits and
            # GetProcessTimes refuses it.
            kernel.GetCurrentProcess.restype = wintypes.HANDLE
            kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [
                ctypes.POINTER(wintypes.FILETIME)
            ] * 4
            kernel.GetSystemTimePreciseAsFileTime.argtypes = [ctypes.POINTER(wintypes.FILETIME)]
            created, exited, kernel_t, user_t = (wintypes.FILETIME() for _ in range(4))
            if not kernel.GetProcessTimes(
                kernel.GetCurrentProcess(),
                ctypes.byref(created),
                ctypes.byref(exited),
                ctypes.byref(kernel_t),
                ctypes.byref(user_t),
            ):
                return None
            now = wintypes.FILETIME()
            kernel.GetSystemTimePreciseAsFileTime(ctypes.byref(now))

            def ticks(ft):
                return (ft.dwHighDateTime << 32) | ft.dwLowDateTime

            return (ticks(now) - ticks(created)) / 1e7
        if sys.platform.startswith("linux"):
            with open("/proc/self/stat", encoding="ascii") as handle:
                started = int(handle.read().rsplit(")", 1)[1].split()[19])
            with open("/proc/uptime", encoding="ascii") as handle:
                uptime = float(handle.read().split()[0])
            return uptime - started / os.sysconf("SC_CLK_TCK")
    except Exception:  # noqa: BLE001 - a measurement must never stop the hub
        return None
    return None


# The clock: seconds since the process started, read once here and then counted on.
_AGE = process_age() if enabled() else None
_ZERO = time.perf_counter() - (_AGE or 0.0)


_profiler = None
if enabled() and os.environ.get("TIK_HUB_PROFILE"):
    import cProfile

    _profiler = cProfile.Profile()
    _profiler.enable()


def mark(name: str) -> None:
    """Note that ``name`` is done now (only the first time, and only when timing)."""
    if _AGE is None and not enabled():
        return
    if any(n == name for n, _t in _marks):
        return
    _marks.append((name, time.perf_counter() - _ZERO))


def marks() -> list[tuple[str, float]]:
    return list(_marks)


def report(**extra) -> None:
    """Write the steps once (to stderr or to the ``TIK_HUB_TIMING`` file)."""
    global _reported
    if _reported or not enabled():
        return
    _reported = True
    if _profiler is not None:
        _profiler.disable()
        try:
            _profiler.dump_stats(os.environ["TIK_HUB_PROFILE"])
        except OSError:
            pass
    target = os.environ.get("TIK_HUB_TIMING", "")
    entry = {"process_known": _AGE is not None, "marks": dict(_marks), **extra}
    if target == "1":
        last = 0.0
        for name, at in _marks:
            print(
                f"tik-hub start: {name:8} {at * 1000:7.0f} ms (+{(at - last) * 1000:.0f})",
                file=sys.stderr,
            )
            last = at
        return
    try:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
    except OSError:
        pass
