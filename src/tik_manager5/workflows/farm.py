"""A host that runs workflow steps in another process: the farm seam (TM5-109).

:class:`SubprocessHost` implements the runner's ``run_step(step, plugin, context)``.
The steps it sends away (``remote(step)``; by default the ones that only read files the
publish already wrote: package validators and extractors that require earlier roles) run
in a child ``python -m tik_manager5.workflows.farm``; the rest, which need the open scene,
run in process. A farm's own host does the same with a job queue instead of a child: send
:func:`step_job`, run :func:`run_job` on the farm node, and read the answer back with
:func:`step_result`.

The child rebuilds the plugin from the step's pinned identity (``step.identity()``): a
plugin file is loaded again and its sha256 must match the one pinned, so the code that
ran is the code the publish version records (an adapted TM4 plugin file is adapted
again); a registered or entry point plugin is imported by its dotted path. Fix and select
actions only exist in process: a remote validator's result comes back without them.

Standard library only; Python 3.9 syntax (the DCC bridge imports this package).
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import subprocess
import sys
import traceback
from collections.abc import Callable, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from tik_manager5.plugins.api import (
    ExtractedElement,
    Plugin,
    PluginContext,
    ValidationResult,
    ValidationState,
)

__all__ = [
    "SubprocessHost",
    "package_steps",
    "run_job",
    "step_job",
    "step_result",
]

JOB_VERSION = 1


def package_steps(step: Any) -> bool:
    """The default ``remote``: steps that read only what the publish wrote."""
    if step.kind == "validator":
        return step.target == "package"
    return step.kind == "extractor" and bool(step.requires)


def step_job(step: Any, context: PluginContext) -> dict[str, Any]:
    """A JSON-ready description of one step to run elsewhere."""
    return {
        "job_version": JOB_VERSION,
        "step": {"id": step.id, "kind": step.kind, "target": getattr(step, "target", "")},
        "plugin": step.identity(),
        "context": {
            "category": context.category,
            "name": context.name,
            "publish_version": context.publish_version,
            "metadata": _jsonable(dict(context.metadata or {})),
            "settings": _jsonable(dict(context.settings or {})),
            "output_dir": None if context.output_dir is None else str(context.output_dir),
            "elements": [
                {"role": e.role, "path": str(e.path), "meta": _jsonable(dict(e.meta or {}))}
                for e in context.elements
            ],
            "source_metadata": _jsonable(dict(context.source_metadata or {})),
            "preview": _jsonable(dict(context.preview or {})),
            "work_version_id": context.work_version_id,
        },
    }


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def load_pinned(identity: Mapping[str, Any]) -> type:
    """The plugin class ``identity`` pins, loaded in this process. A plugin file whose
    sha256 is not the pinned one is refused (``ValueError``)."""
    from tik_manager5.plugins.registry import PluginRegistry

    origin = identity.get("origin")
    source = str(identity.get("source") or "")
    kind = "hook" if identity.get("kind") == "action" else str(identity.get("kind"))
    name = str(identity.get("plugin"))
    if origin == "file":
        path = Path(source.split("::", 1)[0])
        pinned = identity.get("sha256")
        data = path.read_bytes() if pinned else None
        if data is not None and hashlib.sha256(data).hexdigest() != pinned:
            raise ValueError(
                f"{path} changed since the publish pinned it (sha256 {pinned[:12]}...); "
                "the farm runs only the code the publish version records"
            )
        registry = PluginRegistry()
        # A TM4 plugin file was adapted when it was loaded; adapt it again, for its DCC.
        tm4_dcc = str(identity.get("dcc") or "*") if identity.get("version") == "tm4" else None
        # The checked bytes run, not a cache or a file swapped since the check.
        for info in registry.load_file(path, source=data, tm4_dcc=tm4_dcc):
            if info.kind == kind and info.name == name:
                return info.plugin
        problems = "; ".join(e.message for e in registry.errors)
        raise ValueError(
            f"no {kind} named {name!r} in {path}" + (f": {problems}" if problems else "")
        )
    if origin == "entry_point":
        return _entry_point_plugin(source, kind, name)
    module, _, attr = source.replace(":", ".").rpartition(".")
    target: Any = importlib.import_module(module)
    for part in attr.split("."):
        target = getattr(target, part)
    if isinstance(target, type) and issubclass(target, Plugin):
        return target
    for value in vars(target).values():  # a module: its plugin of that kind and name
        if isinstance(value, type) and issubclass(value, Plugin):
            if value.kind == kind and value.name == name:
                return value
    raise ValueError(f"{source} is not the {kind} {name!r}")


def _entry_point_plugin(source: str, kind: str, name: str) -> type:
    """The plugin an entry point (``"name = module[:attr]"``) gives, found the way the
    registry finds it: the entry point may name a class, a module or a callable."""
    from tik_manager5.plugins.registry import _classes_from

    value = source.split("=", 1)[1] if "=" in source else source
    value = value.split("[", 1)[0].strip()  # extras: "module:attr [extra]"
    module, _, attr = value.partition(":")
    target: Any = importlib.import_module(module.strip())
    for part in filter(None, attr.strip().split(".")):
        target = getattr(target, part)
    for cls in _classes_from(target):
        if getattr(cls, "kind", None) == kind and getattr(cls, "name", None) == name:
            return cls
    raise ValueError(f"{source} is not the {kind} {name!r}")


def run_job(job: Mapping[str, Any]) -> dict[str, Any]:
    """Run one step job here (the farm node) and return its result as JSON-ready data.
    Never raises: a plugin that cannot load or crashes is a failed step."""
    from tik_manager5.workflows.runner import InProcessHost

    step = job["step"]
    identity = job["plugin"]
    try:
        cls = load_pinned(identity)
        data = job["context"]
        context = PluginContext(
            category=data.get("category", ""),
            name=data.get("name", ""),
            publish_version=data.get("publish_version"),
            metadata=data.get("metadata") or {},
            settings=data.get("settings") or {},
            output_dir=Path(data["output_dir"]) if data.get("output_dir") else None,
            elements=tuple(
                ExtractedElement(e["role"], Path(e["path"]), e.get("meta") or {})
                for e in data.get("elements") or ()
            ),
            source_metadata=data.get("source_metadata") or {},
            preview=data.get("preview") or {},
            work_version_id=data.get("work_version_id", ""),
        )
        plugin = cls()
        # What a hook's outcome reads from its plugin info, from the pinned identity.
        info = SimpleNamespace(
            name=cls.name,
            label=cls.label or cls.name,
            plugin=cls,
            version=str(identity.get("version") or ""),
            sha256=identity.get("sha256"),
            scope="",
        )
        bound = SimpleNamespace(
            id=step["id"], kind=step["kind"], target=step.get("target", ""), info=info
        )
        result = InProcessHost().run_step(bound, plugin, context)  # type: ignore[arg-type]
    except Exception as exc:
        return {
            "step": step["id"],
            "plugin": identity.get("plugin", ""),
            "kind": step["kind"],
            "target": step.get("target", ""),
            "state": "failed",
            "message": f"{identity.get('plugin')} could not run on the farm: {exc}",
            "detail": traceback.format_exc(),
            "validation": None,
            "elements": [],
        }
    return {
        "step": result.step,
        "plugin": result.plugin,
        "kind": result.kind,
        "target": result.target,
        "state": result.state,
        "message": result.message,
        "detail": result.detail,
        "validation": None
        if result.validation is None
        else dict(
            result.validation.to_dict(),
            ignorable=result.validation.ignorable,
            detail=result.validation.detail,
        ),
        "elements": [
            {"role": e.role, "path": str(e.path), "meta": _jsonable(dict(e.meta or {}))}
            for e in result.elements
        ],
    }


def step_result(data: Mapping[str, Any]) -> Any:
    """The runner's ``StepResult`` for a job's answer."""
    from tik_manager5.workflows.runner import StepResult

    validation = None
    if data.get("validation"):
        v = data["validation"]
        validation = ValidationResult(
            ValidationState(v["state"]),
            v.get("message", ""),
            tuple(v.get("items") or ()),
            plugin=v.get("plugin", ""),
            detail=v.get("detail", ""),
            ignorable=bool(v.get("ignorable", False)),  # unknown: nobody may ignore it
        )
    elif data.get("kind") == "validator":  # it never ran: a failure nobody may ignore
        validation = ValidationResult.failed(
            data.get("message", ""), plugin=data.get("plugin", ""), ignorable=False
        )
    return StepResult(
        step=data["step"],
        plugin=data.get("plugin", ""),
        kind=data["kind"],
        target=data.get("target", ""),
        state=data.get("state", "failed"),
        message=data.get("message", ""),
        detail=data.get("detail", ""),
        validation=validation,
        elements=[
            ExtractedElement(e["role"], Path(e["path"]), e.get("meta") or {})
            for e in data.get("elements") or ()
        ],
    )


class SubprocessHost:
    """Runs the steps ``remote`` picks in a child Python, the rest in ``local``.

    ``python`` is the child interpreter (this one by default); ``env`` its environment
    (the engine is put on its ``PYTHONPATH``). The runner's gating, caching, provenance and
    resume apply exactly as with :class:`~tik_manager5.workflows.runner.InProcessHost`.
    """

    name = "subprocess"

    def __init__(
        self,
        python: str | None = None,
        *,
        remote: Callable[[Any], bool] = package_steps,
        local: Any = None,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> None:
        from tik_manager5.workflows.runner import InProcessHost

        self.python = python or sys.executable
        self.remote = remote
        self.local = local or InProcessHost()
        self.env = dict(os.environ if env is None else env)
        engine = str(Path(__file__).resolve().parents[2])
        paths = [engine] + ([self.env["PYTHONPATH"]] if self.env.get("PYTHONPATH") else [])
        self.env["PYTHONPATH"] = os.pathsep.join(paths)
        self.timeout = timeout
        #: The step ids that ran in the child, in order (diagnostics, tests).
        self.sent: list[str] = []

    def run_step(self, step: Any, plugin: Plugin, context: PluginContext) -> Any:
        if not self.remote(step):
            return self.local.run_step(step, plugin, context)
        self.sent.append(step.id)
        job = step_job(step, context)
        try:
            done = subprocess.run(
                [self.python, "-m", "tik_manager5.workflows.farm"],
                input=json.dumps(job),
                capture_output=True,
                text=True,
                env=self.env,
                timeout=self.timeout,
            )
            answer = _last_json(done.stdout)
            if answer is None:
                raise RuntimeError(
                    f"the step worker ended with code {done.returncode}: "
                    + (done.stderr.strip().splitlines() or ["no output"])[-1]
                )
        except Exception as exc:
            answer = {
                "step": step.id,
                "plugin": step.info.name,
                "kind": step.kind,
                "target": getattr(step, "target", ""),
                "state": "failed",
                "message": f"{step.info.label} could not run on the farm: {exc}",
            }
        return step_result(answer)


def _last_json(output: str) -> dict[str, Any] | None:
    for line in reversed(output.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


def main() -> int:
    """The step worker: one job as JSON on stdin, its result as one JSON line on stdout."""
    job = json.loads(sys.stdin.read())
    sys.stdout.write("\n" + json.dumps(run_job(job), default=str) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
