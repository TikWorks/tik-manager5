"""What a publish workflow is: an ordered list of steps, parsed, checked and hashed.

A workflow file is JSON (``docs/decisions/0006-publish-workflows.md``)::

    {
      "schema_version": 1,
      "name": "model",
      "version": 2,
      "steps": [
        {"id": "ngons", "plugin": "ngons", "kind": "validator"},
        {"id": "source", "plugin": "source", "kind": "extractor"},
        {"id": "alembic", "plugin": "alembic", "after": ["ngons"],
         "when": {"context": "category", "equals": "Animation"}},
        {"id": "abc_check", "plugin": "abc_check", "requires": ["alembic"]}
      ]
    }

A step runs after the step listed before it unless it says ``after`` (a list of
step ids; ``[]`` starts a branch of its own). That is the whole graph: a list in
the artist's head, a graph on disk only where fan-out needs it. ``when`` is at
most one condition: one ``metadata``, ``setting`` or ``context`` key compared
with ``equals`` or ``not_equals``. There is no expression language.

Nothing here knows about plugins. Binding steps to plugin classes, and checking
what they require and produce, is :mod:`tik_manager5.workflows.bind`.

Python 3.9 syntax: the DCC bridge imports this package.
"""

from __future__ import annotations

import heapq
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from tik_manager5.core import canonical
from tik_manager5.core.errors import TikError

__all__ = [
    "SCHEMA_VERSION",
    "DEFAULT_NAME",
    "STEP_KINDS",
    "CONDITION_SOURCES",
    "CONTEXT_KEYS",
    "Problem",
    "WorkflowError",
    "WorkflowConflict",
    "Condition",
    "Step",
    "Workflow",
    "parse_workflow",
    "loads_workflow",
    "check_structure",
    "check_wiring",
    "valid_name",
    "valid_step_id",
    "step_id_for",
]

#: The workflow file layout this engine writes and reads.
SCHEMA_VERSION = 1

#: The workflow a publish uses when nothing selects another.
DEFAULT_NAME = "default"

#: Plugin kinds a step may run. Ingestors bring things in; they are not publish steps.
#: An ``action`` step runs a hook plugin (``tik_manager5.plugins.Hook``, TM5-170): its
#: ``pre`` at that point of the publish, where it may stop it.
STEP_KINDS = ("validator", "extractor", "action")

#: Where a condition reads its value: resolved metadata, the step's merged plugin
#: settings (dotted key), or a fact about the publish.
CONDITION_SOURCES = ("metadata", "setting", "context")
CONTEXT_KEYS = ("category", "name", "dcc")
_OPS = ("equals", "not_equals")

_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_STEP_ID = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_TOP_KEYS = ("schema_version", "name", "label", "description", "version", "dcc", "steps")
_STEP_KEYS = ("id", "plugin", "kind", "after", "when", "requires", "produces", "settings")


def valid_name(name: Any) -> bool:
    """Workflow names are file names: lowercase letters, digits, ``_`` and ``-``."""
    return isinstance(name, str) and bool(_NAME.fullmatch(name))


def valid_step_id(step_id: Any) -> bool:
    return isinstance(step_id, str) and bool(_STEP_ID.fullmatch(step_id))


def step_id_for(plugin_name: str, taken: Sequence[str] = ()) -> str:
    """A valid, unused step id made from a plugin name (``AbcExport`` -> ``abcexport``)."""
    base = re.sub(r"[^a-z0-9_.-]", "_", plugin_name.lower()).lstrip("_.-")[:60] or "step"
    candidate, n = base, 2
    while candidate in taken:
        candidate = f"{base}-{n}"
        n += 1
    return candidate


@dataclass(frozen=True)
class Problem:
    """One thing wrong with a workflow. ``severity`` is ``error`` (it will not run) or
    ``warning`` (it runs, but probably not as meant). ``step`` is the step id, or ""."""

    code: str
    message: str
    step: str = ""
    severity: str = "error"

    @property
    def is_error(self) -> bool:
        return self.severity == "error"

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "step": self.step,
            "severity": self.severity,
        }

    def __str__(self) -> str:
        where = f"step {self.step!r}: " if self.step else ""
        return f"{where}{self.message}"


class WorkflowError(TikError):
    """A workflow cannot be read, or would not run. ``problems`` says why.

    ``reason`` is a fixed word for a caller that handles one refusal apart from the
    others: ``"deleted"``, ``"exists"``, ``"in_use"`` (``users`` lists the places, see
    :func:`tik_manager5.workflows.selection.workflow_users`) or ``"conflict"``."""

    def __init__(
        self,
        message: str,
        problems: Sequence[Problem] = (),
        *,
        reason: str | None = None,
        users: Sequence[Mapping[str, Any]] | None = None,
    ):
        self.problems = list(problems)
        self.reason = reason
        self.users = None if users is None else [dict(user) for user in users]
        errors = [p for p in self.problems if p.is_error]
        if errors:
            message = "{}: {}".format(message, "; ".join(str(p) for p in errors))
        super().__init__(message)


class WorkflowConflict(WorkflowError):
    """The workflow's file is not the one the caller opened: someone else changed it.
    ``hash`` is the content hash of the file as it is now, None when it has errors."""

    def __init__(self, message: str, hash: str | None):
        super().__init__(message, reason="conflict")
        self.hash = hash


@dataclass(frozen=True)
class Condition:
    """``source`` ``key`` ``op`` ``value``: ``metadata mode equals "anim"``."""

    source: str
    key: str
    op: str
    value: Any

    def to_dict(self) -> dict[str, Any]:
        return {self.source: self.key, self.op: self.value}

    def holds(self, actual: Any) -> bool:
        """Equal means same JSON value: 25 equals 25.0, but true never equals 1."""
        if _number(actual) and _number(self.value):
            same = actual == self.value
        else:
            same = type(actual) is type(self.value) and actual == self.value
        return same if self.op == "equals" else not same

    def describe(self) -> str:
        op = "==" if self.op == "equals" else "!="
        return f"{self.source}.{self.key} {op} {json.dumps(self.value)}"


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


@dataclass(frozen=True)
class Step:
    """One step: run ``plugin`` (a validator or extractor) at this point of the workflow.

    ``after`` is None for "after the step before me", or the explicit step ids.
    ``requires`` adds element roles to what the plugin declares it needs; ``produces``
    replaces what the plugin declares it writes. ``settings`` go on top of the
    project's settings for the plugin, for this step only.
    """

    id: str
    plugin: str
    kind: str = ""
    after: tuple[str, ...] | None = None
    when: Condition | None = None
    requires: tuple[str, ...] = ()
    produces: tuple[str, ...] | None = None
    settings: Mapping[str, Any] = field(default_factory=dict, compare=False)
    #: What the artist set for this one publish in the Publish window (TM5-169): applied
    #: last, recorded as ``artist`` in the provenance, never written to the workflow.
    run_settings: Mapping[str, Any] = field(default_factory=dict, compare=False)
    #: Switched off for this one publish: the step is left out and recorded as skipped.
    #: Never written to the workflow.
    off: bool = field(default=False, compare=False)

    def to_dict(self) -> dict[str, Any]:
        """The step as written to disk: only the fields that differ from their default."""
        out: dict[str, Any] = {"id": self.id, "plugin": self.plugin}
        if self.kind:
            out["kind"] = self.kind
        if self.after is not None:
            out["after"] = list(self.after)
        if self.when is not None:
            out["when"] = self.when.to_dict()
        if self.requires:
            out["requires"] = list(self.requires)
        if self.produces is not None:
            out["produces"] = list(self.produces)
        if self.settings:
            out["settings"] = json.loads(json.dumps(dict(self.settings)))
        return out


@dataclass(frozen=True)
class Workflow:
    """A named, versioned list of steps. ``builtin`` marks the engine's own default,
    expanded from the installed plugins rather than read from a file."""

    name: str
    steps: tuple[Step, ...] = ()
    version: int = 1
    label: str = ""
    description: str = ""
    dcc: str = "*"
    builtin: bool = False

    # -- serialization -------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "name": self.name,
            "version": self.version,
            "steps": [s.to_dict() for s in self.steps],
        }
        if self.label:
            out["label"] = self.label
        if self.description:
            out["description"] = self.description
        if self.dcc and self.dcc != "*":
            out["dcc"] = self.dcc
        return out

    def dumps(self) -> str:
        """The file text: two-space indent, sorted keys, steps in order, a final newline.

        The same workflow always gives the same bytes, so a diff shows only real
        changes.
        """
        return json.dumps(self.to_dict(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"

    @property
    def hash(self) -> str:
        """``sha256:<hex>`` of the canonical JSON of :meth:`to_dict`."""
        return canonical.content_hash(self.to_dict())

    # -- graph -----------------------------------------------------------------

    def step(self, step_id: str) -> Step:
        for s in self.steps:
            if s.id == step_id:
                return s
        raise KeyError(step_id)

    def edges(self) -> dict[str, tuple[str, ...]]:
        """Each step id -> the ids it runs after, each once (its ``after``, else the step
        before it)."""
        out: dict[str, tuple[str, ...]] = {}
        previous: str | None = None
        for s in self.steps:
            if s.after is not None:
                out[s.id] = tuple(dict.fromkeys(s.after))
            else:
                out[s.id] = (previous,) if previous is not None else ()
            previous = s.id
        return out

    def order(self) -> list[Step]:
        """Steps in run order: the file's order, moved only as ``after`` edges demand.

        Raises :class:`WorkflowError` when the edges form a cycle or name an unknown step.
        """
        problems = check_structure(self)
        if any(p.is_error for p in problems):
            raise WorkflowError(f"workflow {self.name!r} is not valid", problems)
        return [self.step(i) for i in _topological(self)[0]]

    def ancestors(self) -> dict[str, frozenset[str]]:
        """Each step id -> every step it runs after, directly or through others."""
        edges = self.edges()
        out: dict[str, frozenset[str]] = {}
        for step in self.order():
            found: set[str] = set()
            for parent in edges[step.id]:
                found.add(parent)
                found.update(out[parent])
            out[step.id] = frozenset(found)
        return out


# -- parsing -------------------------------------------------------------------------


def loads_workflow(text: str | bytes, source: str = "") -> tuple[Workflow | None, list[Problem]]:
    """Parse workflow file text. Returns the workflow (None when unusable) and problems."""
    try:
        data = canonical.loads(text)
    except (ValueError, UnicodeDecodeError) as exc:
        where = f"{source}: " if source else ""
        return None, [Problem("invalid_json", f"{where}not valid JSON ({exc})")]
    return parse_workflow(data)


def parse_workflow(data: Any) -> tuple[Workflow | None, list[Problem]]:
    """Read a workflow from its JSON form, collecting every problem rather than the first.

    The workflow comes back whenever its name and step list could be read, so the
    graph checks can run too; steps that could not be read are left out.
    """
    problems: list[Problem] = []
    if not isinstance(data, Mapping):
        return None, [Problem("invalid", "a workflow is a JSON object")]
    unknown = sorted(k for k in data if k not in _TOP_KEYS)
    if unknown:
        problems.append(Problem("unknown_key", "unknown keys {}".format(", ".join(unknown))))
    schema = data.get("schema_version", SCHEMA_VERSION)
    if not isinstance(schema, int) or isinstance(schema, bool) or schema < 1:
        problems.append(Problem("invalid", "schema_version must be a positive integer"))
    elif schema > SCHEMA_VERSION:
        return None, [
            Problem(
                "schema_too_new",
                f"written for workflow schema {schema}; this Tik Manager reads up to "
                f"{SCHEMA_VERSION}",
            )
        ]
    name = data.get("name")
    if not valid_name(name):
        problems.append(
            Problem(
                "invalid_name",
                f"name must be lowercase letters, digits, '_' or '-' (got {name!r})",
            )
        )
        name = None
    version = data.get("version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        problems.append(Problem("invalid", "version must be a positive integer"))
        version = 1
    texts = {}
    for key in ("label", "description", "dcc"):
        value = data.get(key, "")
        if not isinstance(value, str):
            problems.append(Problem("invalid", f"{key} must be text"))
            value = ""
        texts[key] = value
    raw_steps = data.get("steps")
    if not isinstance(raw_steps, list):
        problems.append(Problem("invalid", "steps must be a list"))
        raw_steps = None
    if name is None or raw_steps is None:
        return None, problems
    steps = []
    for index, raw in enumerate(raw_steps):
        step = _parse_step(raw, index, problems)
        if step is not None:
            steps.append(step)
    workflow = Workflow(
        name=name,
        steps=tuple(steps),
        version=version,
        label=texts["label"],
        description=texts["description"],
        dcc=texts["dcc"] or "*",
    )
    return workflow, problems


def _parse_step(raw: Any, index: int, problems: list[Problem]) -> Step | None:
    label = f"step {index + 1}"
    if not isinstance(raw, Mapping):
        problems.append(Problem("invalid_step", f"{label} is not an object"))
        return None
    step_id = raw.get("id")
    if not valid_step_id(step_id):
        problems.append(
            Problem(
                "invalid_step",
                f"{label}: id must be lowercase letters, digits, '_', '.' or '-' (got {step_id!r})",
            )
        )
        return None
    bad = len(problems)

    def problem(code: str, message: str) -> None:
        problems.append(Problem(code, message, step=step_id))

    unknown = sorted(k for k in raw if k not in _STEP_KEYS)
    if unknown:
        problem("unknown_key", "unknown keys {}".format(", ".join(unknown)))
    plugin = raw.get("plugin")
    if not isinstance(plugin, str) or not plugin:
        problem("invalid_step", "plugin must be a plugin name")
    kind = raw.get("kind", "")
    if kind not in ("",) + STEP_KINDS:
        problem("invalid_step", "kind must be one of {}".format(", ".join(STEP_KINDS)))
    after = raw.get("after")
    if after is not None and not _names(after):
        problem("invalid_step", "after must be a list of step ids")
    requires = raw.get("requires", [])
    if not _names(requires):
        problem("invalid_step", "requires must be a list of element roles")
    produces = raw.get("produces")
    if produces is not None and not _names(produces):
        problem("invalid_step", "produces must be a list of element roles")
    settings = raw.get("settings", {})
    if not isinstance(settings, Mapping):
        problem("invalid_step", "settings must be an object")
    when = None
    if raw.get("when") is not None:
        when = _parse_condition(raw["when"], problem)
    if len(problems) > bad and any(p.is_error for p in problems[bad:]):
        return None
    return Step(
        id=step_id,
        plugin=plugin,
        kind=kind,
        after=tuple(after) if after is not None else None,
        when=when,
        requires=tuple(requires),
        produces=tuple(produces) if produces is not None else None,
        settings=dict(settings),
    )


def _names(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) and v for v in value)


def _parse_condition(raw: Any, problem) -> Condition | None:
    shape = (
        'when must be one comparison, e.g. {"metadata": "mode", "equals": "anim"} '
        "(sources: metadata, setting, context; operators: equals, not_equals)"
    )
    if not isinstance(raw, Mapping):
        problem("invalid_condition", shape)
        return None
    sources = [k for k in raw if k in CONDITION_SOURCES]
    ops = [k for k in raw if k in _OPS]
    extra = [k for k in raw if k not in CONDITION_SOURCES and k not in _OPS]
    if len(sources) != 1 or len(ops) != 1 or extra:
        problem("invalid_condition", shape)
        return None
    source, op = sources[0], ops[0]
    key = raw[source]
    if not isinstance(key, str) or not key:
        problem("invalid_condition", f"when.{source} must name a key")
        return None
    if source == "context" and key not in CONTEXT_KEYS:
        problem(
            "invalid_condition",
            "when.context must be one of {} (got {!r})".format(", ".join(CONTEXT_KEYS), key),
        )
        return None
    value = raw[op]
    if isinstance(value, (dict, list)):
        problem("invalid_condition", "when compares with one plain value, not a list or object")
        return None
    return Condition(source, key, op, value)


# -- checks ---------------------------------------------------------------------------


def check_structure(workflow: Workflow) -> list[Problem]:
    """Problems with the graph alone: duplicate ids, unknown or self ``after``, cycles."""
    problems: list[Problem] = []
    seen: set[str] = set()
    for s in workflow.steps:
        if s.id in seen:
            problems.append(Problem("duplicate_step", f"step id {s.id!r} is used twice", s.id))
        seen.add(s.id)
    for s in workflow.steps:
        for parent in s.after or ():
            if parent == s.id:
                problems.append(Problem("cycle", "a step cannot run after itself", s.id))
            elif parent not in seen:
                problems.append(
                    Problem("unknown_step", f"after names {parent!r}, which is not a step", s.id)
                )
    if any(p.is_error for p in problems):
        return problems
    _order, stuck = _topological(workflow)
    if stuck:
        problems.append(
            Problem(
                "cycle",
                "steps {} wait for each other through their after lists".format(
                    ", ".join(repr(s) for s in stuck)
                ),
                stuck[0],
            )
        )
    return problems


def _topological(workflow: Workflow) -> tuple[list[str], list[str]]:
    """Kahn's order, always taking the earliest listed step that is ready. Returns the
    order and the steps left over (on a cycle)."""
    edges = workflow.edges()
    position = {s.id: i for i, s in enumerate(workflow.steps)}
    waiting = {sid: set(parents) for sid, parents in edges.items()}
    children: dict[str, list[str]] = {sid: [] for sid in edges}
    for sid, parents in edges.items():
        for parent in parents:
            children.setdefault(parent, []).append(sid)
    ready = [(position[sid], sid) for sid, parents in waiting.items() if not parents]
    heapq.heapify(ready)
    order: list[str] = []
    while ready:
        _pos, sid = heapq.heappop(ready)
        order.append(sid)
        for child in children.get(sid, ()):
            waiting[child].discard(sid)
            if not waiting[child]:
                heapq.heappush(ready, (position[child], child))
    stuck = [s.id for s in workflow.steps if s.id not in set(order)]
    return order, stuck


def check_wiring(
    workflow: Workflow,
    produces: Mapping[str, tuple[str, ...] | None],
    requires: Mapping[str, tuple[str, ...]],
    conditional: Mapping[str, bool] | None = None,
) -> list[Problem]:
    """Every required role must come from a step that runs before (an ancestor).

    ``produces`` maps step id -> the roles it writes, or None when that is not known
    (a plugin that is not installed here): an unknown producer upstream may satisfy
    a requirement, so it is not reported. ``conditional`` marks steps with a ``when``;
    two unconditional steps writing one role would collide in the publish version.
    """
    problems: list[Problem] = []
    ancestors = workflow.ancestors()
    conditional = conditional or {}
    for step in workflow.order():
        upstream = ancestors[step.id]
        for role in requires.get(step.id, ()):
            if any(role in (produces.get(a) or ()) for a in upstream):
                continue
            if any(produces.get(a) is None for a in upstream):
                continue
            message = f"requires {role!r}, but no step it runs after produces it"
            elsewhere = [
                s.id
                for s in workflow.steps
                if s.id != step.id and s.id not in upstream and role in (produces.get(s.id) or ())
            ]
            if elsewhere:
                message += " ({} produces it: add it to this step's after list)".format(
                    ", ".join(repr(s) for s in elsewhere)
                )
            problems.append(Problem("missing_input", message, step.id))
    writers: dict[str, list[str]] = {}
    for step in workflow.steps:
        for role in produces.get(step.id) or ():
            writers.setdefault(role, []).append(step.id)
    for role, ids in sorted(writers.items()):
        if len(ids) < 2:
            continue
        both = not any(conditional.get(i) for i in ids)
        problems.append(
            Problem(
                "duplicate_role",
                "steps {} all produce element role {!r}{}".format(
                    ", ".join(repr(i) for i in ids),
                    role,
                    "; a publish version holds one element per role"
                    if both
                    else "; make sure their conditions never hold together",
                ),
                ids[-1],
                "error" if both else "warning",
            )
        )
    return problems
