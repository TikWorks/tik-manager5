"""Time the hub coming up, as an artist sees it: a real hub process, started again and
again, each step measured from the moment the operating system created the process.

    python hub/tools/bench_startup.py PROJECT_ROOT [--runs 5] [--cold] [--python EXE]

Each run starts ``hub/run_hub.py PROJECT_ROOT`` (with your own hub settings, so it opens
where you left it), waits until the project is open and nothing is loading, and quits.
``--cold`` gives every run an empty cache folder, as on a machine that never opened the
project. ``--profile FILE`` profiles the last run (``python -m pstats FILE``; a profiled
run is slower, so its times are left out of the medians). ``--python`` runs the hub with
another Python (the installed hub's ``pythonw``, mayapy...). Prints the median time of
each step (see ``startup_clock``).
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUN_HUB = HERE.parent / "run_hub.py"
STEPS = ("python", "imports", "qt", "window", "painted", "tree", "versions", "idle")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root", nargs="?", default="", help="project (default: the last one)")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--cold", action="store_true", help="an empty cache every run")
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--profile", metavar="FILE", help="also profile the last run's UI thread")
    args = parser.parse_args(argv)

    scratch = Path(tempfile.mkdtemp(prefix="bench-startup-"))
    log = scratch / "timing.jsonl"
    totals: list[float] = []
    for run in range(args.runs):
        env = dict(os.environ, TIK_HUB_TIMING=str(log), TIK_HUB_TIMING_EXIT="1")
        if args.profile and run == args.runs - 1:
            env["TIK_HUB_PROFILE"] = os.path.abspath(args.profile)
        if args.cold:
            env["TIK_CACHE_DIR"] = str(scratch / f"cache-{run}")
        command = [args.python, str(RUN_HUB)] + ([args.root] if args.root else [])
        started = time.perf_counter()
        subprocess.run(command, env=env, timeout=args.timeout, check=False)
        totals.append(time.perf_counter() - started)
    entries = []
    if log.is_file():
        entries = [json.loads(line) for line in log.read_text("utf-8").splitlines() if line]
    if not entries:
        print("no timings were written: did the hub start?", file=sys.stderr)
        return 1
    if args.profile and len(entries) > 1:
        entries = entries[:-1]
    if not all(e.get("process_known") for e in entries):
        print("(process start unknown on this OS: times count from the hub's first line)")
    print(f"{len(entries)} runs{' (cold cache)' if args.cold else ''}: {args.root or 'last'}")
    print(f"{'step':10} {'median':>8} {'min':>8} {'max':>8}   step's own share")
    last = 0.0
    for step in STEPS:
        values = [e["marks"][step] for e in entries if step in e["marks"]]
        if not values:
            continue
        median = statistics.median(values)
        print(
            f"{step:10} {median * 1000:6.0f}ms {min(values) * 1000:6.0f}ms "
            f"{max(values) * 1000:6.0f}ms   +{(median - last) * 1000:.0f} ms"
        )
        last = median
    print(f"process to exit (incl. quitting): {statistics.median(totals) * 1000:.0f} ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
