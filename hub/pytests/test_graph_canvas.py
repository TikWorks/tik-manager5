"""The publish graph's canvas (TM5-199): it draws a ``Graph`` and edits it with the mouse."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QDropEvent, QImage, QPainter, QPen, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QToolTip

from tik_manager5_hub import theme
from tik_manager5_hub.graph import BOX, Graph
from tik_manager5_hub.views.graph_canvas import PLUGIN_MIME, GraphView

LEFT = Qt.MouseButton.LeftButton
SHIFT = Qt.KeyboardModifier.ShiftModifier


def plugin(kind, name, *, target="", requires=(), produces=()):
    return {
        "kind": kind,
        "name": name,
        "label": name.replace("_", " ").title(),
        "target": target,
        "requires": list(requires),
        "produces": list(produces),
        "dccs": ["maya"],
    }


CATALOG = [
    plugin("validator", "ngons", target="scene"),
    plugin("validator", "names", target="scene"),
    plugin("validator", "scale", target="scene"),
    plugin("validator", "usd_check", target="package", requires=["usd"]),
    plugin("validator", "sizes", target="package"),
    plugin("extractor", "usd", produces=["usd"]),
    plugin("extractor", "alembic", produces=["alembic"]),
    plugin("action", "freeze"),
]
KINDS = {entry["name"]: entry["kind"] for entry in CATALOG}


def step(name, **keys):
    return {"id": name, "plugin": name, "kind": KINDS.get(name, "extractor"), **keys}


def graph_of(*steps, layout=None):
    document = {"schema_version": 1, "name": "model", "version": 1, "steps": list(steps)}
    return Graph.from_document(document, layout, CATALOG)


def sample():
    """Two rows, then USD and Alembic beside each other, and a USD check without wires."""
    return graph_of(
        step("ngons"),
        step("names"),
        step("usd", after=["names"]),
        step("alembic", after=["names"]),
        step("usd_check", after=[]),
        layout={"positions": {"usd_check": [600, 0]}},
    )


class Heard:
    """What the view's signals said."""

    def __init__(self, view):
        self.edited, self.moved, self.picked, self.refused = [], [], [], []
        view.edited.connect(lambda: self.edited.append(True))
        view.moved.connect(lambda: self.moved.append(True))
        view.picked.connect(self.picked.append)
        view.refused.connect(self.refused.append)


@pytest.fixture
def show(qtbot):
    def _show(graph):
        view = GraphView()
        qtbot.addWidget(view)
        view.resize(1200, 700)
        view.show()
        qtbot.waitExposed(view)
        view.set_graph(graph)
        return view, Heard(view)

    return _show


def press(view, scene_pos, modifiers=Qt.KeyboardModifier.NoModifier, button=LEFT):
    QTest.mousePress(view.viewport(), button, modifiers, view.mapFromScene(scene_pos))


def move(view, scene_pos):
    QTest.mouseMove(view.viewport(), view.mapFromScene(scene_pos))


def release(view, scene_pos, button=LEFT):
    at = view.mapFromScene(scene_pos)
    QTest.mouseRelease(view.viewport(), button, Qt.KeyboardModifier.NoModifier, at)


def drag(view, start, end):
    press(view, start)
    move(view, (start + end) / 2)
    move(view, end)
    release(view, end)


def click(view, scene_pos, modifiers=Qt.KeyboardModifier.NoModifier):
    QTest.mouseClick(view.viewport(), LEFT, modifiers, view.mapFromScene(scene_pos))


def centre(view, node_id):
    return view.node_rect(node_id).center()


def key(view, which):
    QTest.keyClick(view, which)


def drawn_wires(view):
    return sorted(
        (i.wire.source, i.wire.target, i.wire.role, i.wire.direct) for i in view.wire_items
    )


def model_wires(graph):
    return sorted((w.source, w.target, w.role, w.direct) for w in graph.wires())


def wire_middle(view, source, target):
    item = next(i for i in view.wire_items if (i.wire.source, i.wire.target) == (source, target))
    return item.path().pointAtPercent(0.5)


def drop(view, name, scene_pos, kind=None):
    mime = QMimeData()
    payload = {"kind": kind or KINDS[name], "name": name}
    mime.setData(PLUGIN_MIME, json.dumps(payload).encode())
    event = QDropEvent(
        QPointF(view.mapFromScene(scene_pos)),
        Qt.DropAction.CopyAction,
        mime,
        LEFT,
        Qt.KeyboardModifier.NoModifier,
    )
    view.dropEvent(event)
    return event


# -- drawing -------------------------------------------------------------------


def test_draws_every_node_row_and_wire(show):
    graph = sample()
    view, _ = show(graph)

    assert set(view.node_items) == {n.id for n in graph.nodes}
    assert [i.node_id for i in view.box_item.rows] == ["ngons", "names"]
    assert drawn_wires(view) == model_wires(graph)
    assert view.node_items["usd_check"].missing == ("usd",)  # a red port
    for wire in view.wire_items:
        ends = wire.path().pointAtPercent(0), wire.path().pointAtPercent(1)
        assert ends[0] == view.port_pos(wire.wire.source, wire.wire.role, True)
        assert ends[1] == view.port_pos(wire.wire.target, wire.wire.role, False)


def test_an_empty_box_is_drawn_beside_the_nodes(show):
    # The automatic layout keeps no column for an empty box; nor may drawing it change the
    # layout, or opening a hand-written file would ask to be saved.
    graph = graph_of(step("usd"))
    view, _ = show(graph)

    assert view.box_item is not None and not view.box_item.rows
    assert not view.node_rect(BOX).intersects(view.node_rect("usd"))
    assert not graph.layout_dirty

    drawn = view.node_rect(BOX).topLeft()
    drop(view, "ngons", centre(view, BOX))
    assert view.node_rect(BOX).topLeft() == drawn == QPointF(*graph.box_pos)


def test_the_condition_reads_as_a_sentence(show):
    graph = sample()
    graph.set_condition(
        "usd", {"source": "metadata", "key": "stage", "op": "not_equals", "value": "blocking"}
    )
    graph.set_condition(
        "ngons", {"source": "context", "key": "dcc", "op": "equals", "value": "maya"}
    )
    view, _ = show(graph)
    assert view.node_items["usd"].condition == "Only when stage is not blocking"
    assert view.node_items["ngons"].condition == "Only when dcc is maya"
    assert view.node_items["alembic"].condition == ""


def test_every_kind_of_node_paints(show):
    graph = graph_of(step("ngons"), step("usd"), step("gone"), step("freeze"), step("sizes"))
    view, _ = show(graph)
    view.set_problems({"usd": ["Broken."], "ngons": ["Broken."]})
    view.set_preview(["usd", "ngons"], ["freeze"])
    view.select(["gone", "sizes"])
    assert not view.grab().isNull()


# -- wires ---------------------------------------------------------------------


def test_drag_from_a_port_connects(show):
    graph = sample()
    view, heard = show(graph)
    drag(view, view.port_pos("usd", "usd", True), centre(view, "usd_check"))

    assert "usd" in graph.parents("usd_check")
    assert heard.edited == [True] and not heard.refused
    assert ("usd", "usd_check", "usd", True) in drawn_wires(view)
    assert view.node_items["usd_check"].missing == ()


def test_the_wire_follows_the_pointer_and_escape_drops_it(show):
    graph = sample()
    view, heard = show(graph)
    target = centre(view, "usd_check")
    press(view, view.port_pos("usd", "usd", True))
    move(view, target)
    end = view.drag_wire.path().pointAtPercent(1)
    assert (end - target).manhattanLength() < 3
    key(view, Qt.Key.Key_Escape)
    assert view.drag_wire is None
    release(view, target)
    assert not heard.edited and not graph.dirty


def test_a_wire_dropped_on_nothing_changes_nothing(show):
    graph = sample()
    view, heard = show(graph)
    drag(view, view.port_pos("usd", "usd", True), QPointF(500, 60))
    assert not heard.edited and not heard.refused and not graph.dirty


def test_a_cycle_is_refused_with_the_reason(show):
    graph = sample()
    graph.connect("usd", "usd_check")
    view, heard = show(graph)
    before = graph.to_document()
    reason = graph.can_connect("usd_check", "usd")
    assert reason
    edge = view.port_pos("usd_check", "", True)
    drag(view, edge, centre(view, "usd"))

    assert heard.refused == [reason]
    assert QToolTip.text() == reason  # what the person sees, at the pointer
    assert not heard.edited
    assert graph.to_document() == before


def test_drag_from_the_box_edge_connects_the_box(show):
    graph = sample()
    view, heard = show(graph)
    drag(view, view.port_pos(BOX, "", True), centre(view, "usd_check"))
    assert graph.parents("usd_check") == (BOX,)
    assert heard.edited == [True]


def test_a_wire_from_an_empty_box_counts_as_an_edit(show):
    # The model keeps such a wire and undoes it, but the document cannot say it.
    graph = graph_of(step("usd"))
    view, heard = show(graph)
    drag(view, view.port_pos(BOX, "", True), centre(view, "usd"))
    assert graph.parents("usd") == (BOX,) and graph.can_undo
    assert heard.edited == [True]

    click(view, wire_middle(view, BOX, "usd"))
    key(view, Qt.Key.Key_Delete)
    assert graph.parents("usd") == () and view.wire_items == []
    assert len(heard.edited) == 2


# -- moving and selecting ------------------------------------------------------


def test_moving_a_node_is_not_an_edit(show):
    graph = sample()
    view, heard = show(graph)
    start, by = centre(view, "usd_check"), QPointF(40, 120)
    drag(view, start, start + by)

    assert heard.moved == [True] and not heard.edited
    assert not graph.dirty and graph.layout_dirty
    x, y = graph.node("usd_check").pos
    assert abs(x - 640) <= 2 and abs(y - 120) <= 2
    assert view.node_rect("usd_check").topLeft() == QPointF(x, y)


def test_moving_takes_the_wires_and_the_whole_selection_along(show):
    graph = sample()
    view, heard = show(graph)
    view.select(["usd", "alembic"])
    before = [graph.node(i).pos for i in ("usd", "alembic")]
    start = centre(view, "usd")
    drag(view, start, start + QPointF(0, 60))
    after = [graph.node(i).pos for i in ("usd", "alembic")]
    assert all(a[1] - b[1] > 50 for a, b in zip(after, before))
    assert heard.moved == [True] and view.selected() == ["usd", "alembic"]
    ends = {w.wire.target: w.path().pointAtPercent(1) for w in view.wire_items}
    assert ends["alembic"] == view.port_pos("alembic", "", False)


def test_moving_the_box(show):
    graph = sample()
    view, heard = show(graph)
    title = view.node_rect(BOX).topLeft() + QPointF(40, 12)
    drag(view, title, title + QPointF(-30, 50))
    assert heard.moved == [True] and abs(graph.box_pos[1] - 50) <= 2


def test_click_shift_click_and_the_rubber_band_select(show):
    view, heard = show(sample())
    click(view, centre(view, "usd"))
    assert view.selected() == ["usd"] and heard.picked == ["usd"]
    click(view, centre(view, "alembic"), SHIFT)
    assert view.selected() == ["usd", "alembic"] and heard.picked[-1] == ""
    click(view, centre(view, "ngons"))
    assert view.selected() == ["ngons"] and heard.picked[-1] == "ngons"
    click(view, QPointF(500, 400))
    assert view.selected() == [] and heard.picked[-1] == ""

    band = view.node_rect("usd").united(view.node_rect("alembic")).adjusted(-15, -15, 15, 15)
    drag(view, band.topLeft(), band.bottomRight())
    assert view.selected() == ["usd", "alembic"]
    # Delete must not take wires nobody pointed at.
    assert not any(w.isSelected() for w in view.wire_items)


# -- deleting ------------------------------------------------------------------


def test_delete_removes_nodes_and_wires(show):
    graph = sample()
    view, heard = show(graph)
    click(view, centre(view, "alembic"))
    key(view, Qt.Key.Key_Delete)
    assert "alembic" not in {n.id for n in graph.nodes} and "alembic" not in view.node_items
    assert heard.edited == [True]

    click(view, wire_middle(view, BOX, "usd"))
    assert view.selected() == []
    key(view, Qt.Key.Key_Backspace)
    assert graph.parents("usd") == ()
    assert view.wire_items == [] and len(heard.edited) == 2

    key(view, Qt.Key.Key_Delete)  # nothing selected
    assert len(heard.edited) == 2


def test_a_wire_that_is_not_in_the_file_says_why_it_stays(show):
    graph = graph_of(step("usd"), step("alembic"), step("usd_check"))
    view, heard = show(graph)
    wire = next(i for i in view.wire_items if i.wire.role == "usd")
    assert not wire.wire.direct
    wire.setSelected(True)
    view.remove_selected()
    assert len(heard.refused) == 1 and "Usd Check" in heard.refused[0]
    assert not heard.edited and not graph.dirty


# -- the library and the box ---------------------------------------------------


def test_drop_a_plugin_adds_a_node_or_a_row(show):
    graph = sample()
    view, heard = show(graph)
    assert drop(view, "sizes", QPointF(500, 300)).isAccepted()
    assert graph.node("sizes").pos[1] > 200 and view.selected() == ["sizes"]
    assert view.node_rect("sizes").contains(QPointF(500, 300))

    drop(view, "scale", view.node_rect("ngons").center() + QPointF(0, 8))
    assert [n.id for n in graph.rows] == ["ngons", "scale", "names"]
    assert len(heard.edited) == 2

    drop(view, "alembic", centre(view, BOX))  # not a scene check
    drop(view, "nobody", QPointF(500, 300), kind="extractor")
    assert len(heard.refused) == 2 and len(heard.edited) == 2


def test_a_drop_selects_only_the_new_node(show):
    graph = sample()
    view, heard = show(graph)
    click(view, wire_middle(view, BOX, "usd"))
    drop(view, "sizes", QPointF(500, 300))
    assert view.selected() == ["sizes"]
    assert not any(i.isSelected() for i in view.wire_items)

    key(view, Qt.Key.Key_Delete)
    assert "sizes" not in view.node_items
    assert graph.parents("usd") == (BOX,)


def test_a_check_of_something_else_than_the_scene_does_not_go_into_the_box(show):
    catalog = [*CATALOG, plugin("validator", "online", target="published")]
    document = {"schema_version": 1, "name": "model", "version": 1}
    document["steps"] = [step("ngons"), {"id": "online", "plugin": "online", "kind": "validator"}]
    graph = Graph.from_document(document, None, catalog)
    view, heard = show(graph)
    drag(view, centre(view, "online"), centre(view, BOX))
    assert [n.id for n in graph.rows] == ["ngons"]
    assert heard.moved == [True] and not heard.edited  # an ordinary move
    assert view.node_rect("online").topLeft() == QPointF(*graph.node("online").pos)


def test_a_check_the_model_keeps_out_of_the_box_goes_back_with_the_reason(show, monkeypatch):
    graph = sample()
    graph.from_box("ngons", (600, 300))
    view, heard = show(graph)

    def to_box(node_id, index):
        raise ValueError("Not this one.")

    monkeypatch.setattr(graph, "to_box", to_box)
    drag(view, centre(view, "ngons"), centre(view, "names"))
    assert heard.refused == ["Not this one."]
    assert not heard.edited and not heard.moved
    assert view.node_rect("ngons").topLeft() == QPointF(600, 300)


def test_a_drop_that_is_not_ours_is_left_alone(show):
    view, heard = show(sample())
    for data in (b"not json", b"[]", b'{"kind": "extractor"}'):
        mime = QMimeData()
        mime.setData(PLUGIN_MIME, data)
        view.dropEvent(
            QDropEvent(
                QPointF(5, 5),
                Qt.DropAction.CopyAction,
                mime,
                LEFT,
                Qt.KeyboardModifier.NoModifier,
            )
        )
    assert not heard.edited and not heard.refused


def test_rows_reorder_and_leave_the_box(show):
    graph = sample()
    view, heard = show(graph)
    below = view.node_rect("names").center() + QPointF(0, 8)
    drag(view, centre(view, "ngons"), below)
    assert [n.id for n in graph.rows] == ["names", "ngons"]
    assert heard.edited == [True]

    drag(view, centre(view, "ngons"), QPointF(150, 300))
    assert [n.id for n in graph.rows] == ["names"]
    assert not graph.node("ngons").row and view.node_rect("ngons").contains(QPointF(150, 300))
    assert len(heard.edited) == 2

    drag(view, centre(view, "ngons"), centre(view, "names") - QPointF(0, 8))
    assert [n.id for n in graph.rows] == ["ngons", "names"]
    assert len(heard.edited) == 3 and not heard.moved


# -- what the editor tells it --------------------------------------------------


def test_refresh_keeps_the_selection_after_undo(show):
    graph = sample()
    view, heard = show(graph)
    new = graph.add("sizes", pos=(600, 300))
    view.refresh()
    view.select([new])
    graph.undo()
    graph.redo()
    view.refresh()
    assert view.selected() == [new]
    assert heard.edited == [True]  # the undo and the redo left nothing new to draw

    graph.undo()
    view.refresh()
    assert view.selected() == [] and heard.picked[-1] == ""
    assert len(heard.edited) == 2
    graph.mark_saved(9)
    view.refresh()
    assert len(heard.edited) == 2


def test_a_value_going_from_1_to_true_counts_as_an_edit(show):
    graph = sample()
    view, heard = show(graph)
    graph.set_settings("usd", {"a": 1})
    view.refresh()
    graph.set_settings("usd", {"a": True})
    view.refresh()
    assert len(heard.edited) == 2


def test_refresh_keeps_a_selected_wire_and_another_graph_does_not(show):
    view, _ = show(sample())
    click(view, wire_middle(view, BOX, "usd"))
    view.refresh()
    chosen = [i.wire for i in view.wire_items if i.isSelected()]
    assert [(w.source, w.target) for w in chosen] == [(BOX, "usd")]

    view.set_graph(sample())
    assert not any(i.isSelected() for i in view.wire_items)


def test_refresh_in_the_middle_of_a_drag_lets_go(show):
    graph = sample()
    view, heard = show(graph)
    start = centre(view, "usd")
    press(view, start)
    move(view, start + QPointF(0, 60))
    graph.remove(["usd"])
    view.refresh()
    release(view, start + QPointF(0, 60))
    assert "usd" not in view.node_items and not heard.moved


def test_preview_problems_and_added_hooks_are_shown(show):
    graph = sample()
    view, heard = show(graph)

    def dimmed():
        return {i for i, item in view.node_items.items() if item.dimmed}

    view.set_preview(["alembic"], ["ngons"])
    assert dimmed() == {"alembic", "ngons"}
    view.refresh()
    assert dimmed() == {"alembic", "ngons"}
    view.set_preview((), ())
    assert dimmed() == set()

    view.set_problems({"usd": ["The setting is wrong."], "gone": ["Not here."]})
    assert view.node_items["usd"].problems == ("The setting is wrong.",)
    assert "The setting is wrong." in view.node_items["usd"].toolTip()
    view.set_problems({})
    assert not view.node_items["usd"].problems and not view.node_items["usd"].toolTip()

    view.set_added(
        [
            {"plugin": "freeze", "label": "Freeze", "stage": "before_extract"},
            {"plugin": "tell", "label": "Tell", "stage": "after_extract"},
        ]
    )
    first, last = view.added_items
    assert first.locked and first.dimmed and last.locked
    drawn = [view.node_rect(i) for i in (BOX, "usd", "alembic", "usd_check")]
    assert first.sceneBoundingRect().right() < min(r.left() for r in drawn)
    assert last.sceneBoundingRect().left() > max(r.right() for r in drawn)
    view.frame_all()
    click(view, first.sceneBoundingRect().center())
    assert view.selected() == [] and not first.isSelected()
    key(view, Qt.Key.Key_Delete)
    assert len(view.added_items) == 2 and not graph.dirty and not heard.edited


def test_a_preview_that_comes_during_a_drag_does_not_break_it(show):
    graph = sample()
    view, heard = show(graph)
    start = centre(view, "usd")
    press(view, start)
    move(view, start + QPointF(0, 60))
    view.set_preview(["usd"], [])
    view.set_problems({"usd": ["Wrong."]})
    view.set_added([{"plugin": "freeze", "label": "Freeze", "stage": "before_extract"}])
    release(view, start + QPointF(0, 60))
    assert heard.moved == [True]


# -- the view ------------------------------------------------------------------


def wheel(view, at, delta):
    view.wheelEvent(
        QWheelEvent(
            QPointF(at),
            QPointF(view.viewport().mapToGlobal(at)),
            QPoint(),
            QPoint(0, delta),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
    )


def test_zoom_stays_in_range_and_f_frames(show):
    view, _ = show(sample())
    at = view.mapFromScene(centre(view, "usd"))
    wheel(view, at, 120)
    assert (view.mapFromScene(centre(view, "usd")) - at).manhattanLength() <= 3
    for _ in range(60):
        wheel(view, at, 120)
    assert view.transform().m11() == pytest.approx(3.0)
    for _ in range(90):
        wheel(view, at, -120)
    assert view.transform().m11() == pytest.approx(0.1)

    key(view, Qt.Key.Key_F)
    shown = view.mapToScene(view.viewport().rect()).boundingRect()
    assert all(shown.contains(view.node_rect(i)) for i in (BOX, "usd", "alembic", "usd_check"))
    assert 0.5 < view.transform().m11() <= 1.0


def test_the_wheel_during_a_drag_keeps_the_node_under_the_pointer(show):
    graph = sample()
    view, _ = show(graph)
    start = centre(view, "usd")
    press(view, start)
    move(view, start + QPointF(0, 60))
    at = view.mapFromScene(start + QPointF(0, 60))
    for _ in range(3):
        wheel(view, at, -120)
    QTest.mouseMove(view.viewport(), at + QPoint(1, 0))
    QTest.mouseRelease(view.viewport(), LEFT, Qt.KeyboardModifier.NoModifier, at)
    assert (centre(view, "usd") - start - QPointF(0, 60)).manhattanLength() < 6


@pytest.mark.parametrize("space", [False, True])
def test_the_middle_mouse_and_space_pan(show, space):
    graph = sample()
    view, heard = show(graph)
    start = centre(view, "usd")
    before = view.mapFromScene(start)
    button = LEFT if space else Qt.MouseButton.MiddleButton
    if space:
        QTest.keyPress(view, Qt.Key.Key_Space)
    QTest.mousePress(view.viewport(), button, Qt.KeyboardModifier.NoModifier, before)
    QTest.mouseMove(view.viewport(), before + QPoint(50, 30))
    QTest.mouseRelease(
        view.viewport(), button, Qt.KeyboardModifier.NoModifier, before + QPoint(50, 30)
    )
    if space:
        QTest.keyRelease(view, Qt.Key.Key_Space)
    assert view.mapFromScene(start) == before + QPoint(50, 30)
    assert not heard.moved and not graph.layout_dirty


class CountingPainter(QPainter):
    """Counts the calls that draw points."""

    calls = 0

    def drawPoint(self, *args):  # noqa: N802 (Qt)
        self.calls += 1
        super().drawPoint(*args)

    def drawPoints(self, *args):  # noqa: N802 (Qt)
        self.calls += 1
        super().drawPoints(*args)


def painted(size, zoom, paint):
    image = QImage(*size, QImage.Format.Format_RGB32)
    painter = CountingPainter(image)
    painter.translate(-137, 53)
    painter.scale(zoom, zoom)
    paint(painter, painter.worldTransform().inverted()[0].mapRect(QRectF(image.rect())))
    painter.end()
    return image, painter.calls


@pytest.mark.parametrize("zoom", [0.5, 0.57, 1.0, 1.15, 3.0])
def test_the_grid_has_a_dot_every_24_units(show, zoom):
    view, _ = show(sample())
    view.resetTransform()
    view.scale(zoom, zoom)

    def dot_by_dot(painter, rect):
        painter.fillRect(rect, QColor(theme.current().background))
        painter.setPen(QPen(QColor(theme.current().border), 1.5))
        for x in range(int(rect.left() // 24), int(rect.right() // 24) + 2):
            for y in range(int(rect.top() // 24), int(rect.bottom() // 24) + 2):
                painter.drawPoint(QPointF(x * 24, y * 24))

    grid, _ = painted((900, 500), zoom, view.drawBackground)
    assert grid == painted((900, 500), zoom, dot_by_dot)[0]


def test_the_grid_of_a_large_window_is_a_few_calls(show):
    view, _ = show(sample())
    view.resetTransform()
    view.scale(0.5, 0.5)
    _, calls = painted((3840, 2160), 0.5, view.drawBackground)
    assert 0 < calls < 100  # for 57,600 dots


def test_the_hub_does_not_load_the_canvas():
    code = (
        "import sys, tik_manager5_hub.main_window, tik_manager5_hub.views.settings_dialog;"
        "print('tik_manager5_hub.views.graph_canvas' in sys.modules)"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)},
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.strip() == "False"
