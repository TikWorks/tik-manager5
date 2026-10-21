"""Measure the hub on a big project: how long each step blocks the window, and how many
file system calls it makes.

    python hub/tools/bench_hub.py ROOT WORK_ID [--latency-ms 0] [--show]

``WORK_ID`` is the heavy work (``stress_project.py`` prints it). ``--latency-ms`` adds that
much delay to every file system call under ROOT, to act like a NAS from a fast local
disk; leave it at 0 on a real share. ``--show`` opens a real window instead of offscreen.

For each step it prints the time the UI thread was blocked (what the user feels as a
hiccup), the time until the step's result was on screen, and the file calls made.
"""

from __future__ import annotations

import argparse
import builtins
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
for path in (REPO / "src", REPO / "hub"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


class SlowDisk:
    """Counts (and delays) file system calls on paths under ``root``."""

    def __init__(self, root: str, latency: float):
        self.root = os.path.normcase(os.path.abspath(root))
        self.latency = latency
        self.calls = 0
        self.lock = threading.Lock()

    def _hit(self, path) -> None:
        try:
            text = os.fspath(path)
        except TypeError:
            return
        if isinstance(text, bytes):
            text = text.decode(errors="replace")
        if os.path.normcase(os.path.abspath(text)).startswith(self.root):
            with self.lock:
                self.calls += 1
            if self.latency:
                time.sleep(self.latency)

    def install(self) -> None:
        for module, name in (
            (os, "stat"),
            (os, "lstat"),
            (os, "listdir"),
            (os, "scandir"),
            (builtins, "open"),
        ):
            real = getattr(module, name)

            def wrapper(path=".", *args, _real=real, **kwargs):
                if not isinstance(path, int):
                    self._hit(path)
                return _real(path, *args, **kwargs)

            setattr(module, name, wrapper)
        import io

        io.open = builtins.open


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root")
    parser.add_argument("work_id")
    parser.add_argument("--latency-ms", type=float, default=0.0)
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args(argv)
    if not args.show:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    disk = SlowDisk(args.root, args.latency_ms / 1000.0)
    disk.install()

    from PySide6.QtCore import QElapsedTimer, QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication

    from tik_manager5_hub import theme
    from tik_manager5_hub.api import local_api
    from tik_manager5_hub.main_window import MainWindow
    from tik_manager5_hub.settings import HubSettings
    from tik_manager5_hub.views.works_panel import WorksPanel

    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    theme.apply_theme(app, "dark")
    # Local, as the real hub's settings are (%APPDATA%): saving them next to a project on a
    # NAS would add its writes to the UI thread's time.
    settings = HubSettings.load(Path(tempfile.mkdtemp(prefix="bench-hub-")) / "hub.json")

    # The longest stretch the UI thread went without processing events.
    stalls = {"max": 0.0, "last": time.perf_counter()}

    def tick():
        now = time.perf_counter()
        stalls["max"] = max(stalls["max"], now - stalls["last"])
        stalls["last"] = now

    ticker = QTimer()
    ticker.timeout.connect(tick)
    ticker.start(5)

    def settle(ms: int = 50, until=None, limit: float = 120.0):
        """Run the event loop until ``until()`` holds (and the loop is idle for ``ms``)."""
        start = time.perf_counter()
        while True:
            loop = QEventLoop()
            QTimer.singleShot(ms, loop.quit)
            loop.exec()
            if (until is None or until()) and not window.background.busy():
                return
            if time.perf_counter() - start > limit:
                print("  (timed out)")
                return

    api = local_api()
    api.hello()
    window = MainWindow(api, settings, live_updates=False)
    window.resize(1440, 880)
    window.show()
    rows: list[tuple[str, float, float, int]] = []

    def step(name: str, action, until=None):
        settle(20)
        calls = disk.calls
        stalls["max"], stalls["last"] = 0.0, time.perf_counter()
        timer = QElapsedTimer()
        timer.start()
        t0 = time.perf_counter()
        action()
        blocked = time.perf_counter() - t0
        settle(30, until)
        done = timer.elapsed() / 1000.0
        rows.append((name, max(blocked, stalls["max"]), done, disk.calls - calls))

    work = {"id": args.work_id}
    step("open project", lambda: window.open_project(args.root), lambda: bool(window.nodes))
    work = next(n for n in window.nodes if n["id"] == args.work_id)
    category = work["parent_id"]
    count = lambda: window.works_panel.versions.count()  # noqa: E731
    step("show category", lambda: window.reveal(category), lambda: count() >= 0)
    step(
        "select heavy work",
        lambda: window.reveal(category, args.work_id),
        lambda: count() > 0 and window.works_panel.selected_version() is not None,
    )
    print(f"  versions listed: {count()}")
    versions = window.works_panel.versions

    def scroll():
        bar = versions.verticalScrollBar()
        for value in range(0, bar.maximum() + 1, max(1, bar.maximum() // 40)):
            bar.setValue(value)
            app.processEvents()

    step("scroll to the bottom", scroll)

    def pick_old():
        versions.setCurrentRow(versions.count() - 1)

    step("select the oldest version", pick_old)
    step("publish tab", lambda: window.works_panel.set_tab(WorksPanel.PUBLISH, True))
    step("works tab", lambda: window.works_panel.set_tab(WorksPanel.WORKS, True))
    step("refresh", window.refresh)

    print(f"\n{'step':28} {'UI blocked':>11} {'done':>9} {'file calls':>11}")
    for name, blocked, done, calls in rows:
        print(f"{name:28} {blocked * 1000:9.0f}ms {done * 1000:7.0f}ms {calls:11d}")
    window.background.shutdown()
    api.close_project()
    return 0


if __name__ == "__main__":
    sys.exit(main())
