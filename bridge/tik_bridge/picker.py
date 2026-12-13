"""Pick a work version or a publish version path without loading it (TM5-168), and ask
where a new work goes (:func:`ask_new_work`, Save New Work for a file a DCC writes itself).

TM4 had a picker inside Trigger only, built from its main window's widgets. Here any DCC
or tool asks the hub: ``tik-hub --pick KIND --extensions .tr,.trg PROJECT`` shows the
project, the artist picks a version, and the hub prints what was picked as one JSON line
on its standard output::

    {"id": "...", "kind": "work_version" | "publish_version" | "publish", "number": 3,
     "role": "guides", "path": "/abs/path/hero_v003.trg", "label": "...",
     "work_id": "...", "publish_id": "..." | null, "via": "live" | "promoted"}

(``kind`` ``publish`` is the publish's LIVE or PROMOTED pointer; ``via`` says which).

and exits 0 (1, printing nothing, when cancelled). :func:`pick` runs it and returns that
dictionary, or None. The candidates come from the engine (``tik_manager5.engine.pick``,
the sidecar's ``pick.candidates``), so every resolved path is the engine's.

Python 3.9 syntax.
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any, Callable, Dict, List, Optional, Sequence

from tik_bridge.session import HUB_ENV, find_hub_command, hub_environment, split_command

__all__ = [
    "ask_new_work",
    "new_work_arguments",
    "pick",
    "pick_arguments",
    "read_choice",
    "read_new_work",
]

Runner = Callable[[List[str], dict], "subprocess.CompletedProcess"]


def pick_arguments(
    project_root: Optional[str],
    kind: str = "",
    extensions: Sequence[str] = (),
    published_only: bool = False,
) -> List[str]:
    """The hub's arguments for a pick."""
    args = ["--pick", kind or "file"]
    found = [e if e.startswith(".") else "." + e for e in extensions if e]
    if found:
        args += ["--extensions", ",".join(found)]
    if published_only:
        args.append("--published")
    if project_root:
        args.append(str(project_root))
    return args


def read_choice(output: str) -> Optional[Dict[str, Any]]:
    """The picked version from the hub's output: its last JSON line, or None."""
    for line in reversed((output or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                found = json.loads(line)
            except ValueError:
                return None
            return found if isinstance(found, dict) and found.get("path") else None
    return None


def _run(args: List[str], env: dict) -> subprocess.CompletedProcess:  # pragma: no cover
    return subprocess.run(args, env=env, capture_output=True, text=True)


def _hub(
    args: List[str], hub_command: Optional[List[str]], runner: Optional[Runner], doing: str
) -> Optional[str]:
    """Run the hub with ``args`` and wait: its standard output, or None (cancelled, or
    no hub here)."""
    command = hub_command
    if command is None:
        override = os.environ.get(HUB_ENV)
        if override:
            command = split_command(override)
        else:
            command = find_hub_command() or []
    if not command:
        print("tik: could not find the Tik Manager hub to %s." % doing)
        return None
    env = hub_environment()
    env.pop("TIK_FOCUS_ID", None)
    done = (runner or _run)(list(command) + args, env)
    if done.returncode != 0:
        return None
    return done.stdout


def pick(
    project_root: Optional[str],
    kind: str = "",
    extensions: Sequence[str] = (),
    hub_command: Optional[List[str]] = None,
    runner: Optional[Runner] = None,
    published_only: bool = False,
) -> Optional[Dict[str, Any]]:
    """Show the hub's picker on ``project_root`` and wait; the picked version, or None
    (cancelled, or no hub here). ``published_only`` offers published versions only."""
    args = pick_arguments(project_root, kind, extensions, published_only)
    output = _hub(args, hub_command, runner, "pick a version with")
    return None if output is None else read_choice(output)


# -- Save New Work for a file the DCC writes itself -------------------------------------


def new_work_arguments(project_root: str, dcc: str, category_id: str, name: str = "") -> List[str]:
    """The hub's arguments for Save New Work of a ``dcc`` file."""
    args = ["--new-work", dcc, "--category", category_id or ""]
    if name:
        args += ["--name", name]
    return args + [str(project_root)]


def read_new_work(output: str) -> Optional[Dict[str, Any]]:
    """Where the new work goes, from the hub's output: ``{"category_id", "name",
    "notes"}`` (its last JSON line), or None."""
    for line in reversed((output or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                found = json.loads(line)
            except ValueError:
                return None
            return found if isinstance(found, dict) and found.get("category_id") else None
    return None


def ask_new_work(
    project_root: str,
    dcc: str,
    category_id: str,
    name: str = "",
    hub_command: Optional[List[str]] = None,
    runner: Optional[Runner] = None,
) -> Optional[Dict[str, Any]]:
    """The hub's Save New Work dialog on ``project_root``, starting at ``category_id`` with
    ``name`` suggested (``tik-hub --new-work``): where the artist chose and the name and
    notes, or None (cancelled, or no hub here). It writes nothing, and it never makes a
    category: it offers the project's own."""
    args = new_work_arguments(project_root, dcc, category_id, name)
    output = _hub(args, hub_command, runner, "save a new work with")
    return None if output is None else read_new_work(output)
