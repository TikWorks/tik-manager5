"""The publish graph's canvas (TM5-199): draws a :class:`Graph` and edits it with the mouse.

The model is the only copy of the structure. The view reads ``nodes``, ``rows`` and
``wires()`` into items, turns a gesture into one call on the model, and draws again
(:meth:`GraphView.refresh`). Items know their node by its id only: the model replaces its
``Node`` objects on undo and redo.

The items only paint and answer where their ports are; :class:`GraphView` handles the mouse.
Nothing is animated, and nothing runs while the mouse is still.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetricsF,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsScene,
    QGraphicsView,
    QToolTip,
)

from tik_manager5_hub import theme
from tik_manager5_hub.graph.layout import COLUMN
from tik_manager5_hub.graph.model import BOX, Graph, Node, Wire
from tik_manager5_hub.views.dcc_icons import dcc_logo

__all__ = ["PLUGIN_MIME", "GraphView"]

#: What a plugin dragged from the library carries: JSON ``{"kind": ..., "name": ...}``.
PLUGIN_MIME = "application/x-tik-publish-plugin"

#: Sizes, in scene units. A node with two ports and a condition fits in the automatic
#: layout's row.
WIDTH = 210.0
HEADER = 46.0
PORT = 19.0
ROW = 26.0
CHIP = 20.0
DOT = 4.5
LOGO = 14.0
#: How near a port or a right edge the mouse must be to start a wire.
REACH = 10.0
ZOOM = (0.1, 3.0)
GRID = 24
#: The background's dots are drawn a square block of this many a side at a time.
BLOCK = 32
DOTS = QPolygonF([QPointF(x * GRID, y * GRID) for x in range(BLOCK) for y in range(BLOCK)])
#: How far one can pan past the graph.
MARGIN = 20000.0

TAGS = {"validator": "validation", "extractor": "extract", "action": "action"}


def _condition_text(condition: Mapping | None) -> str:
    if condition is None:
        return ""
    value = condition["value"]
    shown = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    verb = "is" if condition["op"] == "equals" else "is not"
    return f"Only when {condition['key']} {verb} {shown or 'empty'}"


def _font(pixels: int, bold: bool = False) -> QFont:
    font = QFont()
    font.setPixelSize(pixels)
    if bold:
        font.setWeight(QFont.Weight.DemiBold)
    return font


def _text(
    painter: QPainter,
    rect: QRectF,
    text: str,
    colour: str,
    *,
    pixels: int = 13,
    bold: bool = False,
    align: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft,
) -> None:
    """One line of text, cut with an ellipsis where it does not fit."""
    font = _font(pixels, bold)
    painter.setFont(font)
    painter.setPen(QColor(colour))
    # The spare unit keeps rounding from cutting a text that fits.
    shown = QFontMetricsF(font).elidedText(text, Qt.TextElideMode.ElideRight, rect.width() + 1)
    painter.drawText(rect, align | Qt.AlignmentFlag.AlignVCenter, shown)


def _logos(
    painter: QPainter, right: float, middle: float, dccs: Sequence[str], dimmed: bool
) -> float:
    """The DCCs' logos, ending at ``right``: four, then how many more. Returns their left."""
    logos = [logo for logo in map(dcc_logo, dccs) if logo is not None]
    most = 5
    shown = logos if len(logos) <= most else logos[: most - 1]
    if len(logos) > len(shown):
        rest = QRectF(right - 20, middle - 8, 20, 16)
        colour = theme.current().muted
        right_edge = Qt.AlignmentFlag.AlignRight
        _text(painter, rest, f"+{len(logos) - len(shown)}", colour, pixels=11, align=right_edge)
        right -= 24
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.setOpacity(0.35 if dimmed else 1.0)
    for logo in reversed(shown):
        right -= LOGO
        target = QRectF(right, middle - LOGO / 2, LOGO, LOGO)
        painter.drawPixmap(target, logo, QRectF(logo.rect()))
        right -= 4
    painter.restore()
    return right


def _dot(painter: QPainter, at: QPointF, colour: str) -> None:
    painter.setPen(QPen(QColor(theme.current().background), 1.5))
    painter.setBrush(QColor(colour))
    painter.drawEllipse(at, DOT, DOT)


class _Block(QGraphicsItem):
    """What a node, a row and the box share: an id, a size, and what the editor says of it."""

    def __init__(self, node_id: str, parent: QGraphicsItem | None = None) -> None:
        super().__init__(parent)
        self.node_id = node_id
        self.height = 0.0
        self.dimmed = False
        self.problems: tuple[str, ...] = ()
        self.missing: tuple[str, ...] = ()
        self._why_dimmed = ""

    def body(self) -> QRectF:
        return QRectF(0, 0, WIDTH, self.height)

    def boundingRect(self) -> QRectF:  # noqa: N802 (Qt)
        return self.body().adjusted(-7, -4, 7, 4)

    def set_dimmed(self, why: str) -> None:
        self.dimmed, self._why_dimmed = bool(why), why
        self._tell()

    def set_problems(self, problems: Sequence[str]) -> None:
        self.problems = tuple(problems)
        self._tell()

    def _tell(self) -> None:
        """Tooltip and repaint."""
        lines = list(self.problems)
        lines += [f"Nothing that runs before this writes {role}." for role in self.missing]
        if self._why_dimmed:
            lines.append(self._why_dimmed)
        self.setToolTip("\n".join(lines))
        self.update()

    def _frame(self, painter: QPainter, edge: str) -> None:
        """The body: its fill, its outline by state, and the coloured left edge."""
        colours = theme.current()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        outline, width = colours.border, 1.0
        if self.problems:
            outline, width = colours.danger, 2.0
        elif self.isSelected():
            outline, width = colours.accent, 2.0
        painter.setPen(QPen(QColor(outline), width))
        painter.setBrush(QColor(colours.surface if self.dimmed else colours.surface_alt))
        painter.drawRoundedRect(self.body(), 2, 2)
        if self.problems and self.isSelected():
            painter.setPen(QPen(QColor(colours.accent), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self.body().adjusted(-3, -3, 3, 3), 3, 3)
        painter.fillRect(QRectF(1, 1, 3, self.height - 2), QColor(edge))


class NodeItem(_Block):
    """One step, or with ``locked`` a hook the engine adds by itself."""

    def __init__(
        self,
        node: Node,
        condition: str = "",
        missing: Sequence[str] = (),
        *,
        locked: bool = False,
    ) -> None:
        super().__init__(node.id)
        self.locked = locked
        self.condition = condition
        self.missing = tuple(missing)
        self.label = node.label
        self.kind = node.kind
        self.known = node.known
        self.dccs = node.dccs
        #: The roles on each side, top to bottom; "" is the "files" input.
        self.inputs = (*(("",) if node.takes_files else ()), *node.inputs)
        self.outputs = node.outputs
        ports = max(len(self.inputs), len(self.outputs))
        self.height = HEADER + (ports * PORT + 8 if ports else 0)
        self.setPos(*node.pos)
        self.setZValue(1)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, not locked)
        self._tell()

    def port(self, role: str, output: bool) -> QPointF:
        """Where a wire of ``role`` meets the node. A role without a port of its own, and
        the order edge, are on the header's side."""
        roles = self.outputs if output else self.inputs
        x = WIDTH if output else 0.0
        if role in roles:
            return QPointF(x, HEADER + 4 + (roles.index(role) + 0.5) * PORT)
        return QPointF(x, HEADER / 2)

    def source_at(self, at: QPointF) -> str | None:
        """The role a wire dragged from ``at`` starts at, "" for the order edge; None when
        ``at`` is not on the right edge."""
        if self.locked or at.x() < WIDTH - REACH or not 0 <= at.y() <= self.height:
            return None
        near = (r for r in self.outputs if abs(self.port(r, True).y() - at.y()) <= PORT / 2)
        return next(near, "")

    def _chip(self) -> QRectF:
        return QRectF(0, self.height + 4, WIDTH, CHIP)

    def boundingRect(self) -> QRectF:  # noqa: N802 (Qt)
        rect = super().boundingRect()
        return rect.united(self._chip().adjusted(-1, -1, 1, 1)) if self.condition else rect

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addRect(self.body().adjusted(-DOT, 0, DOT, 0))
        if self.condition:
            path.addRect(self._chip())
        return path

    def paint(self, painter: QPainter, option, widget=None) -> None:
        colours = theme.current()
        edges = {"validator": colours.accent, "extractor": colours.contrast}
        self._frame(painter, colours.stale if self.dimmed else edges.get(self.kind, colours.muted))
        ink = colours.stale if self.dimmed else colours.text
        _text(painter, QRectF(12, 5, WIDTH - 22, 19), self.label, ink, bold=True)

        middle, left = 33.0, WIDTH - 10
        if self.known:
            left = _logos(painter, left, middle, self.dccs, self.dimmed)
        else:
            tag = QRectF(WIDTH - 100, middle - 8, 90, 16)
            right_edge = Qt.AlignmentFlag.AlignRight
            _text(painter, tag, "not installed", colours.warning, pixels=11, align=right_edge)
            left = tag.left()
        tag = "Added automatically" if self.locked else TAGS.get(self.kind, "")
        rect = QRectF(12, middle - 8, left - 16, 16)
        _text(painter, rect, tag, colours.stale if self.dimmed else colours.muted, pixels=11)

        if self.inputs or self.outputs:
            painter.setPen(QPen(QColor(colours.border), 1))
            painter.drawLine(QPointF(5, HEADER), QPointF(WIDTH - 1, HEADER))
        # Half the width each, unless the other side has nothing on that line.
        for output, roles, others in (
            (False, self.inputs, self.outputs),
            (True, self.outputs, self.inputs),
        ):
            for i, role in enumerate(roles):
                self._port(painter, role, output, alone=i >= len(others))
        if not self.locked:
            # Where an order wire starts.
            painter.setPen(QPen(QColor(colours.muted), 1.2))
            painter.setBrush(QColor(colours.surface_alt))
            painter.drawEllipse(self.port("", True), 3, 3)
        if self.condition:
            chip = self._chip()
            painter.setPen(QPen(QColor(colours.border if self.dimmed else colours.warning), 1))
            painter.setBrush(QColor(colours.surface if self.dimmed else colours.warning_soft))
            painter.drawRoundedRect(chip, 2, 2)
            ink = colours.stale if self.dimmed else colours.warning
            inner = chip.adjusted(8, 0, -8, 0)
            _text(painter, inner, self.condition, ink, pixels=11)

    def _port(self, painter: QPainter, role: str, output: bool, *, alone: bool) -> None:
        colours = theme.current()
        missing = not output and role in self.missing
        colour = colours.danger if missing else colours.contrast if role else colours.muted
        if self.dimmed and not missing:
            colour = colours.stale
        at = self.port(role, output)
        width = WIDTH - 24 if alone else WIDTH / 2 - 16
        left = WIDTH - 12 - width if output else 12
        rect = QRectF(left, at.y() - PORT / 2, width, PORT)
        align = Qt.AlignmentFlag.AlignRight if output else Qt.AlignmentFlag.AlignLeft
        ink = colour if missing or self.dimmed else colours.muted
        _text(painter, rect, role or "files", ink, pixels=12, align=align)
        _dot(painter, at, colour)


class RowItem(_Block):
    """One scene check, a child of the box, which places it."""

    def __init__(self, node: Node, condition: str, missing: Sequence[str], box: BoxItem) -> None:
        super().__init__(node.id, box)
        self.condition = condition
        self.missing = tuple(missing)
        self.label = node.label
        self.known = node.known
        self.dccs = node.dccs
        self.height = ROW + (CHIP - 2 if condition else 0)
        self.floating = False  # being dragged
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self._tell()

    def body(self) -> QRectF:
        return QRectF(5, 0, WIDTH - 6, self.height)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        colours = theme.current()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        outline = colours.danger if self.problems else colours.accent if self.isSelected() else ""
        if outline or self.floating:
            painter.setPen(QPen(QColor(outline or colours.border), 1.5))
            painter.setBrush(QColor(colours.hover))
            painter.drawRoundedRect(self.body().adjusted(1, 1, -2, -1), 2, 2)
        left = WIDTH - 10
        if self.known:
            left = _logos(painter, left, ROW / 2, self.dccs, self.dimmed)
        else:
            tag = QRectF(WIDTH - 90, 0, 80, ROW)
            right_edge = Qt.AlignmentFlag.AlignRight
            _text(painter, tag, "not installed", colours.warning, pixels=11, align=right_edge)
            left = tag.left()
        ink = colours.stale if self.dimmed else colours.text
        _text(painter, QRectF(12, 0, left - 16, ROW), self.label, ink)
        if self.condition:
            rect = QRectF(12, ROW - 4, WIDTH - 24, CHIP - 2)
            ink = colours.stale if self.dimmed else colours.warning
            _text(painter, rect, self.condition, ink, pixels=11)
        if self.missing:
            _dot(painter, QPointF(0, ROW / 2), colours.danger)


class BoxItem(_Block):
    """The scene checks box and its rows."""

    def __init__(self) -> None:
        super().__init__(BOX)
        self.rows: list[RowItem] = []
        self._gap: int | None = None  # where a dragged check would land
        self.setZValue(1)
        self.place_rows()

    def place_rows(self) -> None:
        self.prepareGeometryChange()
        y = HEADER
        for row in self.rows:
            row.setPos(0, y)
            y += row.height
        self.height = y + (6 if self.rows else 40)

    def index_at(self, y: float, moving: str = "") -> int:
        """The index a check dropped at ``y`` gets, among the rows other than ``moving``."""
        others = [r for r in self.rows if r.node_id != moving]
        return sum(r.y() + r.height / 2 < y for r in others)

    def show_gap(self, index: int | None, moving: str = "") -> None:
        """Mark where a check would land; None clears."""
        if index is not None and moving:
            # In rows as drawn, the dragged one's own place included.
            index += index >= next(i for i, r in enumerate(self.rows) if r.node_id == moving)
        if index != self._gap:
            self._gap = index
            self.update()

    def port(self, role: str, output: bool) -> QPointF:
        return QPointF(WIDTH if output else 0.0, HEADER / 2)

    def source_at(self, at: QPointF) -> str | None:
        on_edge = at.x() >= WIDTH - REACH and 0 <= at.y() <= self.height
        return "" if on_edge else None

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addRect(self.body().adjusted(0, 0, DOT, 0))
        return path

    def paint(self, painter: QPainter, option, widget=None) -> None:
        colours = theme.current()
        self._frame(painter, colours.accent)
        _text(painter, QRectF(12, 5, WIDTH - 22, 19), "Scene checks", colours.text, bold=True)
        count = len(self.rows)
        tag = f"{count} validation{'s' * (count != 1)}, top to bottom" if count else "validation"
        _text(painter, QRectF(12, 25, WIDTH - 22, 16), tag, colours.muted, pixels=11)
        painter.setPen(QPen(QColor(colours.border), 1))
        painter.drawLine(QPointF(5, HEADER), QPointF(WIDTH - 1, HEADER))
        if not self.rows:
            hint = QRectF(12, HEADER + 7, WIDTH - 22, 26)
            painter.setPen(QPen(QColor(colours.stale), 1, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(hint)
            centre = Qt.AlignmentFlag.AlignHCenter
            _text(painter, hint, "Drop a scene check here", colours.muted, pixels=12, align=centre)
        painter.setPen(QPen(QColor(colours.muted), 1.2))
        painter.setBrush(QColor(colours.surface_alt))
        painter.drawEllipse(self.port("", True), 3, 3)
        if self._gap is not None:
            y = HEADER + 1 + sum(r.height for r in self.rows[: self._gap])
            painter.setPen(QPen(QColor(colours.accent), 2))
            painter.drawLine(QPointF(8, y), QPointF(WIDTH - 6, y))


class WireItem(QGraphicsPathItem):
    """A wire of the model, or without one the wire being dragged."""

    def __init__(self, wire: Wire | None, *, file: bool) -> None:
        super().__init__()
        self.wire = wire
        self.file = file
        if wire is None:
            self.setZValue(3)
        else:
            self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
            if wire.role:
                self.setToolTip(wire.role)

    def join(self, start: QPointF, end: QPointF) -> None:
        reach = max(abs(end.x() - start.x()) / 2, 40.0)
        path = QPainterPath(start)
        path.cubicTo(start + QPointF(reach, 0), end - QPointF(reach, 0), end)
        self.setPath(path)

    def boundingRect(self) -> QRectF:  # noqa: N802 (Qt)
        return self.path().boundingRect().adjusted(-7, -7, 7, 7)

    def shape(self) -> QPainterPath:
        stroker = QPainterPathStroker()
        stroker.setWidth(12)
        return stroker.createStroke(self.path())

    def paint(self, painter: QPainter, option, widget=None) -> None:
        colours = theme.current()
        colour, width = (colours.contrast, 2.0) if self.file else (colours.muted, 1.6)
        if self.isSelected():
            colour, width = colours.accent, 3.0
        pen = QPen(QColor(colour), width)
        if not self.file:
            pen.setDashPattern([4, 3])
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(pen)
        painter.drawPath(self.path())


@dataclass
class _Gesture:
    """What the mouse is doing since a button went down."""

    kind: str  # "pan", "wire", "move" or "row"
    button: Qt.MouseButton
    at: QPoint  # where it went down; for a pan, where it was last
    start: QPointF  # the same place in the scene: the wheel may zoom during a drag
    node_id: str = ""
    role: str = ""  # of a wire
    adding: bool = False  # Shift: a click keeps the rest of the selection
    dragged: bool = False  # it left the place it went down
    origins: dict[str, QPointF] = field(default_factory=dict)


class GraphView(QGraphicsView):
    """Draws a graph and edits it. See the module."""

    #: What the graph writes, or a wire of it, differs from what was last drawn: a gesture
    #: here, or any edit, undo or redo of the model that :meth:`refresh` finds. Handling it
    #: by calling ``refresh`` again is safe.
    edited = Signal()
    moved = Signal()
    picked = Signal(str)
    refused = Signal(str)
    #: A plugin was dropped here: the new step's id, before the step is drawn and picked.
    dropped = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.graph: Graph | None = None
        self.node_items: dict[str, NodeItem | RowItem] = {}
        self.box_item: BoxItem | None = None
        self.wire_items: list[WireItem] = []
        self.added_items: list[NodeItem] = []
        self.drag_wire: WireItem | None = None
        self._gesture: _Gesture | None = None
        self._space = False
        self._framed = True  # nobody has panned, zoomed or dragged since frame_all
        self._picked = ""
        self._drawn: tuple[str, frozenset[Wire]] | None = None
        #: Where an empty box is drawn when its own place is under a node.
        self._box_aside: tuple[float, float] | None = None
        self._unavailable: frozenset[str] = frozenset()
        self._skipped: frozenset[str] = frozenset()
        self._problems: dict[str, tuple[str, ...]] = {}
        self._added: list[dict[str, str]] = []

        scene = QGraphicsScene(self)
        scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)
        self.setScene(scene)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setAcceptDrops(True)
        self.viewport().setMouseTracking(True)

    # -- what the editor calls -------------------------------------------------

    def set_graph(self, graph: Graph) -> None:
        """Draw ``graph`` and frame everything. What was said about the last one is gone."""
        self.graph = graph
        self._box_aside = None
        self._unavailable = self._skipped = frozenset()
        self._problems, self._added = {}, []
        self._draw([])
        self._drawn = self._structure()
        self.frame_all()
        self._tell_picked()

    def refresh(self) -> None:
        """Draw the model as it is now. The selection stays where its nodes still exist. A
        drag that is going on is dropped. Says ``edited`` when the graph has changed."""
        if self.graph is not None:
            wires = {i.wire for i in self.wire_items if i.isSelected()}
            self._redraw(self.selected(), wires)

    def _redraw(self, keep: Sequence[str], wires: Collection[Wire] = ()) -> None:
        self._draw(keep, wires)
        self._tell_picked()
        structure = self._structure()
        if structure != self._drawn:
            self._drawn = structure
            self.edited.emit()

    def selected(self) -> list[str]:
        return [i for i, item in self.node_items.items() if item.isSelected()]

    def select(self, node_ids: Iterable[str]) -> None:
        """Select these nodes and nothing else. One alone is brought into view."""
        wanted = [self.node_items[i] for i in node_ids if i in self.node_items]
        self._select(wanted)
        if len(wanted) == 1:
            self.ensureVisible(wanted[0], 20, 20)

    def remove_selected(self) -> None:
        if self.graph is None:
            return
        gone = self.selected()
        wires = [i for i in self.wire_items if i.isSelected()]
        wires = [i for i in wires if i.wire.source not in gone and i.wire.target not in gone]
        for source, target in dict.fromkeys((i.wire.source, i.wire.target) for i in wires):
            if source in self.graph.parents(target):
                self.graph.disconnect(source, target)
        through = next((i for i in wires if not i.wire.direct), None)
        if through is not None:
            wire = through.wire
            source = "the scene checks" if wire.source == BOX else self._label(wire.source)
            self._refuse(
                f"{self._label(wire.target)} gets {wire.role} from {source} through the steps "
                "between them: remove one of the wires on the way.",
                self.mapFromScene(through.path().pointAtPercent(0.5)),
            )
        if gone:
            self.graph.remove(gone)
        if gone or wires:
            self.refresh()

    def frame_all(self) -> None:
        """Show everything, never larger than its own size."""
        bounds = self.scene().itemsBoundingRect().adjusted(-30, -30, 30, 30)
        size = self.viewport().size()
        fit = min(size.width() / bounds.width(), size.height() / bounds.height(), 1.0)
        self.resetTransform()
        self.scale(max(fit, ZOOM[0]), max(fit, ZOOM[0]))
        self.centerOn(bounds.center())
        self._framed = True

    def set_preview(self, unavailable: Iterable[str], skipped: Iterable[str]) -> None:
        """Grey the steps that would not run; empty ones clear it."""
        self._unavailable, self._skipped = frozenset(unavailable), frozenset(skipped)
        self._apply_states()

    def set_problems(self, problems: Mapping[str, Sequence[str]]) -> None:
        """Node id -> what is wrong with it. An id that is not drawn is ignored."""
        self._problems = {node_id: tuple(texts) for node_id, texts in problems.items()}
        self._apply_states()

    def set_added(self, added: Sequence[Mapping[str, str]]) -> None:
        """The hooks a publish adds by itself: ``{"plugin", "label", "stage"}`` each."""
        self._added = [dict(hook) for hook in added]
        self._draw_added()
        if self._framed and self._gesture is None:
            self.frame_all()

    def node_rect(self, node_id: str) -> QRectF:
        item = self._item(node_id)
        return item.mapRectToScene(item.body())

    def port_pos(self, node_id: str, role: str, output: bool) -> QPointF:
        item = self._item(node_id)
        if isinstance(item, RowItem):
            return item.mapToScene(QPointF(WIDTH if output else 0.0, ROW / 2))
        return item.mapToScene(item.port(role, output))

    # -- drawing ---------------------------------------------------------------

    def _draw(self, keep: Sequence[str], wires: Collection[Wire] = ()) -> None:
        """Make every item again, and select the nodes in ``keep`` and these wires."""
        if self._gesture is not None and self._gesture.kind != "pan":
            self._gesture = None
        graph, scene = self.graph, self.scene()
        self.drag_wire = None
        self.added_items = []
        scene.clear()

        missing = graph.missing_inputs()
        self.box_item = BoxItem()
        self.node_items = {}
        for node in graph.nodes:
            says = _condition_text(graph.condition(node.id)), missing.get(node.id, ())
            if node.row:
                item = RowItem(node, *says, self.box_item)
                self.box_item.rows.append(item)
            else:
                item = NodeItem(node, *says)
                scene.addItem(item)
            self.node_items[node.id] = item
        self.box_item.place_rows()
        self._place_box()
        scene.addItem(self.box_item)
        self.wire_items = [WireItem(wire, file=bool(wire.role)) for wire in graph.wires()]
        for item in self.wire_items:
            scene.addItem(item)
            item.setSelected(item.wire in wires)
        self._join_wires()
        for node_id in keep:
            if node_id in self.node_items:
                self.node_items[node_id].setSelected(True)
        self._apply_states()
        self._draw_added()

    def _place_box(self) -> None:
        """An empty box has no column in the automatic layout, so its place can be under a
        node: it is then drawn left of the graph. The model hears of that when the box gets
        its first row; until then opening a file does not make its layout unsaved."""
        if self.graph.rows and self._box_aside is not None:
            self.graph.move(BOX, self._box_aside)
        self._box_aside = None
        self.box_item.setPos(*self.graph.box_pos)
        nodes = [i.sceneBoundingRect() for i in self.node_items.values() if not i.parentItem()]
        if not self.graph.rows and any(
            self.box_item.sceneBoundingRect().intersects(rect) for rect in nodes
        ):
            left, top = min(r.left() for r in nodes), min(r.top() for r in nodes)
            self._box_aside = (round(left + 7 - COLUMN), round(top + 4))
            self.box_item.setPos(*self._box_aside)

    def _draw_added(self) -> None:
        """The added hooks, in a column left of everything or right of it."""
        for item in self.added_items:
            self.scene().removeItem(item)
        self.added_items = []
        if self.graph is not None:
            blocks = [self.box_item, *self.node_items.values()]
            rects = [i.sceneBoundingRect() for i in blocks]
            top = min(r.top() for r in rects) + 4
            left = min(r.left() for r in rects) + 7 - COLUMN
            right = max(r.right() for r in rects) - 7 + COLUMN - WIDTH
            down = {False: top, True: top}
            for hook in self._added:
                last = hook.get("stage") == "after_extract"
                name = hook.get("plugin", "")
                label = hook.get("label") or name
                at = (right if last else left, down[last])
                node = Node(
                    id=f"@added:{name}",
                    plugin=name,
                    kind="action",
                    label=label,
                    target="",
                    row=False,
                    inputs=(),
                    needs=(),
                    outputs=(),
                    takes_files=False,
                    condition=None,
                    settings={},
                    dccs=(),
                    known=True,
                    pos=at,
                    extra={},
                )
                item = NodeItem(node, locked=True)
                item.set_dimmed(
                    "This runs in every publish. Drag it from the library to choose where."
                )
                self.scene().addItem(item)
                self.added_items.append(item)
                down[last] += item.height + 16
        self._make_room()

    def _make_room(self) -> None:
        """Keep the scene far larger than the graph, so that one can pan and zoom freely,
        and leave it alone while it is."""
        bounds = self.scene().itemsBoundingRect()
        half = MARGIN / 2
        if not self.sceneRect().contains(bounds.adjusted(-half, -half, half, half)):
            self.setSceneRect(bounds.adjusted(-MARGIN, -MARGIN, MARGIN, MARGIN))

    def _join_wires(self, node_ids: Iterable[str] | None = None) -> None:
        """Lay the wires of these nodes, or all of them, between their ports."""
        for item in self.wire_items:
            wire = item.wire
            if node_ids is None or wire.source in node_ids or wire.target in node_ids:
                start = self.port_pos(wire.source, wire.role, True)
                item.join(start, self.port_pos(wire.target, wire.role, False))

    def _apply_states(self) -> None:
        for node_id, item in self.node_items.items():
            why = ""
            if node_id in self._unavailable:
                why = "Does not run: this DCC does not have it."
            elif node_id in self._skipped:
                why = "Does not run: a step it needs a file from does not run."
            item.set_dimmed(why)
            item.set_problems(self._problems.get(node_id, ()))
        if self.box_item is not None:
            self.box_item.set_problems(self._problems.get(BOX, ()))

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:  # noqa: N802 (Qt)
        colours = theme.current()
        painter.fillRect(rect, QColor(colours.background))
        if self.transform().m11() < 0.5:
            return
        painter.setPen(QPen(QColor(colours.border), 1.5))
        side = BLOCK * GRID
        for x in range(int(rect.left() // side), int(rect.right() // side) + 1):
            for y in range(int(rect.top() // side), int(rect.bottom() // side) + 1):
                painter.drawPoints(DOTS.translated(x * side, y * side))

    # -- small helpers ---------------------------------------------------------

    def _structure(self) -> tuple[str, frozenset[Wire]]:
        """What ``edited`` watches: what the graph writes, without the version, which saving
        raises, and the drawn wires, as one from an empty box is not written. As text,
        because ``==`` does not tell 1 from true."""
        document = {k: v for k, v in self.graph.to_document().items() if k != "version"}
        wires = frozenset(i.wire for i in self.wire_items)
        return json.dumps(document, sort_keys=True), wires

    def _item(self, node_id: str) -> _Block:
        if node_id == BOX and self.box_item is not None:
            return self.box_item
        return self.node_items[node_id]

    def _label(self, node_id: str) -> str:
        return self.node_items[node_id].label

    def _refuse(self, reason: str, at: QPoint) -> None:
        QToolTip.showText(self.viewport().mapToGlobal(at), reason, self)
        self.refused.emit(reason)

    def _select(self, items: Iterable[QGraphicsItem], *, adding: bool = False) -> None:
        """Select ``items``, and unless ``adding`` nothing else, as one change."""
        if not adding:
            self.scene().clearSelection()
        for item in items:
            item.setSelected(True)
        self._tell_picked()

    def _tell_picked(self) -> None:
        """Say ``picked`` if it changed. Called after what can change the selection: the
        scene's own signal also comes while Qt deletes the items of a closed view."""
        selected = self.selected()
        picked = selected[0] if len(selected) == 1 else ""
        if picked != self._picked:
            self._picked = picked
            self.picked.emit(picked)

    def _hit(self, at: QPoint) -> _Block | WireItem | None:
        """What is under the mouse, the added hooks and the dragged wire left out."""
        for item in self.items(at):
            if item is not self.drag_wire and not getattr(item, "locked", False):
                return item
        return None

    def _source(self, hit: QGraphicsItem | None, at: QPoint) -> tuple[str, str] | None:
        """The node (or BOX) and role a wire dragged from here starts at."""
        block = self.box_item if isinstance(hit, RowItem) else hit
        if not isinstance(block, (NodeItem, BoxItem)):
            return None
        role = block.source_at(block.mapFromScene(self.mapToScene(at)))
        return None if role is None else (block.node_id, role)

    def _over_box(self, at: QPoint) -> bool:
        return self.box_item is not None and self.node_rect(BOX).contains(self.mapToScene(at))

    def _box_index(self, at: QPoint, moving: str = "") -> int:
        y = self.box_item.mapFromScene(self.mapToScene(at)).y()
        return self.box_item.index_at(y, moving)

    # -- the mouse -------------------------------------------------------------

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt)
        if self._gesture is not None:
            return  # a second button changes nothing
        at, button = event.position().toPoint(), event.button()
        left = button == Qt.MouseButton.LeftButton
        if button == Qt.MouseButton.MiddleButton or (left and self._space):
            self._gesture = _Gesture("pan", button, at, self.mapToScene(at))
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if not left:
            return
        adding = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        hit = self._hit(at)
        if hit is None:
            self._press_on_nothing(event, adding)
            return
        source = self._source(hit, at)
        if source is not None:
            node_id, role = source
            self._gesture = _Gesture("wire", button, at, self.mapToScene(at), node_id, role, adding)
        elif isinstance(hit, WireItem):
            self._select([hit], adding=adding)
        else:
            if hit is self.box_item:
                self._select([], adding=adding)
            elif not hit.isSelected():
                self._select([hit], adding=adding)
            kind = "row" if isinstance(hit, RowItem) else "move"
            self._gesture = _Gesture(kind, button, at, self.mapToScene(at), hit.node_id, "", adding)

    def _press_on_nothing(self, event, adding: bool) -> None:
        """Start Qt's rubber band. It takes nodes only: Delete must not remove a wire that
        happened to cross it. Qt keeps the selection for Ctrl where this canvas has Shift."""
        for item in self.wire_items:
            item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, False)
        keys = Qt.KeyboardModifier.ControlModifier if adding else Qt.KeyboardModifier.NoModifier
        super().mousePressEvent(
            QMouseEvent(
                event.type(),
                event.position(),
                event.globalPosition(),
                event.button(),
                event.buttons(),
                keys,
            )
        )
        self._tell_picked()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 (Qt)
        self.mousePressEvent(event)  # the second press of two quick gestures

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt)
        at, gesture = event.position().toPoint(), self._gesture
        if gesture is None:
            if event.buttons() == Qt.MouseButton.NoButton:
                self._show_cursor(at)
            super().mouseMoveEvent(event)
            self._tell_picked()  # the rubber band selects as it goes
            return
        if gesture.kind == "pan":
            self._pan(gesture.at - at)
            gesture.at = at
            return
        if not gesture.dragged:
            if (at - gesture.at).manhattanLength() < 4:
                return
            gesture.dragged = True
            self._framed = False
            self._start_drag(gesture)
        by = self.mapToScene(at) - gesture.start
        if gesture.kind == "wire":
            start = self.port_pos(gesture.node_id, gesture.role, True)
            self.drag_wire.join(start, self.mapToScene(at))
        elif gesture.kind == "row":
            row = self.node_items[gesture.node_id]
            row.setPos(gesture.origins[gesture.node_id] + by)
            index = self._box_index(at, gesture.node_id) if self._over_box(at) else None
            self.box_item.show_gap(index, gesture.node_id)
        else:
            for node_id, origin in gesture.origins.items():
                self._item(node_id).setPos(origin + by)
            self._join_wires(gesture.origins)
            landing = self._becomes_row(gesture) and self._over_box(at)
            self.box_item.show_gap(self._box_index(at) if landing else None)

    def _start_drag(self, gesture: _Gesture) -> None:
        if gesture.kind == "wire":
            self.drag_wire = WireItem(None, file=bool(gesture.role))
            self.scene().addItem(self.drag_wire)
            return
        moving = [gesture.node_id]
        if gesture.kind == "row":
            row = self.node_items[gesture.node_id]
            row.floating = True
            row.setZValue(1)
            self.box_item.setZValue(2)
        elif gesture.node_id != BOX:
            moving = [i for i in self.selected() if isinstance(self.node_items[i], NodeItem)]
        gesture.origins = {i: self._item(i).pos() for i in moving}

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt)
        gesture = self._gesture
        if gesture is None:
            super().mouseReleaseEvent(event)
            for item in self.wire_items:
                item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
            return
        if event.button() != gesture.button:
            return
        self._gesture = None
        at = event.position().toPoint()
        if gesture.kind == "pan":
            self._show_cursor(at)
        elif not gesture.dragged:
            if gesture.node_id != BOX:
                self._select([self.node_items[gesture.node_id]], adding=gesture.adding)
        elif gesture.kind == "wire":
            self._drop_wire(gesture.node_id, at)
        elif gesture.kind == "row":
            self._drop_row(gesture, at)
        elif self._becomes_row(gesture) and self._over_box(at):
            try:
                self.graph.to_box(gesture.node_id, self._box_index(at))
            except ValueError as error:
                self._refuse(str(error), at)
            self.refresh()
        else:
            self._drop_nodes(gesture)

    def _drop_wire(self, source: str, at: QPoint) -> None:
        self.scene().removeItem(self.drag_wire)
        self.drag_wire = None
        blocks = (i for i in self.items(at) if isinstance(i, _Block))
        target = next(blocks, None)
        if target is None:
            return
        if getattr(target, "locked", False):
            self._refuse(f"{target.label} is added automatically: it has no wires.", at)
            return
        target_id = BOX if isinstance(target, RowItem) else target.node_id
        reason = self.graph.can_connect(source, target_id)
        if reason:
            self._refuse(reason, at)
            return
        self.graph.connect(source, target_id)
        self.refresh()

    def _drop_row(self, gesture: _Gesture, at: QPoint) -> None:
        node_id = gesture.node_id
        if self._over_box(at):
            self.graph.move_row(node_id, self._box_index(at, node_id))
        else:
            corner = self.node_items[node_id].scenePos()
            self.graph.from_box(node_id, (round(corner.x()), round(corner.y())))
        self.refresh()

    def _drop_nodes(self, gesture: _Gesture) -> None:
        for node_id in gesture.origins:
            at = self._item(node_id).pos()
            self.graph.move(node_id, (round(at.x()), round(at.y())))
            self._item(node_id).setPos(round(at.x()), round(at.y()))
        if BOX in gesture.origins:
            self._box_aside = None
        self._join_wires(gesture.origins)
        self.box_item.show_gap(None)
        self._draw_added()
        self.moved.emit()

    def _becomes_row(self, gesture: _Gesture) -> bool:
        """Whether what is dragged is one check that can go into the box: the model's rule,
        a validator that checks the scene or that nobody knows."""
        if list(gesture.origins) != [gesture.node_id] or gesture.node_id == BOX:
            return False
        node = self.graph.node(gesture.node_id)
        return node.kind == "validator" and (node.target == "scene" or not node.known)

    def _show_cursor(self, at: QPoint) -> None:
        if self._space:
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        elif self._source(self._hit(at), at) is not None:
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.viewport().unsetCursor()

    def _pan(self, by: QPoint) -> None:
        self._framed = False
        self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + by.x())
        self.verticalScrollBar().setValue(self.verticalScrollBar().value() + by.y())

    def wheelEvent(self, event) -> None:  # noqa: N802 (Qt)
        event.accept()
        turned = event.angleDelta().y()
        if not turned:
            return
        now = self.transform().m11()
        wanted = min(max(now * 1.15 ** (turned / 120), ZOOM[0]), ZOOM[1])
        at = event.position().toPoint()
        under = self.mapToScene(at)
        self.scale(wanted / now, wanted / now)
        self._pan(self.mapFromScene(under) - at)

    # -- the keyboard ----------------------------------------------------------

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt)
        key = event.key()
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.remove_selected()
        elif key == Qt.Key.Key_F and not event.modifiers():
            self.frame_all()
        elif key == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                self._space = True
                self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        elif key == Qt.Key.Key_Escape and self._gesture is not None:
            self.refresh()  # as the model has it: the drag never happened
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:  # noqa: N802 (Qt)
        if event.key() != Qt.Key.Key_Space:
            super().keyReleaseEvent(event)
        elif not event.isAutoRepeat():
            self._let_go_of_space()

    def focusOutEvent(self, event) -> None:  # noqa: N802 (Qt)
        self._let_go_of_space()
        super().focusOutEvent(event)

    def _let_go_of_space(self) -> None:
        if self._space:
            self._space = False
            if self._gesture is None:
                self._show_cursor(self.viewport().mapFromGlobal(QCursor.pos()))

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().resizeEvent(event)
        if self._framed and self.graph is not None:
            self.frame_all()

    # -- dropping from the library ---------------------------------------------

    def _plugin(self, event) -> tuple[str, str] | None:
        """The kind and name of the plugin a drag carries, None for anything else."""
        if self.graph is None or not event.mimeData().hasFormat(PLUGIN_MIME):
            return None
        try:
            payload = json.loads(bytes(event.mimeData().data(PLUGIN_MIME)))
            kind, name = payload["kind"], payload["name"]
        except (ValueError, KeyError, TypeError):
            return None
        return (kind, name) if isinstance(kind, str) and isinstance(name, str) else None

    def dragEnterEvent(self, event) -> None:  # noqa: N802 (Qt)
        self.dragMoveEvent(event)

    def dragMoveEvent(self, event) -> None:  # noqa: N802 (Qt)
        plugin = self._plugin(event)
        if plugin is None:
            event.ignore()
            return
        event.acceptProposedAction()
        at = event.position().toPoint()
        landing = plugin[0] == "validator" and self._over_box(at)
        self.box_item.show_gap(self._box_index(at) if landing else None)

    def dragLeaveEvent(self, event) -> None:  # noqa: N802 (Qt)
        if self.box_item is not None:
            self.box_item.show_gap(None)

    def dropEvent(self, event) -> None:  # noqa: N802 (Qt)
        plugin = self._plugin(event)
        if plugin is None:
            event.ignore()
            return
        event.acceptProposedAction()
        self.box_item.show_gap(None)
        self._framed = False
        kind, name = plugin
        at = event.position().toPoint()
        try:
            if self._over_box(at):
                new = self.graph.add(name, kind=kind, row=self._box_index(at))
            else:
                corner = self.mapToScene(at) - QPointF(WIDTH / 2, HEADER / 2)
                pos = (round(corner.x()), round(corner.y()))
                new = self.graph.add(name, kind=kind, pos=pos)
        except KeyError:
            self._refuse(f"{name} is not installed.", at)
            return
        except ValueError as error:
            self._refuse(str(error), at)
            return
        self.dropped.emit(new)
        self._redraw([new])
        self.setFocus()
