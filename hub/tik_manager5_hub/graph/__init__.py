"""The publish graph (TM5-199): a workflow file as nodes, rows and wires.

Design: ``docs/design/publish-graph.md``, "The graph". This package is plain Python and
never imports Qt; the canvas that draws the graph only calls :class:`Graph`.
"""

from __future__ import annotations

from tik_manager5_hub.graph.model import BOX, Graph, Node, Wire

__all__ = ["BOX", "Graph", "Node", "Wire"]
