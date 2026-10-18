"""Which UV triangles really overlap: the geometry behind the Overlapping UVs check.

Maya's ``polyUVOverlap`` is quick but counts faces that only touch: shells laid edge to
edge, shells meeting at a corner, and faces squashed to a line. Its findings are
candidates; two faces overlap only when their UV triangles share real area.

Pure Python (no Maya), so the cloud tests cover it. Python 3.9 syntax: this runs inside
Maya. Skipped by the loader (its name starts with ``_``).
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Sequence, Set, Tuple

Point = Tuple[float, float]
Triangle = Tuple[Point, Point, Point]

#: Shared area, as a share of the smaller triangle, below which two triangles only touch.
RELATIVE = 1e-3
#: Shared area (in UV units) that never counts, whatever the triangles' size.
ABSOLUTE = 1e-12
#: Grid cells across the busiest direction, at most.
MAX_CELLS = 256


def area(points: Sequence[Point]) -> float:
    """Signed area: positive when the points run counter-clockwise."""
    total = 0.0
    for i, (x0, y0) in enumerate(points):
        x1, y1 = points[(i + 1) % len(points)]
        total += x0 * y1 - x1 * y0
    return total / 2.0


def _ccw(triangle: Triangle) -> Triangle:
    """``triangle`` counter-clockwise (a flipped face is still area on the map)."""
    return triangle if area(triangle) >= 0 else (triangle[0], triangle[2], triangle[1])


def shared_area(a: Triangle, b: Triangle) -> float:
    """The area ``a`` and ``b`` cover together (Sutherland-Hodgman: ``a`` clipped by ``b``)."""
    poly: List[Point] = list(_ccw(a))
    clip = _ccw(b)
    for i in range(3):
        start, end = clip[i], clip[(i + 1) % 3]
        out: List[Point] = []
        for j, current in enumerate(poly):
            previous = poly[j - 1]
            s_cur, s_prev = _side(start, end, current), _side(start, end, previous)
            if s_cur >= 0:
                if s_prev < 0:
                    out.append(_cut(previous, current, s_prev, s_cur))
                out.append(current)
            elif s_prev >= 0:
                out.append(_cut(previous, current, s_prev, s_cur))
        poly = out
        if len(poly) < 3:
            return 0.0
    return abs(area(poly))


def _side(start: Point, end: Point, p: Point) -> float:
    """Positive when ``p`` is left of the line from ``start`` to ``end``."""
    return (end[0] - start[0]) * (p[1] - start[1]) - (end[1] - start[1]) * (p[0] - start[0])


def _cut(p: Point, q: Point, sp: float, sq: float) -> Point:
    t = sp / (sp - sq)
    return (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)


def overlaps(a: Triangle, b: Triangle) -> bool:
    """True when ``a`` and ``b`` share more than a sliver of area (their boxes meet)."""
    smaller = min(abs(area(a)), abs(area(b)))
    if smaller <= ABSOLUTE:
        return False  # a face squashed to a line or a point covers no texture
    return shared_area(a, b) > max(ABSOLUTE, RELATIVE * smaller)


def _box(t: Triangle) -> Tuple[float, float, float, float]:
    xs, ys = [p[0] for p in t], [p[1] for p in t]
    return min(xs), min(ys), max(xs), max(ys)


def _boxes_meet(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def overlapping(triangles: Iterable[Tuple[int, Triangle]], first: bool = False) -> Set[int]:
    """The faces (ids paired with their UV triangles) whose triangles overlap another face's.

    Triangles of one face never count against each other. A grid sized to the triangles
    keeps this near linear: only triangles sharing a cell are compared, and a face stops
    looking once it is found, so a stack of faces costs one comparison each. ``first``
    stops at the first overlapping pair (a yes or no is all a check needs).
    """
    items = [(face, t, _box(t)) for face, t in triangles]
    if len(items) < 2:
        return set()
    width = sum(b[2] - b[0] + b[3] - b[1] for _, _, b in items) / (2.0 * len(items))
    extent = max(
        max(b[2] for _, _, b in items) - min(b[0] for _, _, b in items),
        max(b[3] for _, _, b in items) - min(b[1] for _, _, b in items),
    )
    cell = max(width, extent / MAX_CELLS) or 1.0  # one huge triangle cannot fill memory
    grid: Dict[Tuple[int, int], List[int]] = {}
    for index, (_, _, box) in enumerate(items):
        for gx in range(int(box[0] // cell), int(box[2] // cell) + 1):
            for gy in range(int(box[1] // cell), int(box[3] // cell) + 1):
                grid.setdefault((gx, gy), []).append(index)
    found: Set[int] = set()
    for (gx, gy), members in grid.items():
        for one in members:
            face_a, tri_a, box_a = items[one]
            if face_a in found:
                continue
            for other in members:
                face_b, tri_b, box_b = items[other]
                if face_a == face_b or not _boxes_meet(box_a, box_b):
                    continue
                # Compare a pair in one cell only: the one holding their shared box's corner.
                low_x, low_y = max(box_a[0], box_b[0]), max(box_a[1], box_b[1])
                if int(low_x // cell) != gx or int(low_y // cell) != gy:
                    continue
                if overlaps(tri_a, tri_b):
                    found.update((face_a, face_b))
                    if first:
                        return found
                    break
    return found
