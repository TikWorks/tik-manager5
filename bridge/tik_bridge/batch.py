"""Headless runs inside a DCC's batch interpreter (TM5-109).

``tik publish`` starts this module in the DCC's own batch Python
(``mayapy``, ``hython``, ``Nuke -t``, ``blender -b --python``) or, for files with no DCC,
in any Python::

    mayapy -m tik_bridge.batch publish --project P --work-version ID [--workflow NAME]
        [--notes TEXT] [--ignore PLUGIN=REASON ...] [--skip EXTRACT ...] [--user NAME]

``publish`` opens the work version's scene and runs ``Session.publish``: the category's
(or the named) workflow, the same validators and extracts, the same gates and hooks as
the Publish button in the DCC. It prints one ``TIK_RESULT {json}`` line (DCCs print their
own noise around it) and exits 0 when it worked, 1 when it did not, 2 when it could not
start.

Python 3.9 syntax: it runs inside the DCC.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from typing import Callable, List, Optional

__all__ = ["RESULT_PREFIX", "main", "start_dcc", "publish"]

#: The line the caller reads the outcome from (``tik_manager5.headless.parse_result``).
RESULT_PREFIX = "TIK_RESULT "


def _emit(result: dict) -> None:
    sys.stdout.write("\n" + RESULT_PREFIX + json.dumps(result, default=str) + "\n")
    sys.stdout.flush()


def start_dcc(dcc: str) -> Callable[[], None]:
    """Start what the DCC's batch Python needs before its handler works; returns the
    matching shutdown. Maya runs ``maya.standalone``; hython, ``Nuke -t`` and
    ``blender -b`` are ready as they start."""
    key = (dcc or "").lower()
    if key == "maya":
        import maya.standalone  # type: ignore[import-not-found]

        maya.standalone.initialize(name="python")

        def stop() -> None:
            try:
                maya.standalone.uninitialize()
            except Exception:  # Maya before 2016 has none; leaving is enough
                pass

        return stop
    return lambda: None


def _handler(dcc: str, spec: Optional[str]):
    """The scene handler: ``spec`` (``module:Class``, a studio's own) or the DCC's."""
    if spec:
        import importlib

        module, _, name = spec.partition(":")
        return getattr(importlib.import_module(module), name)()
    from tik_bridge.handlers import handler_for

    handler = handler_for(dcc)
    if hasattr(handler, "launch"):
        handler.launch = False  # standalone: never open an application headless
    return handler


def _ignore(pairs: List[str]) -> dict:
    out = {}
    for pair in pairs or ():
        name, sep, reason = pair.partition("=")
        out[name.strip()] = reason.strip() if sep else ""
    return out


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tik_bridge.batch")
    actions = parser.add_subparsers(dest="action")
    publish = actions.add_parser("publish")
    publish.add_argument("--project", required=True)
    publish.add_argument("--work-version", required=True)
    publish.add_argument("--dcc", default="")
    publish.add_argument("--workflow", default="")
    publish.add_argument("--notes", default="")
    publish.add_argument("--ignore", action="append", default=[])
    publish.add_argument("--skip", action="append", default=[])
    publish.add_argument("--user", default="")
    publish.add_argument("--handler", default="")
    return parser


def _argv(argv: Optional[List[str]]) -> List[str]:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--" in args:  # blender -b --python batch.py -- publish ...
        args = args[args.index("--") + 1 :]
    return args


def main(argv: Optional[List[str]] = None, handler=None) -> int:
    """Run one headless action. ``handler`` replaces the DCC's (tests)."""
    args = _parser().parse_args(_argv(argv))
    if args.action not in ACTIONS:
        _emit({"ok": False, "message": "say one of: %s" % ", ".join(ACTIONS)})
        return 2
    stop = lambda: None  # noqa: E731
    try:
        if handler is None:
            dcc = args.dcc or _work_dcc(args)
            stop = start_dcc(dcc) if not args.handler else stop
            handler = _handler(dcc, args.handler or None)
        result = ACTIONS[args.action](args, handler)
    except Exception as exc:
        result = {
            "ok": False,
            "message": "%s: %s" % (type(exc).__name__, exc),
            "detail": traceback.format_exc(),
            "started": False,
        }
    finally:
        stop()
    _emit(result)
    if not result.get("started", True):
        return 2
    return 0 if result.get("ok") else 1


def _work_dcc(args) -> str:
    """The DCC of the work a publish's work version belongs to."""
    if args.action != "publish":
        return args.dcc
    from tik_bridge.session import open_engine

    engine = open_engine(args.project, user=args.user or None)
    record = engine.get(args.work_version)
    work = engine.get(record.parent_id)
    return str(work.body.get("dcc") or "standalone")


def publish(args, handler) -> dict:
    """Open the work version's scene in ``handler`` and publish it as the DCC's Publish
    button does."""
    from tik_bridge.dcc_host import result_dict
    from tik_bridge.session import Session, open_engine

    engine = open_engine(args.project, user=args.user or None)
    record = engine.get(args.work_version)
    if record.kind != "work_version":
        return {"ok": False, "started": False, "message": "%s is a %s" % (record.id, record.kind)}
    scene = os.path.join(str(engine.project_root), *str(record.body["scene_path"]).split("/"))
    handler.open(scene, True)
    if hasattr(handler, "source_path") and not handler.source_path:
        # standalone: a save of the opened file keeps what is on disk, not a placeholder
        handler.source_path = scene
    session = Session(engine, handler, launcher=lambda *_: None, hub_finder=lambda: None)
    done = session.publish(
        args.notes,
        ignore=_ignore(args.ignore),
        skip=list(args.skip or ()),
        workflow=args.workflow or None,
    )
    out = result_dict(done)
    out["steps"] = list(session.progress)
    out["dcc"] = getattr(handler, "name", "")
    try:
        out["dcc_version"] = handler.get_dcc_version()
    except Exception:
        out["dcc_version"] = ""
    if done.publish_version is not None:
        out["number"] = done.publish_version.body.get("number")
    return out


#: What ``main`` runs, by action name.
ACTIONS = {"publish": publish}


if __name__ == "__main__":
    raise SystemExit(main())
