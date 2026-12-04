"""Paths Relative to $JOB: files under the project are read through ``$JOB``, so the
scene opens on any machine and OS whatever the project's drive is.

New in TM5. Fix rewrites every absolute path under ``$JOB`` to ``$JOB/...``; a file
outside the project is listed but left as it is (only the artist knows where it should
live). A warning: the publish goes on.
"""

from __future__ import annotations

import os

from tik_bridge.handlers.houdini import job_relative
from tik_bridge.plugins.houdini import _houdini
from tik_manager5.plugins import ValidationResult, Validator


def _absolute(raw: str) -> bool:
    """A path that names one place on disk: ``/x``, ``\\\\server\\x``, ``C:/x``. Rooted
    paths count on every OS (Python 3.13 on Windows no longer calls ``/x`` absolute,
    yet Houdini reads it from the current drive's root)."""
    raw = raw.strip()
    if raw.startswith("$"):
        return False
    return os.path.isabs(raw) or raw[:1] in ("/", "\\") or raw[1:3] in (":/", ":\\")


def _offenders():
    """``(fixable parms, nodes outside the project)``."""
    fixable, outside = [], []
    job = _houdini.hou().getenv("JOB") or ""
    for parm, raw, _path in _houdini.read_references():
        if not _absolute(raw):
            continue
        if job and job_relative(raw) != raw.replace("\\", "/"):
            fixable.append(parm)
        else:
            outside.append(parm.node().path())
    return fixable, outside


class JobPaths(Validator):
    name = "job_paths"
    label = "Paths Relative to $JOB"
    dcc = "houdini"

    def check(self, context):
        fixable, outside = _offenders()
        if not fixable and not outside:
            return ValidationResult.ok("Every project file is read through $JOB.")
        nodes = []
        for path in [p.node().path() for p in fixable] + outside:
            if path not in nodes:
                nodes.append(path)
        parts = []
        if fixable:
            parts.append(
                "%s under the project without $JOB" % _houdini.plural(len(fixable), "path")
            )
        if outside:
            parts.append("%s outside the project" % _houdini.plural(len(outside), "file"))
        return ValidationResult.warning("; ".join(parts) + ".", items=nodes)

    def fix(self, context, result):
        fixable, _outside = _offenders()
        for parm in fixable:
            parm.set(job_relative(parm.unexpandedString()))
        return self.check(context)

    def select(self, context, result):
        _houdini.select(result.items)
