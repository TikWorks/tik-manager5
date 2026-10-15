"""The middle pane: the selected task or category's works and their versions.

Two tabs, as TM4's Work / Publish switch: Works lists work versions, Publish lists the
publish versions made from each work. Rows are drawn by delegates so a version shows its
thumbnail, number, badges (published, live, open by...), author, time and notes at a glance.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QItemSelectionModel, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub import theme
from tik_manager5_hub.dccs import display_name
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.display import (
    dcc_badge,
    deleted_text,
    omitted_text,
    open_by_text,
    resized,
    version_meta,
)
from tik_manager5_hub.views.thumbs import thumbnails

__all__ = ["WorksPanel", "ITEM_ROLE"]

ITEM_ROLE = Qt.ItemDataRole.UserRole + 2
THUMB_W, THUMB_H = 112, 64


def _rounded(painter: QPainter, rect: QRect, radius: float, color: QColor) -> None:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    painter.fillPath(path, color)


def _badge(painter: QPainter, x: int, y: int, text: str, fg: str, bg: str, font: QFont) -> int:
    """Draw a small pill at (x, y) (its vertical centre); return its right edge."""
    painter.setFont(font)
    width = painter.fontMetrics().horizontalAdvance(text) + 12
    rect = QRect(x, y - 9, width, 18)
    _rounded(painter, rect, 4, QColor(bg))
    painter.setPen(QColor(fg))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
    return rect.right()


class _RowDelegate(QStyledItemDelegate):
    def _background(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        palette = theme.current()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        rect = option.rect.adjusted(0, 2, -2, -2)
        if selected:
            _rounded(painter, rect, 8, QColor(palette.accent_soft))
        elif hovered:
            _rounded(painter, rect, 8, QColor(palette.hover))

    def _font(self, option, delta: int = 0, bold: bool = False) -> QFont:
        return resized(option.font, delta, bold)


class _WorkDelegate(_RowDelegate):
    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(200, 50)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        work: dict[str, Any] = index.data(ITEM_ROLE) or {}
        palette = theme.current()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._background(painter, option, index)
        rect = option.rect
        badge = QRect(rect.left() + 8, rect.center().y() - 15, 30, 30)
        _rounded(painter, badge, 6, QColor(palette.contrast_soft))
        painter.setPen(QColor(palette.contrast))
        painter.setFont(self._font(option, -2, bold=True))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, dcc_badge(work.get("dcc")))
        x = badge.right() + 10
        omitted = work.get("status") == "omitted" or bool(work.get("publish_omitted"))
        deleted = bool(work.get("deleted")) or omitted
        name_font = self._font(option, 0, bold=True)
        name_font.setStrikeOut(deleted)
        painter.setFont(name_font)
        painter.setPen(QColor(palette.muted if deleted else palette.text))
        metrics = painter.fontMetrics()
        name = metrics.elidedText(
            str(work.get("label", "")), Qt.TextElideMode.ElideRight, rect.right() - x - 8
        )
        painter.drawText(QRect(x, rect.top() + 7, rect.right() - x, 18), 0, name)
        painter.setFont(self._font(option, -1))
        line = display_name(work.get("dcc"))
        if work.get("category_label"):
            line = f"{work['category_label']}  ·  {line}"
        if omitted:
            line = f"{line}  ·  {'publish ' if work.get('publish_omitted') else ''}omitted"
        painter.setPen(QColor(palette.muted))
        painter.drawText(QRect(x, rect.top() + 26, rect.width(), 18), 0, line)
        who = open_by_text(work.get("open_by") or [])
        if who:
            lx = x + painter.fontMetrics().horizontalAdvance(line) + 8
            painter.setBrush(QColor(palette.live))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(lx, rect.top() + 32, 6, 6)
            painter.setPen(QColor(palette.live))
            painter.drawText(QRect(lx + 10, rect.top() + 26, rect.width(), 18), 0, who)
        painter.restore()


class _VersionDelegate(_RowDelegate):
    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(300, THUMB_H + 12)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        version: dict[str, Any] = index.data(ITEM_ROLE) or {}
        palette = theme.current()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._background(painter, option, index)
        rect = option.rect
        thumb_rect = QRect(rect.left() + 8, rect.top() + 6, THUMB_W, THUMB_H)
        source = version.get("thumb", version.get("thumbnail_path"))
        pixmap = thumbnails().get(source, THUMB_W, THUMB_H, fit=True)
        _rounded(painter, thumb_rect, 6, QColor(palette.thumb))
        if pixmap is not None:
            # Letterboxed, never cropped (TM5-151): the whole image, in the middle.
            size = pixmap.deviceIndependentSize().toSize()
            target = QRect(0, 0, size.width(), size.height())
            target.moveCenter(thumb_rect.center())
            path = QPainterPath()
            path.addRoundedRect(thumb_rect, 6, 6)
            painter.setClipPath(path)
            painter.drawPixmap(target, pixmap)
            painter.setClipping(False)
        elif version.get("card") and (
            not source or thumbnails().missing(source, THUMB_W, THUMB_H, True)
        ):
            # No image at all: a card naming the file type, as TM4's file works had.
            painter.setPen(QColor(palette.accent))
            painter.setFont(self._font(option, 3, bold=True))
            painter.drawText(
                thumb_rect.adjusted(0, -8, 0, -8), Qt.AlignmentFlag.AlignCenter, version["card"]
            )
            painter.setPen(QColor(palette.muted))
            painter.setFont(self._font(option, -2))
            painter.drawText(
                thumb_rect.adjusted(0, 26, 0, 0),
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
        title_font = self._font(option, 2, bold=True)
        title_font.setStrikeOut(deleted)
        painter.setFont(title_font)
        painter.setPen(QColor(palette.muted if deleted else palette.text))
        title = version.get("number_text", "")
        painter.drawText(QRect(x, rect.top() + 8, 200, 20), 0, title)
        bx = x + painter.fontMetrics().horizontalAdvance(title) + 8
        small = self._font(option, -2, bold=True)
        cy = rect.top() + 18
        for text, fg, bg in version.get("badges", []):
            bx = _badge(painter, bx, cy, text, palette[fg], palette[bg], small) + 6
        for who in version.get("open_by_names", []):
            painter.setBrush(QColor(palette.live))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(bx, cy - 3, 6, 6)
            painter.setPen(QColor(palette.live))
            painter.setFont(self._font(option, -1))
            text = f"open by {who}"
            painter.drawText(QRect(bx + 10, cy - 9, 300, 18), Qt.AlignmentFlag.AlignVCenter, text)
            bx += 10 + painter.fontMetrics().horizontalAdvance(text) + 10
        painter.setFont(self._font(option, -1))
        painter.setPen(QColor(palette.muted))
        painter.drawText(
            QRect(x, rect.top() + 29, rect.right() - x, 18),
            0,
            version_meta(record, body.get("dcc")),
        )
        painter.setFont(self._font(option, 0))
        painter.setPen(QColor(palette.text))
        notes = str(version.get("notes") or "").splitlines()
        if notes:
            text = painter.fontMetrics().elidedText(
                notes[0], Qt.TextElideMode.ElideRight, rect.right() - x - 10
            )
            painter.drawText(QRect(x, rect.top() + 47, rect.right() - x, 18), 0, text)
        painter.restore()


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

    WORKS, PUBLISH = 0, 1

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
        self.breadcrumb = QLabel("")
        set_role(self.breadcrumb, "muted")
        self.title = QLabel("")
        set_role(self.title, "title")
        titles.addWidget(self.breadcrumb)
        titles.addWidget(self.title)
        header.addLayout(titles, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(6)
        header.addLayout(self.actions)
        layout.addLayout(header)

        tabs = QHBoxLayout()
        tabs.setSpacing(0)
        self.tab_group = QButtonGroup(self)
        self.tab_buttons = []
        for i, text in enumerate(("Works", "Publish")):
            button = QPushButton(text)
            button.setCheckable(True)
            set_role(button, "tab")
            self.tab_group.addButton(button, i)
            tabs.addWidget(button)
            self.tab_buttons.append(button)
        self.tab_buttons[0].setChecked(True)
        tabs.addStretch(1)
        self.tab_group.idClicked.connect(self._on_tab)
        layout.addLayout(tabs)

        self.lists = QWidget()
        columns = QHBoxLayout(self.lists)
        columns.setContentsMargins(0, 4, 0, 0)
        columns.setSpacing(12)
        left = QVBoxLayout()
        works_title = QLabel("WORKS")
        set_role(works_title, "section")
        left.addWidget(works_title)
        self.works = _list(_WorkDelegate())
        left.addWidget(self.works, 1)
        right = QVBoxLayout()
        self.versions_title = QLabel("VERSIONS")
        set_role(self.versions_title, "section")
        right.addWidget(self.versions_title)
        self.versions = _list(_VersionDelegate())
        self.versions.setUniformItemSizes(True)
        # Shift or Ctrl picks several, to delete them at once (TM5-148).
        self.versions.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        right.addWidget(self.versions, 1)
        thumbnails().loaded.connect(self._thumbnail_loaded)
        columns.addLayout(left, 2)
        columns.addLayout(right, 3)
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

    # -- state ---------------------------------------------------------------------------

    @property
    def tab(self) -> int:
        return self.tab_group.checkedId()

    def set_tab(self, tab: int, emit: bool = True) -> None:
        self.tab_buttons[tab].setChecked(True)
        self.versions_title.setText("VERSIONS" if tab == self.WORKS else "PUBLISH VERSIONS")
        if emit:
            self.tab_changed.emit(tab)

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

    def set_works(self, works: list[dict[str, Any]], select: str | None = None) -> None:
        current = select or (self.selected_work() or {}).get("id")
        self.works.blockSignals(True)
        self.works.clear()
        chosen = None
        for work in works:
            item = QListWidgetItem()
            item.setData(ITEM_ROLE, work)
            item.setToolTip(
                omitted_text(work.get("publish_omitted") or work.get("omitted"))
                or deleted_text(work.get("deleted_info"))
            )
            self.works.addItem(item)
            if work["id"] == current:
                chosen = item
        self.works.blockSignals(False)
        if chosen is None and self.works.count():
            chosen = self.works.item(0)
        if chosen is not None:
            self.works.setCurrentItem(chosen)
        else:
            self.work_selected.emit(None)

    def set_versions(self, versions: list[dict[str, Any]], select: str | None = None) -> None:
        current = select or (self.selected_version() or {}).get("id")
        self.versions.blockSignals(True)
        self.versions.clear()
        chosen = None
        for version in versions:
            item = QListWidgetItem()
            item.setData(ITEM_ROLE, version)
            item.setToolTip(deleted_text(version.get("deleted_info")))
            self.versions.addItem(item)
            if version["id"] == current:
                chosen = item
        self.versions.blockSignals(False)
        if chosen is None and self.versions.count():
            chosen = self.versions.item(0)
        if chosen is not None:
            self.versions.setCurrentItem(chosen)
            self.versions.scrollToItem(chosen)
        else:
            self.version_selected.emit(None)

    def _thumbnail_loaded(self, _path: str) -> None:
        self.versions.viewport().update()

    def update_rows(self, view: QListWidget, change) -> None:
        """Replace each row's item with ``change(item)`` in place: no selection change,
        no signals, just a repaint."""
        for i in range(view.count()):
            item = view.item(i)
            old = item.data(ITEM_ROLE)
            new = change(old)
            if new is not old and new != old:
                item.setData(ITEM_ROLE, new)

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


def dropped_paths(mime) -> list[str]:
    """The local files and folders in a drop, in the order given."""
    if mime is None or not mime.hasUrls():
        return []
    return [url.toLocalFile() for url in mime.urls() if url.isLocalFile() and url.toLocalFile()]
