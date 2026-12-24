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

Inside a DCC whose Python runs the hub (3.11+ with PySide6: Maya 2025 and later) both
dialogs open in the DCC's own process instead (:func:`in_dcc`,
``tik_manager5_hub.in_dcc``): no second Python and Qt to start, and the project stays
open between dialogs. Older DCC Pythons start the hub as above.

Python 3.9 syntax.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence

from tik_bridge.session import (
    HUB_ENV,
    _can_run_hub,
    find_hub_command,
    find_project_root,
    hub_environment,
    split_command,
)

__all__ = [
    "ask_new_work",
    "ask_slots",
    "home_project",
    "in_dcc",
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


def home_project(*paths: Optional[str]) -> str:
    """The project a dialog opens on, the same for every entry point: the first of
    ``paths`` that is in a project (the open file's, then the scene's, as the caller
    orders them), else ``TIK_PROJECT_ROOT``, else the project the artist used last (the
    quick Save New Work's, else the hub's). ``""`` when none is known: the dialog then
    asks for one (``tik-hub`` itself starts on its last project); it never refuses."""
    for path in paths:
        found = find_project_root(path) if path else None
        if found:
            return str(found)
    if os.environ.get("TIK_PROJECT_ROOT"):
        return os.environ["TIK_PROJECT_ROOT"]
    local = in_dcc()
    remembered = local.last_project() if local is not None else None
    return str(remembered or "")


def in_dcc():
    """``tik_manager5_hub.in_dcc`` when this process can show the hub's dialogs itself
    (a DCC whose Python runs the hub, with its Qt application up, and the hub beside
    this bridge), else None: then the dialogs start ``tik-hub``. ``TIK_HUB_COMMAND``
    set, or ``TIK_HUB_IN_PROCESS=0``, always starts it."""
    if os.environ.get(HUB_ENV) or os.environ.get("TIK_HUB_IN_PROCESS") == "0":
        return None
    if not _can_run_hub():
        return None
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        return None
    if QApplication.instance() is None:
        return None
    home = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    hub = os.path.join(home, "hub")
    if not os.path.isdir(os.path.join(hub, "tik_manager5_hub")):
        return None
    if hub not in sys.path:
        sys.path.append(hub)
    try:
        from tik_manager5_hub import in_dcc as found
    except ImportError:
        return None
    return found


def _hub(
    args: List[str], hub_command: Optional[List[str]], runner: Optional[Runner], doing: str
) -> Optional[str]:
    """Run the hub with ``args`` and wait: its standard output, or None (cancelled, or
    no hub here). A hub that failed (a non-zero exit with something on its standard
    error) raises RuntimeError with what it said, so the failure is never mistaken for
    a cancel."""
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
        said = [line for line in (done.stderr or "").splitlines() if line.strip()]
        if said:
            raise RuntimeError("the Tik Manager hub failed: %s" % said[-1].strip())
        return None
    return done.stdout


def pick(
    project_root: Optional[str],
    kind: str = "",
    extensions: Sequence[str] = (),
    hub_command: Optional[List[str]] = None,
    runner: Optional[Runner] = None,
    published_only: bool = False,
    current: Optional[Dict[str, Any]] = None,
    roles: Sequence[str] = (),
) -> Optional[Dict[str, Any]]:
    """Show the hub's picker on ``project_root`` and wait; the picked version, or None
    (cancelled, or no hub here). ``published_only`` offers published versions only;
    ``current`` (``work_id``, ``kind``, ``number``, ``via``) is the version the field
    holds now, which the picker starts on and marks (in a DCC's own process). ``roles``
    offers the publishes' elements of those roles only (in a DCC's own process; the
    ``tik-hub`` picker lists every element)."""
    local = in_dcc() if hub_command is None and runner is None else None
    if local is not None:
        # No project given (a file not saved in one): the project used last, else the
        # artist is asked for one; the dialog stays in this process either way.
        return local.pick(
            str(project_root or ""),
            kind,
            list(extensions),
            published_only,
            current=current,
            roles=list(roles),
        )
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
    file_format: str = "",
) -> Optional[Dict[str, Any]]:
    """The hub's quick Save New Work on ``project_root``, starting at ``category_id`` with
    ``name`` suggested (``tik-hub --new-work``): where the artist chose (``root``: the
    project, ``project_root`` unless they picked another), the name and notes, or None
    (cancelled, or no hub here). It writes nothing, and it never makes a category: it
    offers the project's own. ``file_format`` is shown: the one the caller writes."""
    local = in_dcc() if hub_command is None and runner is None else None
    if local is not None:
        return local.ask_new_work(
            str(project_root or ""), dcc, category_id, name, file_format=file_format
        )
    args = new_work_arguments(project_root, dcc, category_id, name)
    output = _hub(args, hub_command, runner, "save a new work with")
    return None if output is None else read_new_work(output)


def ask_slots(
    project_root: str, tool: str, slots: List[Dict[str, Any]], name: str = ""
) -> Optional[Dict[str, Any]]:
    """The hub's slots window on ``project_root``: where each of ``tool``'s ``slots``
    (``{"key", "label", "dcc", "file_format"}``) goes, with ``name`` suggested for the
    works. ``{"root", "name", "places": {key: {"category_id", "label"}}}``, or None
    (cancelled, or this process cannot show the hub's dialogs: a tool that makes several
    works runs inside a DCC). It writes nothing and never makes a category."""
    local = in_dcc()
    if local is None:
        return None
    return local.ask_slots(str(project_root or ""), tool, slots, name)
