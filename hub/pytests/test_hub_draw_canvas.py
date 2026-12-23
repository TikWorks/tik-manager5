"""The picture a reviewer draws on (TM5-200): strokes in the engine's shape, in the
picture's own coordinates whatever size it is shown at."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit

from tik_manager5.engine import reviews as engine_reviews
from tik_manager5_hub.views.draw_canvas import DrawCanvas

LEFT = Qt.MouseButton.LeftButton


def _picture() -> QImage:
    image = QImage(640, 360, QImage.Format.Format_RGB32)
    image.fill(QColor("#405060"))
    return image


@pytest.fixture
def canvas(qtbot):
    """A 640x360 picture in an 800x600 widget: shown 800x450, 75 px down."""
    widget = DrawCanvas()
    qtbot.addWidget(widget)
    widget.resize(800, 600)
    widget.set_image(_picture())
    widget.show()
    qtbot.waitUntil(lambda: widget.size() == QSize(800, 600))
    assert widget.picture_rect() == QRectF(0, 75, 800, 450)
    return widget


def _drag(canvas, *points: tuple[int, int]) -> None:
    """Press at the first point, move through the others, release at the last."""
    first, last = QPoint(*points[0]), QPoint(*points[-1])
    QTest.mousePress(canvas, LEFT, pos=first)
    for point in points[1:]:
        QTest.mouseMove(canvas, QPoint(*point))
    QTest.mouseRelease(canvas, LEFT, pos=last)


def _stroke(**changes) -> dict:
    stroke = {"id": "s1", "tool": "pen", "colour": "#3e63dd", "width": 0.01}
    return {**stroke, "points": [[0.25, 0.5], [0.75, 0.5]], **changes}


def test_pen_stroke_is_stored_in_picture_coordinates(canvas):
    changes = []
    canvas.changed.connect(lambda: changes.append(1))
    _drag(canvas, (100, 200), (400, 300), (700, 400))
    (stroke,) = canvas.strokes()
    assert stroke["tool"] == "pen" and stroke["colour"] == DrawCanvas.COLOURS[0]
    assert all(0 <= value <= 1 for point in stroke["points"] for value in point)
    x, y = stroke["points"][0]
    assert abs(x - 100 / 800) < 0.01 and abs(y - (200 - 75) / 450) < 0.01
    x, y = stroke["points"][-1]
    assert abs(x - 700 / 800) < 0.01 and abs(y - (400 - 75) / 450) < 0.01
    assert changes == [1]
    assert engine_reviews._stroke_problem(stroke) is None


def test_a_drag_off_the_picture_stays_inside_it(canvas):
    _drag(canvas, (400, 300), (790, 20), (799, 590))
    (stroke,) = canvas.strokes()
    assert all(0 <= value <= 1 for point in stroke["points"] for value in point)
    assert stroke["points"][-1][1] == 1
    # A press on the bars beside the picture draws nothing.
    _drag(canvas, (400, 30), (400, 60))
    assert len(canvas.strokes()) == 1


def test_strokes_round_trip(canvas):
    drawn = [
        _stroke(),
        _stroke(id="s2", tool="box"),
        _stroke(id="s3", tool="text", text="here", points=[[0.5, 0.5]], width=0.04),
    ]
    canvas.set_strokes(drawn, editable=True)
    assert canvas.strokes() == drawn
    # What it gives is a copy: changing it changes nothing shown.
    canvas.strokes()[0]["points"].clear()
    assert canvas.strokes() == drawn


@pytest.mark.parametrize("tool", ["arrow", "box", "circle"])
def test_a_shape_is_its_two_corners(canvas, tool):
    canvas.set_tool(tool)
    canvas.set_colour(DrawCanvas.COLOURS[2])
    _drag(canvas, (200, 165), (300, 200), (600, 390))
    (stroke,) = canvas.strokes()
    assert stroke["tool"] == tool and stroke["colour"] == DrawCanvas.COLOURS[2]
    assert stroke["points"] == [[0.25, 0.2], [0.75, 0.7]]
    assert engine_reviews._stroke_problem(stroke) is None
    # A click without a drag is no shape.
    _drag(canvas, (100, 100), (100, 100))
    assert len(canvas.strokes()) == 1


def test_text_is_typed_where_it_was_clicked(canvas, qtbot):
    canvas.set_tool("text")
    QTest.mouseClick(canvas, LEFT, pos=QPoint(400, 300))
    field = canvas.findChild(QLineEdit)
    assert field is not None and field.isVisible()
    QTest.keyClicks(field, "push the arc out")
    QTest.keyClick(field, Qt.Key.Key_Return)
    (stroke,) = canvas.strokes()
    assert stroke["tool"] == "text" and stroke["text"] == "push the arc out"
    assert stroke["points"] == [[0.5, 0.5]]
    assert engine_reviews._stroke_problem(stroke) is None
    # Escape, or nothing typed, leaves no stroke.
    QTest.mouseClick(canvas, LEFT, pos=QPoint(200, 200))
    QTest.keyClicks(canvas.findChild(QLineEdit), "no")
    QTest.keyClick(canvas.findChild(QLineEdit), Qt.Key.Key_Escape)
    QTest.mouseClick(canvas, LEFT, pos=QPoint(200, 200))
    QTest.keyClick(canvas.findChild(QLineEdit), Qt.Key.Key_Return)
    assert len(canvas.strokes()) == 1


def test_eraser_removes_the_whole_stroke(canvas):
    _drag(canvas, (100, 200), (400, 200), (700, 200))
    _drag(canvas, (100, 400), (400, 400), (700, 400))
    assert len(canvas.strokes()) == 2
    kept = canvas.strokes()[1]
    canvas.set_tool("eraser")
    QTest.mouseClick(canvas, LEFT, pos=QPoint(300, 300))  # between the two
    assert len(canvas.strokes()) == 2
    QTest.mouseClick(canvas, LEFT, pos=QPoint(250, 202))  # on the first, anywhere along it
    assert canvas.strokes() == [kept]


def test_undo(canvas):
    _drag(canvas, (100, 200), (700, 200))
    _drag(canvas, (100, 400), (700, 400))
    first, second = canvas.strokes()
    canvas.undo()
    assert canvas.strokes() == [first]
    # An erased stroke comes back too.
    canvas.set_tool("eraser")
    QTest.mouseClick(canvas, LEFT, pos=QPoint(400, 200))
    assert canvas.strokes() == []
    canvas.undo()
    assert canvas.strokes() == [first]
    canvas.clear()
    assert canvas.strokes() == []
    canvas.undo()
    assert canvas.strokes() == [first]
    canvas.undo()
    canvas.undo()  # nothing left to undo
    assert canvas.strokes() == []


def test_burned_is_the_picture_size_and_differs_from_the_plain_picture(canvas):
    plain = canvas.burned()
    assert plain.size() == QSize(640, 360)
    assert plain == _picture().convertToFormat(plain.format())
    canvas.set_strokes([_stroke()], editable=True)
    burned = canvas.burned()
    assert burned.size() == QSize(640, 360)
    assert burned != plain
    # The stroke is where it says, in its colour, and the picture is left as it was.
    assert burned.pixelColor(320, 180).name() == "#3e63dd"
    assert burned.pixelColor(320, 60).name() == "#405060"
    assert canvas.burned() == burned
    canvas.set_image(None)
    assert canvas.burned().isNull()


def test_read_only_strokes_cannot_be_erased(canvas):
    shown = [_stroke()]
    canvas.set_strokes(shown, editable=False)
    assert canvas.strokes() == []  # nothing here is the reviewer's own drawing
    assert canvas.shown_strokes() == shown
    canvas.set_tool("eraser")
    QTest.mouseClick(canvas, LEFT, pos=QPoint(400, 300))  # on it
    canvas.undo()
    canvas.clear()
    assert canvas.shown_strokes() == shown
    # The reviewer draws over it, and only that is theirs to save or erase.
    canvas.set_tool("pen")
    _drag(canvas, (100, 200), (700, 200))
    (own,) = canvas.strokes()
    assert canvas.shown_strokes() == [*shown, own]
    assert canvas.burned().pixelColor(320, 180).name() == "#405060"
    canvas.set_strokes([], editable=False)
    assert canvas.shown_strokes() == [own]


def test_nothing_is_drawn_without_a_picture(canvas):
    canvas.set_image(None)
    canvas.set_message("The preview file is missing.")
    _drag(canvas, (100, 200), (700, 200))
    assert canvas.strokes() == []
    assert canvas.message() == "The preview file is missing."


def test_tools_are_the_engines_and_the_eraser(canvas):
    assert DrawCanvas.TOOLS == (*engine_reviews.TOOLS, "eraser")
    with pytest.raises(ValueError):
        canvas.set_tool("spray")
    with pytest.raises(ValueError):
        canvas.set_colour("red")


def test_the_canvas_says_when_a_stroke_starts_and_ends(canvas):
    said = []
    canvas.pressed.connect(lambda: said.append(("pressed", canvas.is_drawing())))
    canvas.settled.connect(lambda: said.append(("settled", canvas.is_drawing())))
    box = canvas.picture_rect().toRect()
    QTest.mousePress(canvas, LEFT, pos=box.center())
    assert said == [("pressed", False)] and canvas.is_drawing()
    QTest.mouseRelease(canvas, LEFT, pos=box.center() + QPoint(40, 0))
    assert said[1:] == [("settled", False)] and len(canvas.strokes()) == 1
    # A text field is open until its text is kept or dropped.
    canvas.set_tool("text")
    QTest.mouseClick(canvas, LEFT, pos=box.center())
    assert canvas.is_drawing()
    field = canvas.findChild(QLineEdit, "draw_text")
    QTest.keyClicks(field, "arc")
    QTest.keyClick(field, Qt.Key.Key_Return)
    assert not canvas.is_drawing() and said[-1] == ("settled", False)
    assert canvas.strokes()[-1]["text"] == "arc"


def test_read_only_strokes_leave_a_stroke_being_drawn_alone(canvas):
    box = canvas.picture_rect().toRect()
    QTest.mousePress(canvas, LEFT, pos=box.center())
    canvas.set_strokes([], editable=False)
    QTest.mouseRelease(canvas, LEFT, pos=box.center() + QPoint(40, 0))
    assert len(canvas.strokes()) == 1


def test_finish_keeps_what_is_being_drawn(canvas):
    box = canvas.picture_rect().toRect()
    QTest.mousePress(canvas, LEFT, pos=box.center())
    QTest.mouseMove(canvas, box.center() + QPoint(40, 0))
    canvas.finish()
    assert len(canvas.strokes()) == 1 and not canvas.is_drawing()
    QTest.mouseRelease(canvas, LEFT, pos=box.center() + QPoint(60, 0))
    assert len(canvas.strokes()) == 1


def test_removed_strokes_do_not_come_back_with_undo(canvas):
    box = canvas.picture_rect().toRect()
    for down in (0, 40):
        QTest.mousePress(canvas, LEFT, pos=box.center() + QPoint(0, down))
        QTest.mouseRelease(canvas, LEFT, pos=box.center() + QPoint(40, down))
    first, second = canvas.strokes()
    canvas.remove_strokes({first["id"]})
    assert canvas.strokes() == [second]
    canvas.undo()
    assert canvas.strokes() == []
    canvas.undo()
    assert canvas.strokes() == []
