"""Smoke-test an installed Tik Manager 5 (standard library only; any Python 3.9+ runs it).

    python packaging/smoke.py --home INSTALL_DIR [--work DIR]
        [--transcript FILE] [--summary FILE] [--skip-hub]

``INSTALL_DIR`` is the folder an installer filled (it holds ``python/``, ``src/``,
``bridge/`` and ``bin/``). Every step goes through the installed files only:

1. ``tik --version`` prints the version in ``INSTALL_DIR/VERSION``;
2. ``tik init``, ``tik create subproject``, ``tik create task``;
3. a first save and a publish through the DCC bridge (the standalone handler, as a DCC
   panel would do it), then ``tik verify`` and ``tik info``;
4. ``tik sidecar`` starts and answers ``engine.ping``;
5. the hub's ``--smoke`` on the bundled Python opens the project and builds its window
   off screen (PySide6 included);
6. ``tik dcc list`` (and ``--json``).

Each command and its output go to ``--transcript``; a Markdown table to ``--summary``
(``$GITHUB_STEP_SUMMARY`` in CI). Exits 1 when a step fails.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

FIRST_SAVE = """
import sys
sys.path.insert(0, sys.argv[2])
from tik_bridge.handlers.standalone import StandaloneHandler
from tik_bridge.session import Session, open_engine

engine = open_engine(sys.argv[1], user="smoke")
session = Session(
    engine, StandaloneHandler(formats=[".txt"], launch=False), launcher=lambda a, e: None
)
categories = session.categories()
assert categories, "no categories"
saved = session.new_work(categories[0].category_id, "main", "first save")
assert saved.ok, saved.message
print(categories[0].label, "->", saved.message)
again = session.increment_version("second save")
assert again.ok, again.message
print(again.message)
published = session.publish("first publish")
assert published.ok, published.message
print(published.message)
"""

PING = """
import sys
from tik_manager5.sidecar.client import SidecarClient
client = SidecarClient.from_discovery(sys.argv[1], timeout=20)
print("engine.ping ->", client.call("engine.ping"))
hello = client.call("engine.hello")
print("engine.hello ->", hello.get("engine_version"), "on Python", hello.get("python_version"))
if len(sys.argv) > 2:
    client.call("engine.shutdown")
    print("engine.shutdown sent")
"""


#: Seconds the sidecar has to print its ready line.
SIDECAR_START_TIMEOUT = 60


class Smoke:
    def __init__(self, home: Path, transcript: Path | None):
        self.home = home
        self.windows = os.name == "nt"
        self.tik = home / "bin" / ("tik.cmd" if self.windows else "tik")
        self.python = home / "python" / ("python.exe" if self.windows else "bin/python3")
        self.results: list[tuple[str, bool, str]] = []
        self.log = open(transcript, "w", encoding="utf-8") if transcript else None
        self.env = {k: v for k, v in os.environ.items() if k not in ("TIK_PYTHON", "PYTHONPATH")}

    def isolate(self, profile: Path) -> None:
        """Run every command with an empty profile of its own: the user settings, cache and
        studio of the machine running the test (a real studio in guardrails mode refuses to
        act as the smoke test's person) must never decide the result."""
        profile.mkdir(parents=True, exist_ok=True)
        for name in (
            "APPDATA",
            "LOCALAPPDATA",
            "XDG_CONFIG_HOME",
            "XDG_CACHE_HOME",
            "XDG_DATA_HOME",
        ):
            folder = profile / name.lower()
            folder.mkdir(exist_ok=True)
            self.env[name] = str(folder)
        self.env["TIK_USER_SETTINGS"] = str(profile / "settings.json")
        self.env["TIK_CACHE_DIR"] = str(profile / "cache")

    def write(self, text: str) -> None:
        print(text, flush=True)
        if self.log:
            self.log.write(text + "\n")
            self.log.flush()

    def run(self, title: str, args: list[str], expect: str | None = None, timeout: float = 180):
        self.write(f"$ {' '.join(_quote(a) for a in args)}")
        try:
            done = subprocess.run(
                args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=self.env,
            )
            out = (done.stdout or "") + (done.stderr or "")
            ok = done.returncode == 0 and (expect is None or expect in out)
            detail = f"exit {done.returncode}"
        except (OSError, subprocess.SubprocessError) as exc:
            out, ok, detail = str(exc), False, type(exc).__name__
        self.write(out.rstrip())
        self.write(f"[{'ok' if ok else 'FAILED'}] {title} ({detail})\n")
        first = next((line for line in out.splitlines() if line.strip()), "")
        self.results.append((title, ok, first[:120]))
        return ok, out

    def tik_cmd(self, *args: str) -> list[str]:
        return [str(self.tik), *args]


def _quote(arg: str) -> str:
    return f'"{arg}"' if " " in arg else arg


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--work", type=Path, help="scratch folder (default: a temp folder)")
    parser.add_argument("--transcript", type=Path)
    parser.add_argument("--summary", type=Path)
    parser.add_argument("--skip-hub", action="store_true")
    args = parser.parse_args(argv)

    home = args.home.resolve()
    smoke = Smoke(home, args.transcript)
    work = (args.work or Path(tempfile.mkdtemp(prefix="tik-smoke-"))).resolve()
    work.mkdir(parents=True, exist_ok=True)
    smoke.isolate(work / "profile")
    project = work / "SmokeShow"
    run_dir = work / "run"
    hub = [str(smoke.python), "-E", "-s", str(home / "hub" / "run_hub.py")]
    version = (home / "VERSION").read_text().strip() if (home / "VERSION").is_file() else ""
    smoke.write(f"Tik Manager 5 smoke test of {home} (version {version or '?'})\n")

    smoke.run("tik --version", smoke.tik_cmd("--version"), expect=f"tik {version}")
    smoke.run("tik init", smoke.tik_cmd("init", str(project), "--name", "Smoke Show"))
    smoke.run(
        "tik create subproject",
        smoke.tik_cmd("create", "subproject", str(project), "Assets/Hero", "--type", "asset"),
    )
    smoke.run(
        "tik create task",
        smoke.tik_cmd(
            "create", "task", str(project), "Assets/Hero/model", "--categories", "Model,Rig"
        ),
    )
    smoke.run(
        "first save and publish (bridge)",
        [str(smoke.python), "-E", "-s", "-c", FIRST_SAVE, str(project), str(home / "bridge")],
        expect="Saved",
    )
    smoke.run("tik verify", smoke.tik_cmd("verify", str(project)))
    smoke.run("tik info", smoke.tik_cmd("info", str(project)))

    sidecar = _start_sidecar(smoke, run_dir)
    discovery = run_dir / "sidecar.json"
    if sidecar is not None:
        smoke.run(
            "sidecar answers engine.ping",
            [str(smoke.python), "-E", "-s", "-c", PING, str(discovery)],
            expect="engine.ping",
        )
        smoke.run(
            "sidecar shuts down",
            [str(smoke.python), "-E", "-s", "-c", PING, str(discovery), "shutdown"],
        )
        try:
            sidecar.wait(timeout=30)
        except subprocess.TimeoutExpired:
            sidecar.kill()
    if not args.skip_hub:
        smoke.run(
            "hub --smoke (bundled Python and PySide6)",
            [*hub, "--smoke", str(project)],
            expect="smoke ok",
        )
    smoke.run("tik dcc list", smoke.tik_cmd("dcc", "list"))
    ok, out = smoke.run("tik dcc list --json", smoke.tik_cmd("dcc", "list", "--json"))
    if ok:
        try:
            json.loads(out[out.index("{") :])
        except ValueError:
            smoke.results[-1] = ("tik dcc list --json", False, "not JSON")

    failed = [r for r in smoke.results if not r[1]]
    lines = [
        f"### Smoke test: {home.name} {version}",
        "",
        "| Step | Result | Output |",
        "|---|---|---|",
    ]
    for title, ok, first in smoke.results:
        cell = first.replace("|", "\\|")
        lines.append(f"| {title} | {'pass' if ok else '**FAIL**'} | `{cell}` |")
    lines.append("")
    lines.append(f"{len(smoke.results) - len(failed)} of {len(smoke.results)} steps passed.")
    smoke.write("\n".join(lines))
    if args.summary:
        with open(args.summary, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n\n")
    return 1 if failed else 0


def _start_sidecar(smoke: Smoke, run_dir: Path):
    args = [
        str(smoke.python),
        "-E",
        "-s",
        "-m",
        "tik_manager5.sidecar",
        "--runtime-dir",
        str(run_dir),
        "--idle-timeout",
        "300",
    ]
    smoke.write(f"$ {' '.join(_quote(a) for a in args)} &")
    try:
        process = subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=smoke.env
        )
    except OSError as exc:
        smoke.results.append(("sidecar starts", False, str(exc)))
        return None
    # Readers on threads: a sidecar that hangs before its ready line must not block the wait.
    lines: queue.Queue = queue.Queue()
    errors: list[str] = []

    def read_stdout() -> None:
        for out in process.stdout:
            lines.put(out)
        lines.put(None)

    threading.Thread(target=read_stdout, daemon=True).start()
    stderr_reader = threading.Thread(target=lambda: errors.extend(process.stderr), daemon=True)
    stderr_reader.start()
    deadline = time.monotonic() + SIDECAR_START_TIMEOUT
    line = ""
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            got = lines.get(timeout=remaining)
        except queue.Empty:
            break
        if got is None:
            break
        line = got
        if '"ready"' in line:
            smoke.write(line.strip())
            smoke.write("[ok] sidecar starts\n")
            smoke.results.append(("sidecar starts", True, line.strip()[:120]))
            return process
    process.kill()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass
    stderr_reader.join(timeout=5)
    err = "".join(errors)
    detail = line or err or f"no ready line within {SIDECAR_START_TIMEOUT} s"
    smoke.write(f"{line}{err}\n[FAILED] sidecar starts\n")
    smoke.results.append(("sidecar starts", False, detail.strip()[:120]))
    return None


if __name__ == "__main__":
    sys.exit(main())
