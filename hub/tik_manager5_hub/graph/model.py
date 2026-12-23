"""A publish workflow as the graph shows it: nodes, the scene checks box and wires.

:meth:`Graph.from_document` reads the ``workflow`` object of the sidecar's
``workflows.get``, its layout and the ``plugins`` of ``plugins.catalog``;
:meth:`Graph.to_document` and :meth:`Graph.to_layout` give them back. What is stored is
only which step runs after which: the box and the file wires are worked out from that and
from the element roles the plugins require and produce.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from tik_manager5.workflows import Step, Workflow, WorkflowError, parse_workflow
from tik_manager5_hub.graph.layout import automatic_positions

__all__ = ["BOX", "Graph", "Node", "Wire"]

#: The id wires use for the scene checks box. Never a step id: those have no ``@``.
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
        #: Every step, in the file's order.
        self.nodes: list[Node] = []
        #: Node id -> what it runs after, as the file lists it, with BOX for the last row.
        self._parents: dict[str, tuple[str, ...]] = {}
        #: The nodes whose step says ``after``. The others run after the step before them.
        self._explicit: set[str] = set()
        self._extra: dict[str, Any] = {}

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
        graph.nodes = [_node(s, catalog) for s in workflow.steps]
        graph._explicit = {s.id for s in workflow.steps if s.after is not None}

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
        for node in graph.nodes:
            if not node.row:
                node.pos = placed[node.id]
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
        return tuple(dict.fromkeys(self._parents[node_id]))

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
        """The layout file's JSON: where each node is. The rows are not in it: the box
        places them."""
        return {"positions": {n.id: list(n.pos) for n in self.nodes if not n.row}}

    def _step(self, node: Node) -> dict[str, Any]:
        out: dict[str, Any] = {"id": node.id, "plugin": node.plugin, **copy.deepcopy(node.extra)}
        if node.id in self._explicit:
            out["after"] = list(self._after(node.id))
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


def _node(step: Step, catalog: Sequence[Mapping]) -> Node:
    """The node of one step. A step without a ``kind`` has its plugin's, when only one
    plugin has that name."""
    entries = [
        e for e in catalog if e["name"] == step.plugin and (not step.kind or e["kind"] == step.kind)
    ]
    entry = entries[0] if len(entries) == 1 else None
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
        inputs=tuple(dict.fromkeys((*plugin.get("requires", ()), *step.requires))),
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


def _box_rows(nodes: Sequence[Node], edges: Mapping[str, tuple[str, ...]]) -> int:
    """How many of the first steps are rows of the scene checks box: the scene validators
    that follow each other from the start, as long as every other step that waits for a row
    waits for the last one. A wire can only leave the box as a whole."""
    count = 0
    for node in nodes:
        scene = node.kind == "validator" and (node.target == "scene" or not node.known)
        before = {nodes[count - 1].id} if count else set()
        if not scene or set(edges[node.id]) != before:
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
