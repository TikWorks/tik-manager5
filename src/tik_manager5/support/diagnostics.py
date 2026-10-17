"""What an artist sends with a report (TM5-162): versions, where things are, the log tail.

``collect`` gathers the facts; ``as_text`` turns them into the lines Help > Copy
Diagnostics puts on the clipboard; ``write_bundle`` writes the zip Help > Save Diagnostics
makes: those facts, every Tik log file of this machine, the settings with secrets
redacted and a ``tik verify`` summary of the open project. Nothing is sent anywhere: the
artist attaches the zip to a report.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import platform
import re
import sys
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from tik_manager5 import __version__
from tik_manager5.support import logs

__all__ = ["as_text", "collect", "redact", "verify_summary", "write_bundle"]

#: A setting or field whose name says it holds a secret is never copied out.
_SECRET = re.compile(r"(token|secret|password|passwd|api[_-]?key|credential|private)", re.I)
REDACTED = "<redacted>"
#: The most of each log file a bundle takes (its end).
MAX_LOG_BYTES = 4_000_000


def collect(**context: Any) -> dict[str, Any]:
    """This process's facts, plus ``context`` (project, studio, principal, hub...)."""
    log_path = logs.current_log_file()
    out: dict[str, Any] = {
        "engine_version": __version__,
        "python_version": platform.python_version(),
        "python_executable": sys.executable,
        "os": platform.platform(),
        "platform": sys.platform,
        "machine": platform.machine(),
        "pid": os.getpid(),
        "log_session": logs.SESSION_ID,
        "log_level": logs.current_level(),
        "log_folder": str(log_path.parent if log_path else logs.log_dir()),
        "log_file": str(log_path) if log_path else "",
        "log_tail": logs.tail(log_path, 40) if log_path else [],
    }
    out.update({k: v for k, v in context.items() if v is not None})
    return out


def redact(value: Any, key: str = "") -> Any:
    """``value`` with every field whose name looks secret replaced by ``<redacted>``."""
    if key and _SECRET.search(key) and value not in (None, "", [], {}):
        return REDACTED
    if isinstance(value, Mapping):
        named = str(value.get("key") or "") if "value" in value else ""
        out = {}
        for k, v in value.items():
            if k == "value" and named and _SECRET.search(named):
                out[k] = REDACTED if v not in (None, "") else v
            else:
                out[k] = redact(v, str(k))
        return out
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


_ORDER = (
    ("Tik Manager hub", "hub_version"),
    ("Engine", "engine_version"),
    ("Python", "python_version"),
    ("PySide6", "pyside_version"),
    ("Qt", "qt_version"),
    ("OS", "os"),
    ("DCC", "dcc"),
    ("Connected to", "mode"),
    ("Signed in as", "principal"),
    ("Access", "access_mode"),
    ("Workstation", "host"),
    ("Project", "project"),
    ("Studio folder", "studio_folder"),
    ("Log file", "log_file"),
    ("Log session", "log_session"),
    ("Log level", "log_level"),
)


def _one_line(value: Any) -> str:
    if isinstance(value, Mapping):
        return ", ".join(f"{k} {v}" for k, v in value.items() if v not in (None, ""))
    return str(value)


def as_text(diag: Mapping[str, Any], *, tail_lines: int = 20) -> str:
    """The diagnostics as plain lines for a report."""
    lines = ["Tik Manager diagnostics"]
    for label, key in _ORDER:
        value = diag.get(key)
        if value not in (None, "", {}, []):
            lines.append(f"{label}: {_one_line(value)}")
    skip = {k for _, k in _ORDER} | {"log_tail", "log_folder", "pid", "project_root"}
    skip |= {"python_executable", "platform", "machine"}
    if diag.get("hub_log_file") == diag.get("log_file"):
        skip.add("hub_log_file")  # the hub runs the engine itself
    if diag.get("hub_python") == diag.get("python_version"):
        skip.add("hub_python")
    for key in sorted(diag):
        if key in skip:
            continue
        value = diag[key]
        if value not in (None, "", {}, []):
            lines.append(f"{key}: {_one_line(value)}")
    tail = list(diag.get("log_tail") or [])[-tail_lines:]
    if tail:
        lines.append(f"Last {len(tail)} log lines:")
        lines.extend(f"  {line}" for line in tail)
    return "\n".join(lines)


def verify_summary(project_root: str | os.PathLike[str] | None) -> str:
    """``tik verify``'s report on the project, or why there is none."""
    if not project_root:
        return "No project was open."
    import argparse

    from tik_manager5.commands import verify

    out = io.StringIO()
    args = argparse.Namespace(project_root=str(project_root), metadata_root=None, against=None)
    try:
        with contextlib.redirect_stdout(out):
            verify.run(args)
    except Exception as exc:  # noqa: BLE001 - a report must still be written
        out.write(f"\ntik verify could not finish: {exc}\n")
    return out.getvalue()


def _log_files(folder: Path) -> list[Path]:
    try:
        return sorted(p for p in folder.iterdir() if p.is_file() and ".jsonl" in p.name)
    except OSError:
        return []


def write_bundle(
    path: str | os.PathLike[str],
    diag: Mapping[str, Any],
    *,
    settings: Any = None,
    verify: str | None = None,
    log_folder: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Write the diagnostics zip at ``path``. Returns ``{path, files}``."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    folder = Path(log_folder) if log_folder else Path(str(diag.get("log_folder") or logs.log_dir()))
    names: list[str] = []
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
        clean = redact(dict(diag))
        bundle.writestr("diagnostics.json", json.dumps(clean, indent=2, default=str))
        bundle.writestr("diagnostics.txt", as_text(clean, tail_lines=40))
        names += ["diagnostics.json", "diagnostics.txt"]
        if settings is not None:
            bundle.writestr("settings.json", json.dumps(redact(settings), indent=2, default=str))
            names.append("settings.json")
        if verify is not None:
            bundle.writestr("verify.txt", verify)
            names.append("verify.txt")
        for log in _log_files(folder):
            try:
                with open(log, "rb") as handle:
                    handle.seek(0, os.SEEK_END)
                    handle.seek(max(0, handle.tell() - MAX_LOG_BYTES))
                    data = handle.read()
            except OSError:
                continue
            bundle.writestr(f"logs/{log.name}", data)
            names.append(f"logs/{log.name}")
    return {"path": str(target), "files": names}
