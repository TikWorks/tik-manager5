"""The geometry behind the Maya Overlapping UVs check: touching is not overlapping."""

from __future__ import annotations

from tik_bridge.plugins.maya import _uv_overlap as uv


def quad(face, x, y, size=1.0, flip=False):
    """Two triangles of a square face at ``(x, y)``, as a mesh face triangulates."""
    a, b, c, d = (x, y), (x + size, y), (x + size, y + size), (x, y + size)
    if flip:
        return [(face, (a, c, b)), (face, (a, d, c))]
    return [(face, (a, b, c)), (face, (a, c, d))]


def grid(columns, rows, size, first=0, x=0.0, y=0.0):
    tris, face = [], first
    for i in range(columns):
        for j in range(rows):
            tris += quad(face, x + i * size, y + j * size, size)
            face += 1
    return tris


def test_one_shell_of_neighbours_does_not_overlap():
    assert uv.overlapping(grid(10, 10, 0.1)) == set()


def test_shells_touching_on_an_edge_or_a_corner_do_not_overlap():
    assert uv.overlapping(quad(0, 0, 0) + quad(1, 1, 0)) == set()
    assert uv.overlapping(quad(0, 0, 0) + quad(1, 1, 1)) == set()
    assert uv.overlapping(grid(4, 4, 0.25) + grid(4, 4, 0.25, first=16, x=1.0)) == set()


def test_udim_tiles_and_flipped_faces_do_not_overlap():
    tiles = quad(0, 0, 0) + quad(1, 1, 0, flip=True) + quad(2, 0, 1) + quad(3, 5, 3)
    assert uv.overlapping(tiles) == set()


def test_faces_squashed_to_a_line_do_not_overlap():
    line = [(1, ((0.0, 0.5), (1.0, 0.5), (0.5, 0.5)))]
    assert uv.overlapping(quad(0, 0, 0) + line) == set()


def test_floating_point_noise_on_a_shared_edge_is_not_overlap():
    assert uv.overlapping(quad(0, 0, 0) + quad(1, 1 - 1e-9, 0)) == set()


def test_stacked_and_half_overlapping_shells_overlap():
    assert uv.overlapping(quad(0, 0, 0) + quad(1, 0, 0)) == {0, 1}
    assert uv.overlapping(quad(0, 0, 0) + quad(1, 0.5, 0) + quad(2, 3, 0)) == {0, 1}


def test_a_face_folded_over_its_neighbour_overlaps():
    assert uv.overlapping(quad(0, 0, 0) + quad(1, 0.9, 0)) == {0, 1}


def test_a_small_face_inside_a_big_one_overlaps():
    assert uv.overlapping(quad(0, 0, 0, size=1.0) + quad(1, 0.4, 0.4, size=0.01)) == {0, 1}


def test_shared_area():
    a = ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0))
    assert abs(uv.shared_area(a, a) - 0.5) < 1e-12
    assert abs(uv.shared_area(a, (a[0], a[2], a[1])) - 0.5) < 1e-12
    assert uv.shared_area(a, ((1.0, 0.0), (1.0, 1.0), (0.0, 1.0))) < 1e-12


def test_first_stops_at_one_pair():
    stack = [t for face in range(5) for t in quad(face, 0, 0)]
    assert len(uv.overlapping(stack, first=True)) == 2
    assert uv.overlapping(stack) == set(range(5))


def test_a_big_stack_stays_quick():
    """40,000 faces all on top of each other: each face is found by its first comparison."""
    import time

    stack = [t for face in range(40000) for t in quad(face, 0, 0)]
    started = time.perf_counter()
    assert len(uv.overlapping(stack)) == 40000
    assert time.perf_counter() - started < 20
