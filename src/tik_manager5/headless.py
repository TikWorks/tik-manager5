"""Headless publishing (TM5-109): a work version published in its DCC's batch interpreter.

TM4 had no batch or farm path: a publish needed the artist's open DCC. ``tik publish``
opens the work version's scene in ``mayapy``, ``hython``, ``Nuke -t`` or ``blender -b`` and
runs the same publish the DCC's Publish button runs (``tik_bridge.batch``): the category's
workflow, the same validators and extracts, the same gates and hooks. A work with no DCC
(``standalone``) publishes in this Python.

The batch interpreter is, in order: the one given (``python=``), ``TIK_<DCC>_BATCH``
(``TIK_MAYA_BATCH=/opt/autodesk/maya2025/bin/mayapy``), else the one beside the newest
installed DCC that runs the work version's DCC version (``tik_manager5.integrations.detect``).

The engine never imports the bridge or a DCC: the run is always another process, which is
also the seam a farm job or the studio inbox reuse.

Standard library only.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "BATCH",
    "BatchCommand",
    "HeadlessError",
    "HeadlessResult",
    "batch_command",
    "batch_python",
    "dependency_problems",
    "parse_result",
    "publish_args",
    "publish_headless",
    "run_batch",
]

#: The line the batch module prints its outcome on (``tik_bridge.batch.RESULT_PREFIX``).
RESULT_PREFIX = "TIK_RESULT "

#: How each DCC runs a Python file headless: ``module`` (a Python: ``-m tik_bridge.batch``),
#: ``nuke`` (``Nuke -t batch.py``) or ``blender`` (``blender -b --python batch.py --``), and
#: the batch executable's name beside the DCC's own (None: the DCC's executable itself).
BATCH: dict[str, tuple[str, str | None]] = {
    "maya": ("module", "mayapy"),
    "houdini": ("module", "hython"),
    "nuke": ("nuke", None),
    "blender": ("blender", None),
    "standalone": ("module", None),
}


class HeadlessError(Exception):
    """A headless run cannot start (no batch interpreter, unknown DCC)."""


@dataclass(frozen=True)
class BatchCommand:
    """What to run, and with which environment."""

    argv: list[str]
    env: dict[str, str]
    dcc: str
    python: str


@dataclass
class HeadlessResult:
    """The batch run's outcome: its ``TIK_RESULT`` and how it ended."""

    returncode: int
    result: dict[str, Any] = field(default_factory=dict)
    output: str = ""
    #: What the dependency check found before the run (``dependency_problems``).
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and bool(self.result.get("ok"))

    @property
    def message(self) -> str:
        if self.result.get("message"):
            return str(self.result["message"])
        tail = [line for line in self.output.splitlines() if line.strip()][-5:]
        return f"The batch run ended with code {self.returncode} and said nothing. " + " / ".join(
            tail
        )


def parse_result(output: str) -> dict[str, Any] | None:
    """The last ``TIK_RESULT`` line of ``output``, decoded."""
    import json

    found = None
    for line in output.splitlines():
        if line.startswith(RESULT_PREFIX):
            try:
                found = json.loads(line[len(RESULT_PREFIX) :])
            except ValueError:
                continue
    return found


def _executable(name: str, system: str) -> str:
    return name + (".exe" if system == "windows" else "")


def batch_python(
    dcc: str,
    dcc_version: str = "",
    *,
    python: str | None = None,
    env: Mapping[str, str] | None = None,
    detect: Callable[[str], Sequence[Any]] | None = None,
) -> str:
    """The batch interpreter for ``dcc``: ``python``, else ``TIK_<DCC>_BATCH``, else the one
    beside the newest install (the one whose version starts with ``dcc_version`` first)."""
    key = (dcc or "standalone").lower()
    env = dict(os.environ) if env is None else env
    if python:
        return python
    override = env.get(f"TIK_{key.upper()}_BATCH")
    if override:
        return override
    if key not in BATCH:
        raise HeadlessError(
            f"Tik Manager cannot publish {dcc} headless yet; it runs maya, houdini, nuke, "
            f"blender and standalone works. Set TIK_{key.upper()}_BATCH to a batch "
            "interpreter that runs Python files to try another."
        )
    name = BATCH[key][1]
    if key == "standalone":
        return sys.executable
    if detect is None:
        from tik_manager5.integrations.detect import Host, detect_dcc

        host = Host.current()

        def detect(d: str) -> Sequence[Any]:
            return detect_dcc(host, d)

        system = host.system
    else:
        system = "windows" if sys.platform == "win32" else "posix"
    installs = list(detect(key))
    # A Microsoft Store app starts through a launcher that passes on no output, and the
    # outcome of a run is read from its output (RESULT_PREFIX).
    from_store = [found for found in installs if getattr(found, "source", "") == "Microsoft Store"]
    installs = [found for found in installs if found not in from_store]
    if dcc_version:
        matching = [i for i in installs if str(i.version).startswith(str(dcc_version))]
        installs = matching + [i for i in installs if i not in matching]
    for install in installs:
        if name is None:
            return str(install.executable)
        for folder in (Path(install.executable).parent, Path(install.install_dir) / "bin"):
            candidate = folder / _executable(name, system)
            if candidate.is_file():
                return str(candidate)
    if from_store:
        raise HeadlessError(
            f"{from_store[0].label} from the Microsoft Store cannot run headless; install "
            f"{dcc} from its own website, or set TIK_{key.upper()}_BATCH to its executable"
        )
    raise HeadlessError(
        f"no {name or dcc} found for {dcc}{' ' + dcc_version if dcc_version else ''}; "
        f"install it, or set TIK_{key.upper()}_BATCH (or --python) to its batch interpreter"
    )


def batch_command(
    dcc: str,
    args: Sequence[str],
    python: str,
    env: Mapping[str, str] | None = None,
) -> BatchCommand:
    """The command line running ``tik_bridge.batch <args>`` in ``python`` for ``dcc``, with
    the engine and the bridge on its ``PYTHONPATH``."""
    from tik_manager5.integrations.install import engine_path_for_dccs, find_bridge

    key = (dcc or "standalone").lower()
    style = BATCH.get(key, ("module", None))[0]
    bridge = find_bridge()
    paths = [str(bridge)]
    engine = engine_path_for_dccs()
    if engine:
        paths.append(engine)
    base = dict(os.environ) if env is None else dict(env)
    if base.get("PYTHONPATH"):
        paths.append(base["PYTHONPATH"])
    base["PYTHONPATH"] = os.pathsep.join(paths)
    script = str(bridge / "tik_bridge" / "batch.py")
    if style == "nuke":
        argv = [python, "-t", script, *args]
    elif style == "blender":
        # Blender's Python ignores PYTHONPATH unless told to read the environment.
        argv = [python, "-b", "--python-use-system-env", "--python", script, "--", *args]
    else:
        argv = [python, "-m", "tik_bridge.batch", *args]
    return BatchCommand(argv=argv, env=base, dcc=key, python=python)


def run_batch(
    command: BatchCommand,
    *,
    echo: Callable[[str], None] | None = None,
    timeout: float | None = None,
) -> HeadlessResult:
    """Run the batch command; every line it prints goes to ``echo`` as it comes.

    A run still going after ``timeout`` seconds is killed and comes back failed. Raises
    :class:`HeadlessError` when the interpreter cannot be started."""
    try:
        process = subprocess.Popen(
            command.argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            env=command.env,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as exc:
        raise HeadlessError(
            f"cannot run {command.python}: {exc.strerror or exc}; install it, or set "
            f"TIK_{command.dcc.upper()}_BATCH (or --python) to its batch interpreter"
        ) from exc
    # The output is read to its end before the wait, so the deadline is kept by a timer:
    # a hung interpreter (a licence prompt) never closes its output on its own.
    timed_out = threading.Event()
    timer = None
    if timeout is not None:

        def expire() -> None:
            timed_out.set()
            try:
                process.kill()
            except OSError:  # pragma: no cover - already gone
                pass

        timer = threading.Timer(timeout, expire)
        timer.daemon = True
        timer.start()
    lines = []
    assert process.stdout is not None
    try:
        for line in process.stdout:
            lines.append(line)
            if echo is not None and not line.startswith(RESULT_PREFIX):
                echo(line.rstrip("\n"))
    except BaseException:
        process.kill()
        process.wait()
        raise
    finally:
        if timer is not None:
            timer.cancel()
    code = process.wait()
    output = "".join(lines)
    if timed_out.is_set() and code != 0:
        message = f"The batch run did not finish within {timeout:g}s and was stopped."
        return HeadlessResult(code, {"ok": False, "message": message}, output)
    return HeadlessResult(code, parse_result(output) or {}, output)


def publish_args(
    project_root: Path | str,
    work_version_id: str,
    dcc: str,
    *,
    user: str = "",
    workflow: str | None = None,
    notes: str = "",
    ignore: Mapping[str, str] | None = None,
    skip: Sequence[str] = (),
) -> list[str]:
    """The ``tik_bridge.batch publish`` arguments for one work version."""
    args = ["publish", "--project", str(project_root), "--work-version", work_version_id]
    args += ["--dcc", dcc]
    if user:
        args += ["--user", user]
    if workflow:
        args += ["--workflow", workflow]
    if notes:
        args += ["--notes", notes]
    for plugin, reason in (ignore or {}).items():
        args += ["--ignore", f"{plugin}={reason}" if reason else plugin]
    for name in skip:
        args += ["--skip", name]
    return args


def dependency_problems(engine: Any, record_id: str) -> list[str]:
    """What a headless or farm run of ``record_id`` may lack, from its dependency closure
    (TM5-175): inputs that are unknown here, deleted or purged, and dependency files not
    on this machine's disk (a stat each; nothing is read). Never raises."""
    try:
        closure = engine.dependency_closure(record_id, files=True)
    except Exception as exc:  # noqa: BLE001 - a check never stops the publish
        return [f"could not read the dependencies: {exc}"]
    out = [f"input {m['id']} is {m['reason']}" for m in closure["missing"]]
    for entry in closure["files"]:
        if not os.path.exists(entry["abs_path"]):
            out.append(f"dependency file missing: {entry['abs_path']}")
    if closure["hidden"]:
        out.append(f"{closure['hidden']} input(s) cannot be read as {engine.principal.id}")
    return out


def publish_headless(
    engine: Any,
    work_version_id: str,
    *,
    workflow: str | None = None,
    notes: str = "",
    ignore: Mapping[str, str] | None = None,
    skip: Sequence[str] = (),
    python: str | None = None,
    echo: Callable[[str], None] | None = None,
    timeout: float | None = None,
) -> HeadlessResult:
    """Publish ``work_version_id`` of ``engine``'s project headless, as ``engine``'s
    principal: the programmatic publish (a farm job, the studio inbox, a sidecar call).
    Its dependency closure is checked first: what may be missing is echoed as a warning
    and kept in ``warnings`` (``dependency_problems``, TM5-175).
    ``ignore`` maps a failed check that may be ignored to the reason recorded. A run still
    going after ``timeout`` seconds is killed and comes back failed. Raises
    :class:`HeadlessError` when it cannot start."""
    record = engine.get(work_version_id)
    if record.kind != "work_version":
        raise HeadlessError(f"{work_version_id} is a {record.kind}, not a work version")
    work = engine.get(record.parent_id or "")
    dcc = str(work.body.get("dcc") or "standalone")
    interpreter = batch_python(dcc, str(record.body.get("dcc_version") or ""), python=python)
    args = publish_args(
        engine.project_root,
        record.id,
        dcc,
        user=engine.principal.id,
        workflow=workflow,
        notes=notes,
        ignore=ignore,
        skip=skip,
    )
    warnings = dependency_problems(engine, record.id)
    for line in warnings:
        if echo is not None:
            echo(f"warning: {line}")
    done = run_batch(batch_command(dcc, args, interpreter), echo=echo, timeout=timeout)
    done.warnings = warnings
    return done
