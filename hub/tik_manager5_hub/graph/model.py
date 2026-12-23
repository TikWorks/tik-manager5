"""A publish workflow as the graph shows it: nodes, the scene checks box and wires.

:meth:`Graph.from_document` reads the ``workflow`` object of the sidecar's
``workflows.get``, its layout and the ``plugins`` of ``plugins.catalog``;
:meth:`Graph.to_document` and :meth:`Graph.to_layout` give them back. What is stored is
only which step runs after which: the box and the file wires are worked out from that and
from the element roles the plugins require and produce.

A graph nobody edited gives back the document it was opened from. The first edit puts every
step in run order and writes ``after`` only where it says something (``Graph._arrange``).
Steps that do not wait for each other keep the order of the file. Where a node is drawn
never changes the document, and undo leaves it alone.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from tik_manager5.workflows import Step, Workflow, WorkflowError, parse_workflow
from tik_manager5.workflows.model import CONDITION_SOURCES, Condition, step_id_for
from tik_manager5_hub.graph.layout import automatic_positions, free_position

__all__ = ["BOX", "Graph", "Node", "Wire"]

#: The id wires and the layout use for the scene checks box. Never a step id: those have
#: no ``@``.
BOX = "@scene_checks"

#: The keys of a step and of a workflow that have a place of their own in the model. Every
#: other key is kept as it was.
_STEP_FIELDS = ("id", "plugin", "after", "when", "requires", "settings")
_WORKFLOW_FIELDS = ("name", "label", "description", "version", "dcc", "steps")


@dataclass
class Node:
    """One step of the workflow, with what the catalog says about its plugin."""

    id: str
    plugin: str
    kind: str  # "validator", "extractor" or "action"; "" when neither file nor catalog says
    label: str
    target: str  # what a validator checks: "scene" or "package"; "" for others and unknown
    row: bool  # a row of the scene checks box
    inputs: tuple[str, ...]  # the roles it needs: its plugin's and its own
    needs: tuple[str, ...]  # its own: the step's `requires`
    outputs: tuple[str, ...]  # the roles it writes
    takes_files: bool  # a package validator: it also has the unnamed "files" input
    condition: dict | None  # the step's `when`, as stored
    settings: dict
    dccs: tuple[str, ...]
    known: bool  # the catalog has its plugin
    pos: tuple[float, float]
    extra: dict  # every key of the step the model does not edit


@dataclass(frozen=True)
class Wire:
    """A line between two nodes: a file (``role``) or only an order (``role`` is "")."""

    source: str  # a node id, or BOX
    target: str
    role: str
    direct: bool  # the source is a parent in the file


class Graph:
    """One workflow. Make it with :meth:`from_document`."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.label = ""
        self.description = ""
        self.version = 1
        self.dcc = "*"
        #: Every step, in the file's order: the rows of the box are the first ones.
        self.nodes: list[Node] = []
        #: Where the scene checks box is drawn.
        self.box_pos: tuple[float, float] = (0.0, 0.0)
        #: Node id -> what it runs after, each once, with BOX for the last row. A wire from
        #: BOX stays while the box is empty, and then means nothing.
        self._parents: dict[str, tuple[str, ...]] = {}
        #: Node id -> its step's ``after``, for the steps that say it. The others run after
        #: the step before them.
        self._written: dict[str, tuple[str, ...]] = {}
        #: Node id -> its place among steps with no order between them: the opened file's
        #: order, then the added nodes as they were added.
        self._rank: dict[str, int] = {}
        self._extra: dict[str, Any] = {}
        self._catalog: list[Mapping] = []
        self._undo: list[tuple] = []
        self._redo: list[tuple] = []
        self._mark_clean()

    # -- reading ---------------------------------------------------------------

    @classmethod
    def from_document(
        cls, document: Mapping, layout: Mapping | None, catalog: Sequence[Mapping]
    ) -> Graph:
        """The graph of a workflow document. Raises :class:`ValueError` with the problems'
        text when the engine cannot read it, or when two steps share an id. A cycle or a
        wait for a missing step does open, so that it can be repaired."""
        workflow, problems = parse_workflow(document)
        errors = [str(p) for p in problems if p.is_error]
        if workflow is None or errors:
            raise ValueError("; ".join(errors))
        step_ids = [s.id for s in workflow.steps]
        twice = sorted({i for i in step_ids if step_ids.count(i) > 1})
        if twice:
            raise ValueError("; ".join(f"step id {i!r} is used twice" for i in twice))

        graph = cls(workflow.name)
        graph.label = workflow.label
        graph.description = workflow.description
        graph.version = workflow.version
        graph.dcc = workflow.dcc
        graph._extra = {k: v for k, v in workflow.to_dict().items() if k not in _WORKFLOW_FIELDS}
        graph._catalog = list(catalog)
        graph.nodes = [_node(s, catalog) for s in workflow.steps]
        graph._written = {s.id: s.after for s in workflow.steps if s.after is not None}

        graph._rank = {s.id: i for i, s in enumerate(workflow.steps)}

        edges = workflow.edges()
        rows = _box_rows(graph.nodes, edges)
        for node in graph.nodes[:rows]:
            node.row = True
        last = graph.nodes[rows - 1].id if rows else None
        for node in graph.nodes:
            parents = edges[node.id]
            if not node.row:
                parents = tuple(BOX if p == last else p for p in parents)
            graph._parents[node.id] = parents

        placed = graph._automatic_positions()
        placed.update(_positions(layout))
        graph.box_pos = placed.get(BOX, graph.box_pos)
        for node in graph.nodes:
            if not node.row:
                node.pos = placed[node.id]
        graph._mark_clean()
        return graph

    @property
    def rows(self) -> list[Node]:
        """The scene checks box: its rows, in run order."""
        return [n for n in self.nodes if n.row]

    def node(self, node_id: str) -> Node:
        for node in self.nodes:
            if node.id == node_id:
                return node
        raise KeyError(node_id)

    def parents(self, node_id: str) -> tuple[str, ...]:
        """What the node runs directly after. BOX stands for the scene checks box; a row
        has the row above it. A step the file names but does not have is included."""
        return self._parents[node_id]

    def ancestors(self, node_id: str) -> frozenset[str]:
        """Every step the node runs after, directly or through others, the rows of the box
        by their own ids. It runs after the box when the last row is one of them."""
        return frozenset(self._ancestors(self.node(node_id).id))

    def entry(self, node_id: str) -> Mapping[str, Any] | None:
        """The catalog's entry for the node's plugin: its settings, description and the
        rest. None when the catalog does not have it, or cannot tell which is meant."""
        node = self.node(node_id)
        return _entry(node.plugin, node.kind, self._catalog)

    def condition(self, node_id: str) -> dict[str, Any] | None:
        """When the step runs, as :meth:`set_condition` takes it: ``{source, key, op,
        value}``, or None for always."""
        stored = self.node(node_id).condition
        if stored is None:
            return None
        source = next(k for k in stored if k in CONDITION_SOURCES)
        op = next(k for k in stored if k != source)
        return {"source": source, "key": stored[source], "op": op, "value": stored[op]}

    def wires(self) -> list[Wire]:
        """Every wire of the graph. For each role a node needs, a file wire from the nearest
        step upstream that writes it; for each parent such a wire does not come from, an
        order wire. The order of the rows inside the box is not a wire."""
        nodes = {n.id: n for n in self.nodes}
        rank = {node_id: i for i, node_id in enumerate(self._run_order())}
        out: list[Wire] = []
        for node in self.nodes:
            if node.row:
                continue
            parents = self.parents(node.id)
            upstream = self._ancestors(node.id)
            covered = set()
            for role in node.inputs:
                writers = [i for i in upstream if role in nodes[i].outputs]
                if not writers:
                    continue
                nearest = max(writers, key=rank.__getitem__)
                source = BOX if nodes[nearest].row else nearest
                out.append(Wire(source, node.id, role, source in parents))
                covered.add(source)
            out.extend(
                Wire(p, node.id, "", True)
                for p in parents
                if p not in covered and (p == BOX or p in nodes)
            )
        return out

    def missing_inputs(self) -> dict[str, tuple[str, ...]]:
        """Node id -> the roles it needs that nothing upstream writes. As in the engine's own
        check, a step whose plugin is unknown may write anything, unless it is a validator
        or says what it ``produces``."""
        nodes = {n.id: n for n in self.nodes}
        out = {}
        for node in self.nodes:
            upstream = [nodes[i] for i in self._ancestors(node.id)]
            if any(
                not n.known and n.kind != "validator" and "produces" not in n.extra
                for n in upstream
            ):
                continue
            written = {role for n in upstream for role in n.outputs}
            missing = tuple(role for role in node.inputs if role not in written)
            if missing:
                out[node.id] = missing
        return out

    # -- editing ---------------------------------------------------------------

    def add(
        self,
        plugin: str,
        *,
        kind: str | None = None,
        pos: tuple[float, float] | None = None,
        row: int | None = None,
    ) -> str:
        """Add a step that runs ``plugin``, without wires, and return its id. A scene
        validator goes into the box, at index ``row`` or last, unless it is given a ``pos``.

        ``kind`` is the catalog entry's. Without it a name means what it means in a file: a
        validator or an extractor before an action. Raises :class:`ValueError` when it could
        be either of the first two, :class:`KeyError` when the catalog has no such plugin."""
        kinds = _kinds(plugin, self._catalog) if kind is None else [kind]
        if not kinds:
            raise KeyError(plugin)
        if len(kinds) > 1:
            raise ValueError(f"both a validator and an extractor are called {plugin!r}")
        if _entry(plugin, kinds[0], self._catalog) is None:
            raise KeyError(f"{kind} {plugin}")
        # An id a step already waits for (a missing step) would give the new node a child.
        taken = {n.id for n in self.nodes}.union(*self._parents.values())
        node = _node(Step(step_id_for(plugin, tuple(taken)), plugin, kind=kinds[0]), self._catalog)
        if row is not None:
            _must_be_scene_check(node)
            if pos is not None:
                raise ValueError("give pos or row, not both")
        with self._edit():
            self._parents[node.id] = ()
            self._rank[node.id] = max(self._rank.values(), default=-1) + 1
            if _is_scene_check(node) and pos is None:
                self._insert_row(node, len(self.rows) if row is None else row)
            else:
                node.pos = free_position([n.pos for n in self.nodes if not n.row], self.box_pos)
                if pos is not None:
                    node.pos = _pair(pos)
                self.nodes.append(node)
        return node.id

    def remove(self, node_ids: Iterable[str]) -> None:
        """Remove steps and their wires. What ran after one does not inherit what it waited
        for; the wires of the box stay on the box."""
        gone = {self.node(node_id).id for node_id in node_ids}
        with self._edit():
            self.nodes = [n for n in self.nodes if n.id not in gone]
            self._parents = {
                node_id: tuple(p for p in parents if p not in gone)
                for node_id, parents in self._parents.items()
                if node_id not in gone
            }
            self._rank = {i: rank for i, rank in self._rank.items() if i not in gone}

    def can_connect(self, source: str, target: str) -> str:
        """Why ``target`` cannot be made to run after ``source``, or "" when it can."""
        if target == BOX or self.node(target).row:
            return "Nothing can be wired into the scene checks box: it runs first."
        if source == target:
            return "A step cannot run after itself."
        if source != BOX and self.node(source).row:
            return "A check in the scene checks box has no wires of its own: wire from the box."
        if source in self._parents[target]:
            return "These two are already wired."
        if source != BOX and target in self._ancestors(source):
            return f"{source} already runs after {target}: the steps would wait for each other."
        return ""

    def connect(self, source: str, target: str) -> None:
        """Make ``target`` run after ``source``, a node or BOX. Whether that shows as a file
        wire follows from the roles."""
        refused = self.can_connect(source, target)
        if refused:
            raise ValueError(refused)
        with self._edit():
            self._parents[target] += (source,)

    def disconnect(self, source: str, target: str) -> None:
        """Remove the direct wire between two nodes. ``source`` may be a missing step."""
        if self.node(target).row or source not in self._parents[target]:
            raise ValueError(f"There is no wire from {source} to {target}.")
        with self._edit():
            self._parents[target] = tuple(p for p in self._parents[target] if p != source)

    def move_row(self, node_id: str, index: int) -> None:
        """Move a row of the box so that it is at ``index``."""
        node = self._row(node_id)
        with self._edit():
            self.nodes.remove(node)
            self._insert_row(node, index)

    def to_box(self, node_id: str, index: int) -> None:
        """Make a scene validator's node a row. It no longer waits for anything outside the
        box, and what waited for it waits for the box."""
        node = self.node(node_id)
        _must_be_scene_check(node)
        if node.row:
            raise ValueError(f"{node_id} is already in the scene checks box.")
        with self._edit():
            self.nodes.remove(node)
            self._insert_row(node, index)
            for other, parents in self._parents.items():
                renamed = (BOX if p == node_id else p for p in parents)
                self._parents[other] = tuple(dict.fromkeys(renamed))

    def from_box(self, node_id: str, pos: tuple[float, float]) -> None:
        """Take a row out of the box, as a node without wires. The box keeps its own."""
        node = self._row(node_id)
        with self._edit():
            node.row = False
            node.pos = _pair(pos)
            self._parents[node_id] = ()

    def set_needs(self, node_id: str, roles: Sequence[str]) -> None:
        """Set the roles the step needs besides its plugin's: its ``requires``."""
        node = self.node(node_id)
        if not isinstance(roles, (list, tuple)) or not all(
            isinstance(role, str) and role for role in roles
        ):
            raise ValueError("needs are a list of role names, none of them empty")
        with self._edit():
            node.needs = tuple(dict.fromkeys(roles))
            node.inputs = _inputs(_entry(node.plugin, node.kind, self._catalog), node.needs)

    def set_condition(self, node_id: str, condition: Mapping | None) -> None:
        """Set when the step runs: ``source``, ``key``, ``op`` and ``value``, or None for
        always. Raises :class:`ValueError` for one the engine would not read."""
        node = self.node(node_id)
        stored = None if condition is None else _stored_condition(condition)
        with self._edit():
            node.condition = stored

    def set_settings(self, node_id: str, settings: Mapping) -> None:
        """Set the step's own plugin settings."""
        node = self.node(node_id)
        plain = json.loads(json.dumps(dict(settings)))
        with self._edit():
            node.settings = plain

    def set_info(self, *, label: str | None = None, description: str | None = None) -> None:
        """Set the workflow's label, its description, or both."""
        for key, value in (("label", label), ("description", description)):
            if value is not None and not isinstance(value, str):
                raise ValueError(f"{key} must be text")
        with self._edit():
            if label is not None:
                self.label = label
            if description is not None:
                self.description = description

    def move(self, node_id: str, pos: tuple[float, float]) -> None:
        """Put a node, or the box (BOX), somewhere else. Only the layout changes: this is
        not an undo step."""
        if node_id == BOX:
            self.box_pos = _pair(pos)
            return
        node = self.node(node_id)
        if node.row:
            raise ValueError(f"{node_id} is in the scene checks box, which places it.")
        node.pos = _pair(pos)

    def tidy(self) -> None:
        """Place the box and every node automatically. Like :meth:`move` it changes only
        the layout and is not an undo step."""
        self.box_pos = (0.0, 0.0)
        placed = self._automatic_positions()
        for node in self.nodes:
            if not node.row:
                node.pos = placed[node.id]

    # -- undo and saving -------------------------------------------------------

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> bool:
        """Take back the last edit. False when there is none. The nodes stay where they
        are; one that comes back is where it was when it went."""
        return self._swap(self._undo, self._redo)

    def redo(self) -> bool:
        """Make the last edit taken back again. False when there is none."""
        return self._swap(self._redo, self._undo)

    @property
    def dirty(self) -> bool:
        """Whether the document differs from the one opened or last marked saved."""
        return _text(self.to_document()) != self._clean_document

    @property
    def layout_dirty(self) -> bool:
        """Whether the layout differs from the one opened or last marked saved."""
        return _text(self.to_layout()) != self._clean_layout

    def mark_saved(
        self, version: int, document: Mapping | None = None, layout: Mapping | None = None
    ) -> None:
        """``document`` and ``layout`` are in the files, and the workflow has this
        ``version``. Give what was sent to be saved, so that an edit made meanwhile still
        counts as unsaved; what is left out is taken as the graph has it now."""
        self.version = version
        self._mark_clean(document, layout)

    def _mark_clean(self, document: Mapping | None = None, layout: Mapping | None = None) -> None:
        if document is None:
            document = self.to_document()
        self._clean_document = _text({**document, "version": self.version})
        self._clean_layout = _text(self.to_layout() if layout is None else layout)

    def _state(self) -> tuple:
        """What an edit can change, and undo brings back. The positions in it are only used
        for a node that comes back (:meth:`_swap`)."""
        return (
            self.nodes,
            self._parents,
            self._written,
            self._rank,
            self.label,
            self.description,
        )

    def _set_state(self, state: tuple) -> None:
        (
            self.nodes,
            self._parents,
            self._written,
            self._rank,
            self.label,
            self.description,
        ) = state

    def _swap(self, source: list[tuple], target: list[tuple]) -> bool:
        if not source:
            return False
        placed = {n.id: n.pos for n in self.nodes if not n.row}
        target.append(self._state())
        self._set_state(source.pop())
        # A node that is not on the canvas now keeps the position in its state: that of the
        # moment it left, because the state was put away by the step that took it.
        for node in self.nodes:
            if not node.row:
                node.pos = placed.get(node.id, node.pos)
        return True

    @contextmanager
    def _edit(self) -> Iterator[None]:
        """One undo step. An edit that changes nothing is none, so that setting what is set
        already does not rewrite a hand-written file. One that raises changes nothing."""
        before = copy.deepcopy(self._state())
        try:
            yield
        except BaseException:
            self._set_state(before)
            raise
        if _state_text(self._state()) == _state_text(before):
            return
        self._arrange()
        self._undo.append(before)
        self._redo.clear()

    def _arrange(self) -> None:
        """Put the steps in the order they are written: the rows, then the other nodes in
        run order. Of the nodes that could come next, the first in the opened file does, then
        the first added: the engine's own rule, so an edit never reorders steps it has
        nothing to do with. ``after`` is written where it differs from the step before."""
        rows = self.rows
        for i, row in enumerate(rows):
            self._parents[row.id] = (rows[i - 1].id,) if i else ()
        left = sorted((n for n in self.nodes if not n.row), key=lambda n: self._rank[n.id])
        ordered: list[Node] = []
        while left:
            waiting = {n.id for n in left}
            ready = (n for n in left if waiting.isdisjoint(self._parents[n.id]))
            first = next(ready, None)
            if first is None:  # a cycle, to be repaired
                ordered += left
                break
            ordered.append(first)
            left.remove(first)
        self.nodes = rows + ordered
        self._written = {}
        before: tuple[str, ...] = ()
        for node in self.nodes:
            after = self._after(node.id)
            if after != before:
                self._written[node.id] = after
            before = (node.id,)

    def _insert_row(self, node: Node, index: int) -> None:
        node.row = True
        node.pos = (0.0, 0.0)
        self.nodes.insert(min(max(index, 0), len(self.rows)), node)

    def _row(self, node_id: str) -> Node:
        node = self.node(node_id)
        if not node.row:
            raise ValueError(f"{node_id} is not in the scene checks box.")
        return node

    # -- writing ---------------------------------------------------------------

    def to_document(self) -> dict:
        """The workflow file's JSON, in the engine's canonical form."""
        out: dict[str, Any] = {
            **copy.deepcopy(self._extra),
            "name": self.name,
            "version": self.version,
            "steps": [self._step(node) for node in self.nodes],
        }
        if self.label:
            out["label"] = self.label
        if self.description:
            out["description"] = self.description
        if self.dcc != "*":
            out["dcc"] = self.dcc
        return out

    def to_layout(self) -> dict:
        """The layout file's JSON: where the box (under BOX) and each node are. The rows are
        not in it: the box places them."""
        nodes = {n.id: list(n.pos) for n in self.nodes if not n.row}
        return {"positions": {BOX: list(self.box_pos), **nodes}}

    def _step(self, node: Node) -> dict[str, Any]:
        out: dict[str, Any] = {"id": node.id, "plugin": node.plugin, **copy.deepcopy(node.extra)}
        if node.id in self._written:
            out["after"] = list(self._written[node.id])
        if node.condition is not None:
            out["when"] = dict(node.condition)
        if node.needs:
            out["requires"] = list(node.needs)
        if node.settings:
            out["settings"] = copy.deepcopy(node.settings)
        return out

    # -- the order of the steps ------------------------------------------------

    def _after(self, node_id: str) -> tuple[str, ...]:
        """The step ids the node runs after: its parents, with the last row for BOX."""
        rows = self.rows
        last = (rows[-1].id,) if rows else ()
        out: list[str] = []
        for parent in self._parents[node_id]:
            out.extend(last if parent == BOX else (parent,))
        return tuple(out)

    def _ancestors(self, node_id: str) -> set[str]:
        """Every step the node runs after, itself left out. Unlike the engine's
        ``Workflow.ancestors`` it also answers for a graph with a cycle or a missing step."""
        after = {n.id: self._after(n.id) for n in self.nodes}
        found: set[str] = set()
        waiting = list(after[node_id])
        while waiting:
            step_id = waiting.pop()
            if step_id in after and step_id not in found:
                found.add(step_id)
                waiting.extend(after[step_id])
        return found - {node_id}

    def _run_order(self) -> list[str]:
        """The step ids in the order the engine runs them; the file's order on a cycle."""
        known = {n.id for n in self.nodes}
        steps = tuple(
            Step(n.id, n.plugin, after=tuple(p for p in self._after(n.id) if p in known))
            for n in self.nodes
        )
        try:
            return [s.id for s in Workflow(self.name, steps).order()]
        except WorkflowError:
            return [n.id for n in self.nodes]

    def _automatic_positions(self) -> dict[str, tuple[float, float]]:
        rows = {n.id for n in self.rows}
        order = [i for i in self._run_order() if i not in rows]
        return automatic_positions(order, self._parents, box=bool(rows))


def _kinds(plugin: str, catalog: Sequence[Mapping]) -> list[str]:
    """The kinds a step without a ``kind`` may mean, as the engine looks them up: a validator
    or an extractor, and an action only when there is neither."""
    found = {e["kind"] for e in catalog if e["name"] == plugin}
    return [k for k in ("validator", "extractor") if k in found] or sorted(found)


def _entry(plugin: str, kind: str, catalog: Sequence[Mapping]) -> Mapping[str, Any] | None:
    """The catalog's entry for a step; None when it has none, or cannot tell which."""
    kinds = [kind] if kind else _kinds(plugin, catalog)
    if len(kinds) != 1:
        return None
    entries = (e for e in catalog if e["name"] == plugin and e["kind"] == kinds[0])
    return next(entries, None)


def _inputs(entry: Mapping[str, Any] | None, needs: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys((*(entry or {}).get("requires", ()), *needs)))


def _node(step: Step, catalog: Sequence[Mapping]) -> Node:
    """The node of one step, with its plugin's entry in the catalog when there is one."""
    entry = _entry(step.plugin, step.kind, catalog)
    plugin: Mapping[str, Any] = entry or {}
    kind = step.kind or plugin.get("kind", "")
    target = plugin.get("target", "")
    outputs = step.produces if step.produces is not None else plugin.get("produces", ())
    written = step.to_dict()
    return Node(
        id=step.id,
        plugin=step.plugin,
        kind=kind,
        label=plugin.get("label") or step.plugin,
        target=target,
        row=False,
        inputs=_inputs(entry, step.requires),
        needs=step.requires,
        outputs=tuple(outputs),
        takes_files=kind == "validator" and target == "package",
        condition=written.get("when"),
        settings=written.get("settings", {}),
        dccs=tuple(plugin.get("dccs", ())),
        known=entry is not None,
        pos=(0.0, 0.0),
        extra={k: v for k, v in written.items() if k not in _STEP_FIELDS},
    )


def _is_scene_check(node: Node) -> bool:
    """Whether the node can be a row of the box. A validator nobody knows is taken for one."""
    return node.kind == "validator" and (node.target == "scene" or not node.known)


def _must_be_scene_check(node: Node) -> None:
    if not _is_scene_check(node):
        raise ValueError(
            f"{node.plugin} does not check the scene: the scene checks box is for "
            "validations that do."
        )


def _stored_condition(condition: Mapping) -> dict[str, Any]:
    """A condition as a step's ``when`` holds it, read by the engine's own parser."""
    if set(condition) != {"source", "key", "op", "value"}:
        raise ValueError("a condition has a source, a key, an op and a value")
    when = Condition(**condition).to_dict()
    step = {"id": "step", "plugin": "step", "when": when}
    workflow, problems = parse_workflow({"name": "check", "steps": [step]})
    if workflow is None or problems:
        raise ValueError("; ".join(p.message for p in problems))
    return when


def _pair(pos: Sequence[float]) -> tuple[float, float]:
    x, y = pos
    return (x, y)


def _text(value: Any) -> str:
    """JSON to compare by: unlike ``==`` it tells true from 1."""
    return json.dumps(value, sort_keys=True)


def _state_text(state: tuple) -> str:
    nodes, *rest = state
    return _text([[vars(n) for n in nodes], *rest])


def _box_rows(nodes: Sequence[Node], edges: Mapping[str, tuple[str, ...]]) -> int:
    """How many of the first steps are rows of the scene checks box: the scene validators
    that follow each other from the start, as long as every other step that waits for a row
    waits for the last one. A wire can only leave the box as a whole."""
    count = 0
    for node in nodes:
        before = {nodes[count - 1].id} if count else set()
        if not _is_scene_check(node) or set(edges[node.id]) != before:
            break
        count += 1
    while count > 1:
        inner = {n.id for n in nodes[: count - 1]}
        if not any(inner.intersection(edges[n.id]) for n in nodes[count:]):
            break
        count -= 1
    return count


def _positions(layout: Mapping | None) -> dict[str, tuple[float, float]]:
    """The usable positions of a layout file, which people can edit by hand."""
    positions = (layout or {}).get("positions")
    if not isinstance(positions, Mapping):
        return {}
    return {
        node_id: (pos[0], pos[1])
        for node_id, pos in positions.items()
        if isinstance(pos, (list, tuple)) and len(pos) == 2 and all(_number(v) for v in pos)
    }


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)
