"""Launch profiles: how the hub starts a DCC for a task (TM5-174).

TM4 could not start a DCC; artists started Maya or Houdini themselves and set the project
inside it. Here a launch profile, in the ``launch`` settings of a project or its studio
(resolved by scope like every setting: the project's profile of a name replaces the
studio's), says how a DCC starts for this project::

    {"dcc": "maya", "version": ">=2025,<2026",
     "env": {"MAYA_DISABLE_CIP": "1", "STUDIO_TOOLS": "${TIK_PROJECT_ROOT}/tools"},
     "paths": {"PYTHONPATH": ["//server/pipeline/python"]},
     "args": ["-noAutoloadPlugins"]}

The hub resolves the executable with ``version`` (the same constraint the pre-flight's
application version check uses, ``version_constraint``: the metadata's pin first, then the
profile's), starts it with ``launch_environment`` and waits for the DCC to attach: the
DCC's bridge finds ``TIK_HUB_RUNTIME_DIR`` at start, serves its sidecar from that folder,
and the hub, watching the folder, attaches to it on its own.

Standard library only, Python 3.9 syntax: the bridge imports it inside DCCs.
"""

from __future__ import annotations

import os
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "PROFILE_ENV",
    "PROJECT_ENV",
    "RUNTIME_ENV",
    "TASK_ENV",
    "LaunchProfile",
    "check_profile",
    "default_profile",
    "find_profile",
    "handshake_dir",
    "launch_environment",
    "profiles_from",
    "version_constraint",
]

#: What a launched DCC finds in its environment.
PROJECT_ENV = "TIK_PROJECT_ROOT"
TASK_ENV = "TIK_TASK_ID"
#: The folder the DCC serves its sidecar from, the one the launching hub watches.
RUNTIME_ENV = "TIK_HUB_RUNTIME_DIR"
#: The profile it was started with: the pre-flight checks its version constraint.
PROFILE_ENV = "TIK_LAUNCH_PROFILE"

#: Windows reads ``Path`` and ``PATH`` as one variable.
FOLDS_CASE = os.name == "nt"
_FIELDS = ("dcc", "version", "env", "paths", "args", "label")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")


@dataclass(frozen=True)
class LaunchProfile:
    """One way to start a DCC: ``name`` is the setting's key."""

    name: str
    dcc: str
    version: str = ""
    env: dict[str, str] = field(default_factory=dict)
    #: ``{variable: [folders]}``: put ahead of what the variable already holds.
    paths: dict[str, list[str]] = field(default_factory=dict)
    args: tuple[str, ...] = ()
    label: str = ""

    @classmethod
    def from_value(cls, name: str, value: Mapping[str, Any]) -> LaunchProfile:
        checked = check_profile(name, value)
        return cls(
            name,
            checked["dcc"],
            checked.get("version", ""),
            dict(checked.get("env") or {}),
            {k: list(v) for k, v in (checked.get("paths") or {}).items()},
            tuple(checked.get("args") or ()),
            checked.get("label", ""),
        )

    @property
    def title(self) -> str:
        """What a menu shows: the label, else the name."""
        return self.label or self.name

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "dcc": self.dcc,
            "version": self.version,
            "env": dict(self.env),
            "paths": {k: list(v) for k, v in self.paths.items()},
            "args": list(self.args),
            "label": self.label,
        }


def check_profile(name: str, value: Any) -> dict[str, Any]:
    """The stored form of a ``launch`` setting; raises ``ValueError`` saying what is wrong."""
    from tik_manager5.core.dccs import normalise

    where = f"launch profile {name}"
    if not isinstance(value, Mapping):
        raise ValueError(f"{where}: give {{dcc, version, env, paths, args}}")
    unknown = sorted(set(value) - set(_FIELDS))
    if unknown:
        raise ValueError(f"{where}: unknown fields {', '.join(unknown)}")
    dcc = normalise(value.get("dcc"))
    if not dcc:
        raise ValueError(f"{where}: dcc must be one of the DCCs Tik Manager knows")
    out: dict[str, Any] = {"dcc": dcc}
    version = value.get("version") or ""
    if not isinstance(version, str):
        raise ValueError(f"{where}: version must be text like 2025, 2025.* or >=20.5,<21")
    if version.strip():
        from tik_manager5.engine.preflight import VersionSpec

        try:
            VersionSpec.parse(version)
        except ValueError as exc:
            raise ValueError(f"{where}: {exc}") from None
        out["version"] = version.strip()
    env = value.get("env") or {}
    if not isinstance(env, Mapping) or not all(
        isinstance(k, str) and _ENV_NAME.match(k) and isinstance(v, str) for k, v in env.items()
    ):
        raise ValueError(f"{where}: env must be an object of NAME: text")
    if env:
        out["env"] = dict(env)
    paths = value.get("paths") or {}
    if not isinstance(paths, Mapping) or not all(
        isinstance(k, str)
        and _ENV_NAME.match(k)
        and isinstance(v, list)
        and all(isinstance(p, str) for p in v)
        for k, v in paths.items()
    ):
        raise ValueError(f"{where}: paths must be an object of NAME: [folders]")
    cleaned = {k: [p.strip() for p in v if p.strip()] for k, v in paths.items()}
    cleaned = {k: v for k, v in cleaned.items() if v}
    if cleaned:
        out["paths"] = cleaned
    args = value.get("args") or []
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise ValueError(f"{where}: args must be a list of arguments")
    if args:
        out["args"] = list(args)
    label = value.get("label") or ""
    if not isinstance(label, str):
        raise ValueError(f"{where}: label must be text")
    if label.strip():
        out["label"] = label.strip()
    return out


def profiles_from(values: Mapping[str, Any]) -> list[LaunchProfile]:
    """The resolved ``launch`` section as profiles, in its order; a profile that no longer
    reads (a DCC this build does not know) is left out rather than failing the list."""
    out = []
    for name, value in values.items():
        if value is None:
            continue
        try:
            out.append(LaunchProfile.from_value(name, value))
        except ValueError:
            continue
    return out


def find_profile(profiles: Sequence[LaunchProfile], name: str | None) -> LaunchProfile | None:
    return next((p for p in profiles if name and p.name == name), None)


def default_profile(profiles: Sequence[LaunchProfile], dcc: str | None) -> LaunchProfile | None:
    """The profile Open uses for ``dcc``: the one named after it (``maya``), else its first."""
    from tik_manager5.core.dccs import normalise

    wanted = normalise(dcc)
    mine = [p for p in profiles if p.dcc == wanted]
    return next((p for p in mine if p.name == wanted), mine[0] if mine else None)


def version_constraint(
    metadata: Mapping[str, Any], dcc: str, profile: LaunchProfile | None = None
) -> str:
    """The version spec ``dcc`` must match: what the metadata pins (``dcc_versions``, TM4's
    ``<dcc>_version``), else the launch profile's ``version``. The launcher picks the
    executable with it and the pre-flight checks the running DCC against it, so the two
    never disagree. "" when nothing constrains it."""
    from tik_manager5.engine.preflight import pinned_version

    pinned = pinned_version(metadata, dcc)
    if pinned:
        return pinned
    if profile is not None and profile.dcc == str(dcc or "").lower():
        return profile.version
    return ""


def _env_key(env: Mapping[str, str], name: str, fold_case: bool) -> str:
    """The key ``name`` is in ``env``: on Windows variable names ignore case (``Path`` is
    ``PATH``), so an existing key spelled differently is the one meant."""
    if fold_case and name not in env:
        upper = name.upper()
        for key in env:
            if key.upper() == upper:
                return key
    return name


def _expand(text: str, env: Mapping[str, str], fold_case: bool = False) -> str:
    """``$NAME`` and ``${NAME}`` from ``env``; an unknown name stays as written."""

    def one(match: re.Match) -> str:
        name = _env_key(env, match.group(1) or match.group(2), fold_case)
        return env[name] if name in env else match.group(0)

    return _VARIABLE.sub(one, text)


def launch_environment(
    profile: LaunchProfile | None,
    *,
    project_root: str,
    task_id: str | None = None,
    runtime_dir: str | None = None,
    plugin_dirs: Sequence[str] = (),
    base: Mapping[str, str] | None = None,
    pathsep: str = os.pathsep,
    fold_case: bool = FOLDS_CASE,
) -> dict[str, str]:
    """The environment a DCC starts with: ``base`` (this process's), then the project, the
    task, the runtime folder to attach through and the profile's name, then the profile's
    ``env`` (``${TIK_PROJECT_ROOT}``, ``$HOME`` expand) and its ``paths`` ahead of what each
    variable holds. ``plugin_dirs`` go ahead of ``TIK_PLUGIN_PATH``. ``fold_case``
    (Windows): a profile's ``Path`` is the ``PATH`` already there, not a second one."""
    from tik_manager5.plugins.folders import PLUGIN_PATH_ENV

    env = dict(os.environ if base is None else base)
    for name in (TASK_ENV, RUNTIME_ENV, PROFILE_ENV, "TIK_FOCUS_ID"):
        env.pop(name, None)  # never inherit another launch's
    env[PROJECT_ENV] = str(project_root)
    if task_id:
        env[TASK_ENV] = str(task_id)
    if runtime_dir:
        env[RUNTIME_ENV] = str(runtime_dir)
    if profile is not None:
        env[PROFILE_ENV] = profile.name
        for name, value in profile.env.items():
            env[_env_key(env, name, fold_case)] = _expand(value, env, fold_case)
        for name, folders in profile.paths.items():
            ahead = [_expand(f, env, fold_case) for f in folders]
            key = _env_key(env, name, fold_case)
            current = env.get(key, "")
            env[key] = pathsep.join(ahead + ([current] if current else []))
    folders = [d for d in plugin_dirs if d and d.strip()]
    if folders:
        key = _env_key(env, PLUGIN_PATH_ENV, fold_case)
        current = env.get(key, "")
        env[key] = pathsep.join(folders + ([current] if current else []))
    return env


def handshake_dir(dcc: str, token: str | None = None) -> str:
    """A new folder name for one launch's handshake, next to the hub's own discovery file:
    the DCC serves from it and the hub attaches to what appears there."""
    from tik_manager5.sidecar.discovery import discovery_path

    base = os.path.dirname(str(discovery_path()))
    return os.path.join(base, "launch", f"{dcc or 'dcc'}-{token or uuid.uuid4().hex[:12]}")
