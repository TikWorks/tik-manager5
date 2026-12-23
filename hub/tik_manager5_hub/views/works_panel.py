"""The middle pane: the selected task or category's works and their versions.

Two tabs, as TM4's Work / Publish switch: Works lists work versions, Publish lists the
publish versions made from each work. Rows are drawn by delegates so a version shows its
thumbnail, number, badges (published, live, open by...), author, time and notes at a glance.

TM5-157: a filter over the works (name, category, DCC, creator) and one over the versions
(number, notes, author), each keeping words as pills (any pill matches); a funnel menu with
Mine, Assigned to me and This DCC; and a sort menu. Whatever filters turns bright yellow
and the list's title says how many rows of how many are shown. All of it works on rows
already in memory: no file is looked at per row.
"""

from __future__ import annotations

import os
from typing import Any

import shiboken6
from PySide6.QtCore import QEvent, QItemSelectionModel, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QMovie, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub import theme
from tik_manager5_hub.browse import SORTS, filter_versions, filter_works
from tik_manager5_hub.dccs import display_name
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.dcc_icons import dcc_logo
from tik_manager5_hub.views.display import (
    author_name,
    dcc_badge,
    deleted_text,
    omitted_text,
    open_by_initials,
    open_by_names,
    resized,
    version_meta,
)
from tik_manager5_hub.views.elided_label import ElidedLabel
from tik_manager5_hub.views.filter_bar import FilterBar, FilterMenu
from tik_manager5_hub.views.task_bar import TaskBar
from tik_manager5_hub.views.task_status import review_words
from tik_manager5_hub.views.thumbnail_tools import ANIMATED, is_animated
from tik_manager5_hub.views.thumbs import thumbnails

__all__ = ["WorksPanel", "ITEM_ROLE", "work_list"]

ITEM_ROLE = Qt.ItemDataRole.UserRole + 2
THUMB_W, THUMB_H = 112, 64


def _rounded(painter: QPainter, rect: QRect, radius: float, color: QColor) -> None:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    painter.fillPath(path, color)


#: Corners: square-ish, as a tool's, never a web card's.
RADIUS = 2


def _badge(painter: QPainter, x: int, y: int, text: str, fg: str, font: QFont, room: int) -> int:
    """Draw ``text`` in its colour at (x, y) (its vertical centre), a word and not a pill,
    cut to ``room``; return its right edge."""
    painter.setFont(resized(font, 1))
    text = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, max(room, 0))
    width = painter.fontMetrics().horizontalAdvance(text)
    painter.setPen(QColor(fg))
    painter.drawText(QRect(x, y - 9, width, 18), Qt.AlignmentFlag.AlignVCenter, text)
    return x + width


class _RowDelegate(QStyledItemDelegate):
    #: The list shows publishes (the Publish tab): the selection is cyan, not orange.
    publish = False
    #: The compact density: shorter rows.
    compact = False

    def _background(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        palette = theme.current()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if selected:
            # A flat fill and a 2px edge in the mode's colour: orange for works, cyan for
            # publishes, so the mode shows in the selection itself.
            soft, edge = (
                (palette.contrast_soft, palette.contrast)
                if self.publish
                else (palette.accent_soft, palette.accent)
            )
            painter.fillRect(option.rect, QColor(soft))
            painter.fillRect(
                QRect(option.rect.left(), option.rect.top(), 2, option.rect.height()), QColor(edge)
            )
        elif hovered:
            painter.fillRect(option.rect, QColor(palette.hover))

    def _font(self, option, delta: int = 0, bold: bool = False) -> QFont:
        return resized(option.font, delta, bold)


class _WorkDelegate(_RowDelegate):
    """One line per work: its DCC tile, its name and, on the right, who has it open and
    how many versions it has (publish versions on the Publish tab). The rest (DCC name,
    creator, publish state in words) is in the row's tooltip and the details panel, so the
    list stays quiet.

    The tile is the DCC's own logo, as in TM4. Never published shows in it: a published
    work's logo is in colour, an unpublished one's in faded greys. A DCC without a logo
    gets its short name in a tile, filled cyan (cyan is publish everywhere in the hub) or
    an empty grey outline. No new colour, so yellow still means "filtered" only.
    """

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(200, 24 if self.compact else 32)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        work: dict[str, Any] = index.data(ITEM_ROLE) or {}
        palette = theme.current()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._background(painter, option, index)
        rect = option.rect
        mid = rect.center().y()
        omitted = work.get("status") == "omitted" or bool(work.get("publish_omitted"))
        deleted = bool(work.get("deleted")) or omitted
        published = work_published(work)
        tile = (
            QRect(rect.left() + 8, mid - 9, 26, 18)
            if self.compact
            else QRect(rect.left() + 8, mid - 11, 26, 22)
        )
        logo = dcc_logo(work.get("dcc"), muted=not published)
        if logo is not None:
            # The DCC's own logo, as TM4 showed it: in colour once the work is published,
            # in faded greys until then (the hollow grey tile's meaning, no new colour).
            side = tile.height()
            tile = QRect(tile.left(), tile.top(), side, side)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(tile, logo)
        else:
            # No logo for this DCC: its short name in a tile, filled cyan once published
            # (cyan is publish everywhere in the hub), an empty grey outline until then.
            if not published:
                path = QPainterPath()
                path.addRoundedRect(tile.adjusted(1, 1, -1, -1), RADIUS, RADIUS)
                painter.setPen(QPen(QColor(palette.stale), 1.2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(path)
                painter.setPen(QColor(palette.muted))
            else:
                _rounded(painter, tile, RADIUS, QColor(palette.contrast_soft))
                painter.setPen(QColor(palette.contrast))
            painter.setFont(self._font(option, -2, bold=True))
            painter.drawText(tile, Qt.AlignmentFlag.AlignCenter, dcc_badge(work.get("dcc")))
        tile = QRect(tile.left(), tile.top(), 26, tile.height())  # names line up either way
        x = tile.right() + 10
        end = rect.right() - 10
        small = self._font(option, -1)
        painter.setFont(small)
        metrics = painter.fontMetrics()
        # Right to left: the version count, then who has it open (a green dot and
        # initials), both from memory so no file is looked at per row.
        count = int(work.get("version_count") or 0)
        if count:
            text = str(count)
            width = max(metrics.horizontalAdvance(text) + 12, 22)
            pill = QRect(end - width + 6, mid - 9, width - 6, 18)
            painter.setPen(QColor(palette.muted))
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)
            end = pill.left() - 8
        who = open_by_initials(work.get("open_by") or [])
        if who:
            width = metrics.horizontalAdvance(who)
            painter.setPen(QColor(palette.live))
            painter.drawText(
                QRect(end - width, rect.top(), width, rect.height()),
                Qt.AlignmentFlag.AlignVCenter,
                who,
            )
            painter.setBrush(QColor(palette.live))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(end - width - 10, mid - 3, 6, 6)
            end = end - width - 18
        # The name, then (muted, only when it says something) its category and how many
        # versions are not sent yet.
        extra = []
        if work.get("category_label"):
            extra.append(str(work["category_label"]))
        if omitted:
            extra.append(f"{'publish ' if work.get('publish_omitted') else ''}omitted")
        if work.get("unsent"):  # local work (TM5-135): versions only on a machine
            extra.append(f"{work['unsent']} not sent")
        name_font = self._font(option, 0, bold=True)
        name_font.setStrikeOut(deleted)
        painter.setFont(name_font)
        colour = palette.muted if deleted else palette.text
        painter.setPen(QColor(colour))
        room = max(0, end - x)
        name = painter.fontMetrics().elidedText(
            str(work.get("label", "")), Qt.TextElideMode.ElideRight, room
        )
        painter.drawText(
            QRect(x, rect.top(), room, rect.height()), Qt.AlignmentFlag.AlignVCenter, name
        )
        x += painter.fontMetrics().horizontalAdvance(name) + 10
        if extra and end - x > 30:
            painter.setFont(small)
            painter.setPen(QColor(palette.muted))
            text = painter.fontMetrics().elidedText(
                "  ·  ".join(extra), Qt.TextElideMode.ElideRight, end - x
            )
            painter.drawText(
                QRect(x, rect.top(), end - x, rect.height()), Qt.AlignmentFlag.AlignVCenter, text
            )
        painter.restore()


class _VersionDelegate(_RowDelegate):
    #: The thumbnail frame's width: thumb_h times the project's display ratio (TM5-165).
    thumb_w = THUMB_W
    #: The thumbnail frame's height: smaller in the compact density.
    thumb_h = THUMB_H
    #: Compact density: a small thumbnail, the date beside the number, the notes under.
    compact = False
    #: The animated thumbnail under the mouse, playing: (its path, the movie).
    playing: tuple[str, QMovie] | None = None

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(300, self.thumb_h + (8 if self.compact else 12))

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        version: dict[str, Any] = index.data(ITEM_ROLE) or {}
        palette = theme.current()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._background(painter, option, index)
        rect = option.rect
        top = 4 if self.compact else 6
        thumb_rect = QRect(rect.left() + 8, rect.top() + top, self.thumb_w, self.thumb_h)
        source = version.get("thumb", version.get("thumbnail_path"))
        pixmap = thumbnails().get(source, self.thumb_w, self.thumb_h, fit=True)
        if self.playing is not None and source and self.playing[0] == source:
            frame = self.playing[1].currentPixmap()
            if not frame.isNull():  # the GIF or WebP under the mouse plays, as TM4's did
                pixmap = frame.scaled(
                    self.thumb_w,
                    self.thumb_h,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
        _rounded(painter, thumb_rect, RADIUS, QColor(palette.thumb))
        if pixmap is not None:
            # Letterboxed, never cropped (TM5-151): the whole image, in the middle.
            size = pixmap.deviceIndependentSize().toSize()
            target = QRect(0, 0, size.width(), size.height())
            target.moveCenter(thumb_rect.center())
            path = QPainterPath()
            path.addRoundedRect(thumb_rect, RADIUS, RADIUS)
            painter.setClipPath(path)
            painter.drawPixmap(target, pixmap)
            painter.setClipping(False)
        elif version.get("card") and (
            not source or thumbnails().missing(source, self.thumb_w, self.thumb_h, True)
        ):
            # No image at all: a card naming the file type, as TM4's file works had.
            painter.setPen(QColor(palette.accent))
            painter.setFont(self._font(option, 3, bold=True))
            # The type in the upper part, the number under it: never on top of each other.
            half = thumb_rect.height() // 2
            painter.drawText(
                thumb_rect.adjusted(0, 0, 0, -half + 6),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom,
                version["card"],
            )
            painter.setPen(QColor(palette.muted))
            painter.setFont(self._font(option, -2))
            painter.drawText(
                thumb_rect.adjusted(0, half + 6, 0, 0),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                version.get("number_text", ""),
            )
        else:
            painter.setPen(QColor(palette.muted))
            painter.setFont(self._font(option, 0))
            painter.drawText(
                thumb_rect, Qt.AlignmentFlag.AlignCenter, version.get("number_text", "")
            )
        x = thumb_rect.right() + 12
        record = version.get("record") or {}
        body = record.get("body") or {}
        deleted = bool(version.get("deleted"))
        title_font = self._font(option, 0, bold=True)
        title_font.setStrikeOut(deleted)
        painter.setFont(title_font)
        painter.setPen(QColor(palette.muted if deleted else palette.text))
        title = version.get("number_text", "")
        line1, line2, line3 = (4, 24, 0) if self.compact else (8, 29, 47)
        painter.drawText(QRect(x, rect.top() + line1, 200, 20), 0, title)
        bx = x + painter.fontMetrics().horizontalAdvance(title) + 8
        small = self._font(option, -2, bold=True)
        cy = rect.top() + line1 + 10
        right, end = Qt.TextElideMode.ElideRight, rect.right() - 10
        # How its review stands, on the right; what else is on the line is cut before it.
        first_end = end
        words, colour = review_words(version.get("review"))
        if words:
            painter.setFont(self._font(option, -1, bold=True))
            width = painter.fontMetrics().horizontalAdvance(words)
            painter.setPen(QColor(palette[colour]))
            painter.drawText(
                QRect(end - width, cy - 9, width, 18), Qt.AlignmentFlag.AlignVCenter, words
            )
            first_end = end - width - 8
        for text, fg, _bg in version.get("badges", []):
            bx = _badge(painter, bx, cy, text, palette[fg], small, first_end - bx) + 8
        for who in version.get("open_by_names", []):
            if first_end - bx < 40:
                break  # no room to say it; the details panel does
            painter.setBrush(QColor(palette.live))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(bx, cy - 3, 6, 6)
            painter.setPen(QColor(palette.live))
            painter.setFont(self._font(option, -1))
            text = painter.fontMetrics().elidedText(f"open by {who}", right, first_end - bx - 10)
            painter.drawText(QRect(bx + 10, cy - 9, 300, 18), Qt.AlignmentFlag.AlignVCenter, text)
            bx += 10 + painter.fontMetrics().horizontalAdvance(text) + 10
        painter.setFont(self._font(option, -1))
        painter.setPen(QColor(palette.muted))
        meta = version_meta(record, body.get("dcc"))
        if self.compact:  # the date and file beside the number and badges
            bx += 4
            room = max(0, first_end - bx)
            meta = painter.fontMetrics().elidedText(meta, Qt.TextElideMode.ElideRight, room)
            painter.drawText(QRect(bx, rect.top() + line1 + 1, room, 18), 0, meta)
        else:
            meta = painter.fontMetrics().elidedText(meta, right, end - x)
            painter.drawText(QRect(x, rect.top() + line2, rect.right() - x, 18), 0, meta)
        painter.setFont(self._font(option, 0))
        painter.setPen(QColor(palette.text))
        notes = str(version.get("notes") or "").splitlines()
        if notes:
            text = painter.fontMetrics().elidedText(
                notes[0], Qt.TextElideMode.ElideRight, rect.right() - x - 10
            )
            y = line2 if self.compact else line3
            painter.drawText(QRect(x, rect.top() + y, rect.right() - x, 18), 0, text)
        painter.restore()


def _tip(row: dict[str, Any]) -> str:
    """A row's tooltip: why it is omitted or deleted, then what each badge means."""
    reason = omitted_text(row.get("publish_omitted") or row.get("omitted")) or deleted_text(
        row.get("deleted_info")
    )
    return "\n".join(t for t in (reason, row.get("badge_tip") or "") if t)


def work_published(work: dict[str, Any]) -> bool:
    """Whether anything was ever published from ``work`` (its publish exists)."""
    return bool(work.get("publish_id"))


def work_tip(work: dict[str, Any]) -> str:
    """A work row's tooltip: what the one-line row leaves out (DCC, versions, creator,
    who has it open, publish state), then why it is omitted or deleted."""
    count = int(work.get("version_count") or 0)
    facts = [display_name(work.get("dcc")) if work.get("dcc") else ""]
    if count:
        word = work.get("version_word") or "version"
        facts.append(f"{count} {word}{'s' if count != 1 else ''}")
    creator = creator_text(work)
    if creator:
        facts.append(f"created by {creator}")
    state = (
        "Published."
        if work_published(work)
        else "Unpublished: nothing was ever published from this work."
    )
    lines = [
        str(work.get("label") or ""),
        "  ·  ".join(f for f in facts if f),
        open_by_names(work.get("open_by") or []),
        state,
        omitted_text(work.get("publish_omitted") or work.get("omitted"))
        or deleted_text(work.get("deleted_info")),
    ]
    return "\n".join(line for line in lines if line)


def _row_tip(row: dict[str, Any]) -> str:
    """_tip, then where its file is (local work) in a sentence."""
    return "\n".join(s for s in (_tip(row), str(row.get("tooltip") or "")) if s)


def _list(delegate) -> QListWidget:
    view = QListWidget()
    view.setItemDelegate(delegate)
    view.setMouseTracking(True)
    view.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
    # Rows paint to the list's width (long text is cut), so never scroll sideways.
    view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    view.setSpacing(0)
    return view


def work_list(parent=None) -> QListWidget:
    """A works list drawn as the main window's (DCC tile, name, category, count), for
    another view of works (the version picker); rows hold the work under ``ITEM_ROLE``
    and take :func:`work_tip` as their tooltip."""
    view = _list(_WorkDelegate())
    if parent is not None:
        view.setParent(parent)
    return view


class WorksPanel(QFrame):
    work_selected = Signal(object)
    version_selected = Signal(object)
    version_activated = Signal(object)
    tab_changed = Signal(int)
    work_menu = Signal(object, object)
    #: Right-click on the works list's empty area (global position).
    blank_menu = Signal(object)
    version_menu = Signal(object, object)
    #: Files or folders dropped from the OS (TM5-107): local paths.
    paths_dropped = Signal(list)
    #: The sort or a chip changed (``browse_state()``), to remember per project.
    browse_changed = Signal()

    CHIPS = (
        ("mine", "Mine", "Works you created or saved a version of"),
        ("assigned", "Assigned to me", "Works in tasks you are assigned to"),
        ("this_dcc", "This DCC", "Works of the application this hub is attached to"),
    )
    #: "Assigned to me" while no one in the project is assigned to a task.
    NO_ASSIGNMENTS = "No one is assigned to tasks in this project yet"

    WORKS, PUBLISH = 0, 1
    LEAST_WIDTH = 420

    def __init__(self, parent=None):
        super().__init__(parent)
        set_role(self, "panel")
        self.setAcceptDrops(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(6)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(0)
        # Cut from the left: where it ends says most.
        self.breadcrumb = ElidedLabel(Qt.TextElideMode.ElideLeft)
        set_role(self.breadcrumb, "muted")
        self.title = ElidedLabel(least=70)
        set_role(self.title, "title")
        titles.addWidget(self.breadcrumb)
        titles.addWidget(self.title)
        header.addLayout(titles, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(6)
        header.addLayout(self.actions)
        layout.addLayout(header)
        self._header = header
        # The task's status and people (TM5-176), when one task is picked.
        self.task_bar = TaskBar()
        layout.addWidget(self.task_bar)

        tabs = QHBoxLayout()
        tabs.setSpacing(0)
        self.tab_group = QButtonGroup(self)
        self.tab_buttons = []
        for i, text in enumerate(("Works", "Publish")):
            button = QPushButton(text)
            button.setCheckable(True)
            # Publish is cyan when picked, Works orange: the mode shows at a glance.
            set_role(button, "tab" if i == self.WORKS else "tab-publish")
            self.tab_group.addButton(button, i)
            tabs.addWidget(button)
            self.tab_buttons.append(button)
        self.tab_buttons[0].setChecked(True)
        tabs.addStretch(1)
        self.tab_group.idClicked.connect(self._on_tab)
        layout.addLayout(tabs)

        # Publish mode says what it hides, in one cyan line (the Works tab has none): an
        # artist who missed the tab must not read "no works here" from a list that only
        # shows publishes. Nothing is said when nothing is hidden.
        self.publish_bar = QFrame()
        set_role(self.publish_bar, "publish-mode")
        bar = QHBoxLayout(self.publish_bar)
        bar.setContentsMargins(0, 2, 0, 2)
        bar.setSpacing(10)
        self.publish_text = QLabel("")
        self.publish_text.setWordWrap(True)
        set_role(self.publish_text, "publish-mode")
        bar.addWidget(self.publish_text, 1)
        self.show_works_button = QPushButton("Show works")
        set_role(self.show_works_button, "link")
        self.show_works_button.setToolTip("Back to the Works tab: every work and its versions")
        self.show_works_button.clicked.connect(lambda: self.set_tab(self.WORKS))
        bar.addWidget(self.show_works_button)
        layout.addWidget(self.publish_bar)
        self.publish_bar.hide()
        self._counts: tuple[int, int] | None = None

        # The works' filter, chips and sort (TM5-157).
        self.me = ""
        self.dcc: str | None = None
        self.sort = "category"
        self._all_works: list[dict[str, Any]] = []
        self._all_versions: list[dict[str, Any]] = []
        tools = QHBoxLayout()
        tools.setSpacing(6)
        tools.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.work_filter = FilterBar("Filter works", "Name, category, DCC or creator.")
        self.work_filter.changed.connect(self._refilter_works)
        tools.addWidget(self.work_filter, 1)
        # Mine, Assigned to me, This DCC (and "Not sent" with local work) in one menu.
        self.filters = FilterMenu()
        for key, text, tip in self.CHIPS:
            self.filters.add_option(key, text, tip)
        self.filters.changed.connect(self._browse_changed)
        #: The menu's filters by key (QActions: checkable, can be disabled or hidden).
        self.chips = self.filters.options
        tools.addWidget(self.filters, 0, Qt.AlignmentFlag.AlignTop)
        self.sort_button = QPushButton("")
        set_role(self.sort_button, "small")
        self.sort_button.clicked.connect(self._sort_menu)
        tools.addWidget(self.sort_button, 0, Qt.AlignmentFlag.AlignTop)
        self._show_sort()
        layout.addLayout(tools)
        self.tools = tools
        #: One more test a work must pass to be listed (the hub's "Not sent", TM5-135).
        self.extra_filter = None

        self.lists = QWidget()
        columns = QHBoxLayout(self.lists)
        columns.setContentsMargins(0, 4, 0, 0)
        columns.setSpacing(12)
        left = QVBoxLayout()
        self.works_title = QLabel("Works")
        set_role(self.works_title, "section")
        left.addWidget(self.works_title)
        self.works = _list(_WorkDelegate())
        left.addWidget(self.works, 1)
        right = QVBoxLayout()
        self.versions_title = QLabel("Versions")
        set_role(self.versions_title, "section")
        right.addWidget(self.versions_title)
        self.version_filter = FilterBar("Filter versions", "Number (v012), notes or author.")
        self.version_filter.changed.connect(self._refilter_versions)
        right.addWidget(self.version_filter)
        self.versions = _list(_VersionDelegate())
        self.versions.setUniformItemSizes(True)
        # Shift or Ctrl picks several, to delete them at once (TM5-148).
        self.versions.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        right.addWidget(self.versions, 1)
        thumbnails().loaded.connect(self._thumbnail_loaded)
        # An animated thumbnail plays while the mouse is over its row.
        self.versions.setMouseTracking(True)
        self._versions_viewport = self.versions.viewport()
        self._versions_viewport.installEventFilter(self)
        self._animated: dict[str, bool] = {}
        columns.addLayout(left, 1)
        columns.addLayout(right, 1)
        layout.addWidget(self.lists, 1)

        self.empty = QLabel("")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        set_role(self.empty, "muted")
        layout.addWidget(self.empty, 1)
        self.empty.hide()

        self.works.currentItemChanged.connect(
            lambda item, _prev: self.work_selected.emit(item.data(ITEM_ROLE) if item else None)
        )
        self.versions.currentItemChanged.connect(
            lambda item, _prev: self.version_selected.emit(item.data(ITEM_ROLE) if item else None)
        )
        self.versions.itemDoubleClicked.connect(
            lambda item: self.version_activated.emit(item.data(ITEM_ROLE))
        )
        self.works.customContextMenuRequested.connect(
            lambda pos: self._menu(self.works, self.work_menu, pos)
        )
        self.versions.customContextMenuRequested.connect(
            lambda pos: self._menu(self.versions, self.version_menu, pos)
        )

    # -- drops ---------------------------------------------------------------------------

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if dropped_paths(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802 - Qt's name
        self.dragEnterEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt's name
        paths = dropped_paths(event.mimeData())
        if not paths:
            event.ignore()
            return
        event.acceptProposedAction()
        self.paths_dropped.emit(paths)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt's name
        """Wide enough for the header's buttons in full (a DCC adds two)."""
        margins = self.layout().contentsMargins()
        header = self._header.minimumSize().width() + margins.left() + margins.right()
        return QSize(max(self.LEAST_WIDTH, header), super().minimumSizeHint().height())

    # -- state ---------------------------------------------------------------------------

    @property
    def tab(self) -> int:
        return self.tab_group.checkedId()

    def set_tab(self, tab: int, emit: bool = True) -> None:
        self.tab_buttons[tab].setChecked(True)
        for view in (self.works, self.versions):
            view.itemDelegate().publish = tab == self.PUBLISH
        self._show_titles()
        self._show_mode()
        if emit:
            self.tab_changed.emit(tab)

    def set_counts(self, works: int | None, published: int = 0) -> None:
        """How many works the selection has and how many of them have a publish, shown
        on the tabs and in the publish band; None when nothing is selected."""
        self._counts = None if works is None else (works, published)
        names = ("Works", "Publish")
        for i, button in enumerate(self.tab_buttons):
            count = None if works is None else (works, published)[i]
            button.setText(names[i] if count is None else f"{names[i]}  {count}")
        self._show_mode()

    def _show_mode(self) -> None:
        publish = self.tab == self.PUBLISH
        self.publish_bar.setVisible(publish)
        if not publish:
            return
        works, published = self._counts or (0, 0)
        hidden = works - published
        if self._counts is None or not works:
            text = ""
        elif not published:
            text = "Nothing published here yet."
        elif hidden:
            text = f"{_works(hidden)} without a publish {'is' if hidden == 1 else 'are'} hidden."
        else:
            text = ""
        self.publish_text.setText(text)
        self.publish_bar.setVisible(bool(text))

    def _on_tab(self, tab: int) -> None:
        self.set_tab(tab)

    def add_action(self, button: QPushButton) -> QPushButton:
        self.actions.addWidget(button)
        return button

    def set_header(self, breadcrumb: str, title: str) -> None:
        self.breadcrumb.setText(breadcrumb)
        self.title.setText(title)

    def set_message(self, text: str) -> None:
        """Show ``text`` instead of the lists (nothing selected yet...); "" shows the lists."""
        self.empty.setText(text)
        self.empty.setVisible(bool(text))
        self.lists.setVisible(not text)

    # -- filter, chips and sort --------------------------------------------------------

    def set_display_ratio(self, ratio: float | None) -> None:
        """Frame the versions' thumbnails at the project's display ratio (Settings >
        Preview, TM5-165); None ("as captured") keeps the usual frame."""
        self._ratio = ratio
        delegate = self.versions.itemDelegate()
        if not isinstance(delegate, _VersionDelegate):
            return
        height = delegate.thumb_h
        default = round(THUMB_W * height / THUMB_H)
        width = default if not ratio else max(height, min(round(height * ratio), 160))
        if delegate.thumb_w != width:
            delegate.thumb_w = width
            self.versions.viewport().update()

    def set_compact(self, compact: bool) -> None:
        """The compact density: tighter margins, shorter work rows, small thumbnails."""
        works, versions = self.works.itemDelegate(), self.versions.itemDelegate()
        works.compact = versions.compact = compact
        versions.thumb_h = 40 if compact else THUMB_H
        self.layout().setContentsMargins(*((8, 6, 8, 6) if compact else (16, 14, 16, 12)))
        self.set_display_ratio(getattr(self, "_ratio", None))
        for view in (self.works, self.versions):
            view.doItemsLayout()  # the rows' heights changed
            view.viewport().update()

    def set_context(self, me: str, dcc: str | None, assignments: bool = True) -> None:
        """Who "Mine" and "Assigned to me" mean (the person's id), and the DCC "This DCC"
        means (None: the hub runs on its own, so it is off). ``assignments``: anyone in
        the project is assigned to a task; without, "Assigned to me" is off."""
        self.me = str(me or "")
        self.dcc = dcc or None
        chip = self.chips["this_dcc"]
        chip.setEnabled(self.dcc is not None)
        chip.setText(f"This DCC ({display_name(self.dcc)})" if self.dcc else "This DCC")
        chip.setToolTip(
            f"Only {display_name(self.dcc)} works" if self.dcc else "Open the hub from a DCC"
        )
        assigned = self.chips["assigned"]
        assigned.setEnabled(bool(assignments))
        assigned.setToolTip(
            "Works in tasks you are assigned to" if assignments else self.NO_ASSIGNMENTS
        )
        self.filters.restyle()

    def browse_state(self) -> dict[str, Any]:
        return {"sort": self.sort, **{k: self.chips[k].isChecked() for k, _t, _tip in self.CHIPS}}

    def set_browse_state(self, state: dict[str, Any]) -> None:
        self.sort = state.get("sort") if state.get("sort") in SORTS else "category"
        for key, _text, _tip in self.CHIPS:
            chip = self.chips[key]
            chip.blockSignals(True)
            chip.setChecked(bool(state.get(key)))
            chip.blockSignals(False)
        self.filters.restyle()
        self._show_sort()

    def set_sort(self, sort: str) -> None:
        self.sort = sort if sort in SORTS else "category"
        self._show_sort()
        self._browse_changed()

    def _show_sort(self) -> None:
        self.sort_button.setText(f"Sort: {SORTS[self.sort]} \u25be")

    def _sort_menu(self) -> None:
        menu = QMenu(self)
        for key, text in SORTS.items():
            action = menu.addAction(text, lambda k=key: self.set_sort(k))
            action.setCheckable(True)
            action.setChecked(key == self.sort)
        menu.exec(self.sort_button.mapToGlobal(self.sort_button.rect().bottomLeft()))

    def _browse_changed(self) -> None:
        self._refilter_works()
        self.browse_changed.emit()

    def shown_works(self) -> list[dict[str, Any]]:
        on = set(self.filters.active())
        chips = {k: k in on for k, _text, _tip in self.CHIPS}
        works = filter_works(
            self._all_works,
            self.work_filter.terms(),
            me=self.me,
            dcc=self.dcc,
            sort=self.sort,
            **chips,
        )
        if self.extra_filter is not None:
            works = [w for w in works if self.extra_filter(w)]
        return works

    def works_filtered(self) -> bool:
        """The works list may be hiding works: a filter word or a menu filter is on."""
        return self.work_filter.is_active() or bool(self.filters.active())

    def _refilter_works(self) -> None:
        self._fill_works(self.shown_works(), (self.selected_work() or {}).get("id"))

    def _refilter_versions(self) -> None:
        self._fill_versions(
            filter_versions(self._all_versions, self.version_filter.terms()),
            (self.selected_version() or {}).get("id"),
        )

    def _show_titles(self) -> None:
        """WORKS and VERSIONS, cyan in publish mode; yellow, with "shown / all", while a
        filter hides rows, so a filtered list never passes for everything."""
        works = self.tab == self.WORKS
        mode = "section" if works else "section-publish"
        for label, name, filtered, shown, total in (
            (
                self.works_title,
                "Works" if works else "Published works",
                self.works_filtered(),
                self.works.count(),
                len(self._all_works),
            ),
            (
                self.versions_title,
                "Versions" if works else "Publish versions",
                self.version_filter.is_active(),
                self.versions.count(),
                len(self._all_versions),
            ),
        ):
            label.setText(f"{name}   {shown} / {total}" if filtered else name)
            label.setToolTip(
                f"Filtered: showing {shown} of {total}. Clear the filters to see all."
                if filtered
                else ""
            )
            role = "section-filtered" if filtered else mode
            if label.property("role") != role:
                set_role(label, role)

    def set_works(self, works: list[dict[str, Any]], select: str | None = None) -> None:
        """Every work of the selection; the filter, chips and sort pick what is listed."""
        self._all_works = list(works)
        shown = self.shown_works()
        if select and all(w["id"] != select for w in shown):
            if any(w["id"] == select for w in self._all_works):
                self.clear_filters()  # asked for a work the filter hides: show it
                shown = self.shown_works()
        # A reload re-reads the selected work's versions even when it stays selected:
        # that is where versions other machines wrote come in.
        self._fill_works(shown, select, force_emit=True)

    def clear_filters(self) -> None:
        """Clear the works' filter words and menu filters (the sort stays)."""
        self.work_filter.clear(emit=False)
        self.filters.clear(emit=False)

    def _fill_works(
        self, works: list[dict[str, Any]], select: str | None = None, force_emit: bool = False
    ) -> None:
        previous = (self.selected_work() or {}).get("id")
        current = select or previous
        self.works.blockSignals(True)
        self.works.clear()
        chosen = None
        for work in works:
            item = QListWidgetItem()
            item.setData(ITEM_ROLE, work)
            item.setToolTip(work_tip(work))
            self.works.addItem(item)
            if work["id"] == current:
                chosen = item
        self.works.blockSignals(False)
        if chosen is None and self.works.count():
            chosen = self.works.item(0)
        self._show_titles()
        if chosen is None:
            self.work_selected.emit(None)
        elif not force_emit and previous is not None and chosen.data(ITEM_ROLE)["id"] == previous:
            # Refiltering kept the same work: select it quietly, so its versions are not
            # read again and its files not checked again on every keystroke.
            self.works.blockSignals(True)
            self.works.setCurrentItem(chosen)
            self.works.blockSignals(False)
        else:
            self.works.setCurrentItem(chosen)

    def set_versions(
        self, versions: list[dict[str, Any]], select: str | None = None, asked: bool = False
    ) -> None:
        """Every version of the work, ``select`` picked; the filter decides what is listed.
        ``asked``: ``select`` was asked for, so a filter that hides it is cleared."""
        self._all_versions = list(versions)
        shown = filter_versions(versions, self.version_filter.terms())
        if (
            asked
            and all(v["id"] != select for v in shown)
            and any(v["id"] == select for v in versions)
        ):
            self.version_filter.clear(emit=False)
            shown = self._all_versions
        self._fill_versions(shown, select)

    def _fill_versions(self, versions: list[dict[str, Any]], select: str | None = None) -> None:
        current = select or (self.selected_version() or {}).get("id")
        self.versions.blockSignals(True)
        self.versions.clear()
        chosen = None
        for version in versions:
            item = QListWidgetItem()
            item.setData(ITEM_ROLE, version)
            item.setToolTip(_row_tip(version))
            self.versions.addItem(item)
            if version["id"] == current:
                chosen = item
        self.versions.blockSignals(False)
        self._show_titles()
        if chosen is None and self.versions.count():
            chosen = self.versions.item(0)
        if chosen is not None:
            self.versions.setCurrentItem(chosen)
            self.versions.scrollToItem(chosen)
        else:
            self.version_selected.emit(None)

    def _thumbnail_loaded(self, _path: str) -> None:
        self.versions.viewport().update()

    def forget_missing_animations(self) -> None:
        """Ask again on the next hover about thumbnails that did not play (Refresh): one
        read while it was still being written or synced may play now."""
        self._animated = {p: v for p, v in self._animated.items() if v}

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt's name
        # Closing the hub deletes the list before its viewport stops sending events
        # (Windows): never touch a deleted list, or each event prints an error.
        kind = event.type()
        if (
            kind in (QEvent.Type.MouseMove, QEvent.Type.Leave)
            and watched is self._versions_viewport
            and shiboken6.isValid(self.versions)
        ):
            if kind == QEvent.Type.MouseMove:
                item = self.versions.itemAt(event.position().toPoint())
                version = (item.data(ITEM_ROLE) if item is not None else None) or {}
                self.play_thumbnail(version.get("thumb", version.get("thumbnail_path")))
            else:
                self.play_thumbnail(None)
        return False

    def play_thumbnail(self, path: str | None) -> None:
        """Play the animated thumbnail at ``path`` in its row; None stops it. Only a .gif
        or .webp is looked at, once per path, and only when the mouse reaches it."""
        delegate = self.versions.itemDelegate()
        if not isinstance(delegate, _VersionDelegate):
            return
        playing = delegate.playing
        if playing is not None and playing[0] == path:
            return
        if playing is not None:
            playing[1].stop()
            playing[1].deleteLater()
            delegate.playing = None
            self.versions.viewport().update()
        if not path or not path.lower().endswith(ANIMATED):
            return
        found = self._animated.get(path)
        if found is None:
            found = is_animated(path)
            if found or os.path.exists(path):  # a missing file may still be syncing
                self._animated[path] = found
        if found:
            movie = QMovie(path, parent=self)
            movie.frameChanged.connect(lambda _n, p=path: self._repaint_playing(p))
            delegate.playing = (path, movie)
            movie.start()

    def _repaint_playing(self, path: str) -> None:
        """Repaint only the rows in view showing the animated thumbnail at ``path``, each
        frame. Rows are looked up again every time, so a refreshed list is safe; rows out of
        view need no repaint (reading a row copies its whole dict)."""
        view = self.versions
        viewport = view.viewport()
        area = viewport.rect()
        top = view.indexAt(area.topLeft()).row()
        bottom = view.indexAt(area.bottomLeft()).row()
        for i in range(max(top, 0), (bottom if bottom >= 0 else view.count() - 1) + 1):
            item = view.item(i)
            version = item.data(ITEM_ROLE) or {}
            if version.get("thumb", version.get("thumbnail_path")) == path:
                viewport.update(view.visualItemRect(item))

    def update_rows(self, view: QListWidget, change) -> None:
        """Replace each row's item with ``change(item)`` in place: no selection change,
        no signals, just a repaint."""
        tip = work_tip if view is self.works else _row_tip
        for i in range(view.count()):
            item = view.item(i)
            old = item.data(ITEM_ROLE)
            new = change(old)
            if new is not old and new != old:
                item.setData(ITEM_ROLE, new)
                item.setToolTip(tip(new))

    def show_author_names(self) -> None:
        """The works' tooltips name their creator: write them again."""
        for i in range(self.works.count()):
            item = self.works.item(i)
            item.setToolTip(work_tip(item.data(ITEM_ROLE) or {}))

    def selected_work(self) -> dict[str, Any] | None:
        item = self.works.currentItem()
        return item.data(ITEM_ROLE) if item else None

    def selected_version(self) -> dict[str, Any] | None:
        item = self.versions.currentItem()
        return item.data(ITEM_ROLE) if item else None

    def selected_versions(self) -> list[dict[str, Any]]:
        """Every selected version (several with Shift or Ctrl), in list order."""
        return [
            self.versions.item(i).data(ITEM_ROLE)
            for i in range(self.versions.count())
            if self.versions.item(i).isSelected()
        ]

    def _menu(self, view: QListWidget, signal, pos) -> None:
        item = view.itemAt(pos)
        if item is None:
            if view is self.works:
                self.blank_menu.emit(view.viewport().mapToGlobal(pos))
            return
        if not item.isSelected():
            view.setCurrentItem(item)
        else:  # keep a multiple selection for a batch action
            view.setCurrentItem(item, QItemSelectionModel.SelectionFlag.NoUpdate)
        signal.emit(item.data(ITEM_ROLE), view.viewport().mapToGlobal(pos))


def _works(count: int, word: str = "") -> str:
    """``3 works``, ``1 work``; with ``word``: ``2 more works``."""
    noun = "work" if count == 1 else "works"
    return " ".join(str(p) for p in (count, word, noun) if p != "")


def creator_text(work: dict[str, Any]) -> str:
    """Who made a work, by name: in a studio project ``created_by`` is the person's id."""
    return author_name(str(work.get("created_by") or ""))


def dropped_paths(mime) -> list[str]:
    """The local files and folders in a drop, in the order given, written as this OS
    writes paths (Qt gives forward slashes on Windows too)."""
    if mime is None or not mime.hasUrls():
        return []
    return [
        os.path.normpath(url.toLocalFile())
        for url in mime.urls()
        if url.isLocalFile() and url.toLocalFile()
    ]
