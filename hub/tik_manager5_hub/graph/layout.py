"""The publish graph's automatic layout: left to right by depth, top to bottom in run order."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

#: From one column, and from one node in a column, to the next.
COLUMN = 280.0
ROW = 140.0


def automatic_positions(
    order: Sequence[str], parents: Mapping[str, Sequence[str]], *, box: bool
) -> dict[str, tuple[float, float]]:
    """A position for each node of ``order`` (run order), one column right of its deepest
    parent. The scene checks box, when there is one, has the first column to itself, with
    its corner at the origin. A parent not placed yet (the box, a missing step, the closing
    wire of a cycle) does not count."""
    first = 1 if box else 0
    column: dict[str, int] = {}
    filled: dict[int, int] = {}
    out: dict[str, tuple[float, float]] = {}
    for node_id in order:
        at = max((column[p] + 1 for p in parents[node_id] if p in column), default=first)
        column[node_id] = at
        out[node_id] = (at * COLUMN, filled.get(at, 0) * ROW)
        filled[at] = filled.get(at, 0) + 1
    return out


def free_position(
    taken: Sequence[tuple[float, float]], box: tuple[float, float]
) -> tuple[float, float]:
    """Where a node without a place goes: right of the box, below every node there is."""
    return (box[0] + COLUMN, max((y + ROW for _x, y in taken), default=box[1]))
