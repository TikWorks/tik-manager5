"""The right pane: the selected work version or publish version in full.

A work version shows its thumbnail, notes, who has it open and its scene file, with Open in
<DCC> and Open folder. A publish version shows its elements, where it came from, what it
consumed, and Import / Reference into the attached DCC.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QMovie, QPainter
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from tik_manager5.media import VIDEO_EXTENSIONS
from tik_manager5.plugins.ingest import bundle_extensions, rank_ingestors
from tik_manager5_hub import theme
from tik_manager5_hub.dccs import display_name, has_scene_for, normalise_dcc
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views import details_parts
from tik_manager5_hub.views.details_parts import (
    ElementInfo,
    FoldSection,
    NoticeRow,
    avatar,
    icon,
    icon_button,
    lay_out_now,
    play_badge,
    split_button,
)
from tik_manager5_hub.views.display import initials, local_time, version_meta
from tik_manager5_hub.views.task_status import in_review
from tik_manager5_hub.views.thumbnail_tools import ANIMATED, PICKABLE, is_animated
from tik_manager5_hub.views.thumbs import thumbnails

if TYPE_CHECKING:
    from tik_manager5_hub.views.review_block import ReviewBlock

__all__ = ["DetailsPanel", "ThumbPreview", "issue_badge", "parse_ratio"]

PREVIEW_W, PREVIEW_H = 366, 206
#: The biggest the thumbnail shows, whatever the panel's width: this high, and as wide as the
#: widest display ratio (2.39:1) makes it.
PREVIEW_MAX_W, PREVIEW_MAX_H = 1004, 420


def parse_ratio(text: Any) -> float | None:
    """``"16:9"`` -> 1.777...; None for "as captured" or anything unreadable."""
    try:
        w, h = (float(v) for v in str(text).split(":"))
    except ValueError:
        return None
    return w / h if w > 0 and h > 0 else None


class ThumbPreview(QLabel):
    """The big thumbnail: letterboxed in a frame of the project's display ratio (TM5-151),
    an animated GIF or WebP plays while the mouse is over it, a click opens the lightbox.

    TM4 kept its thumbnail options on the image itself; so does this. While the mouse is
    over it, buttons along its bottom edge re-take it from the DCC's view, snapshot a
    screen region or use a file; right-click gives the same and more; an image, GIF or
    WebP file dropped on it becomes the thumbnail."""

    clicked = Signal()
    #: Right-click, at this global position.
    menu_requested = Signal(QPoint)
    #: Replace the thumbnail: (source, path); path is a dropped file, else "".
    replace_requested = Signal(str, str)

    def __init__(self, path: str | None, fallback: str, ratio: float | None):
        super().__init__(fallback)
        self.path, self.ratio = path, ratio
        self.image = None
        self.movie: QMovie | None = None
        # Whether self.path animates, found on the first hover: the file is write-once
        # (TM5-151), so the answer holds and each hover need not read the file again.
        self._animated: bool | None = None
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if ratio:
            # Its height follows its width through heightForWidth. Setting a fixed height
            # from resizeEvent re-entered the layout pass and could crash Qt.
            policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            policy.setHeightForWidth(True)
            self.setSizePolicy(policy)
            self.setMinimumHeight(90)
            self.setMaximumHeight(PREVIEW_MAX_H)
        else:
            self.setFixedHeight(PREVIEW_H)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(1)  # the image scales down with a narrow panel
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click or press Space for the full view. Right-click to replace it.")
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(
            lambda pos: self.menu_requested.emit(self.mapToGlobal(pos))
        )
        set_role(self, "thumb")
        #: The buttons shown while the mouse is over it; empty when it cannot be replaced.
        self.tools = QWidget(self)
        self.tools.setObjectName("thumbTools")
        self.tools.setStyleSheet(TOOL_STYLE)
        row = QHBoxLayout(self.tools)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.buttons: dict[str, QPushButton] = {}
        self.tools.hide()
        #: The play button on the bottom-left corner, when there is a preview.
        self.badge: QPushButton | None = None

    def set_replace_tools(self, tools: list[tuple[str, str, str]]) -> None:
        """The hover buttons, as ``(source, text, tooltip)``; none turns replacing off
        here, drops included."""
        row = self.tools.layout()
        for source, text, tip in tools:
            button = QPushButton(text, self.tools)
            button.setToolTip(tip)
            button.setCursor(Qt.CursorShape.ArrowCursor)
            button.clicked.connect(lambda _c=False, s=source: self.replace_requested.emit(s, ""))
            row.addWidget(button)
            self.buttons[source] = button
        self.tools.adjustSize()
        self.setAcceptDrops(bool(tools))
        self._place_tools()

    def _place_tools(self) -> None:
        hint = self.tools.sizeHint()
        self.tools.resize(hint)
        self.tools.move(self.width() - hint.width() - 8, self.height() - hint.height() - 8)

    def place_badge(self) -> None:
        if self.badge is not None:
            self.badge.move(10, self.height() - self.badge.height() - 10)
            self.badge.show()
            self.badge.raise_()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._place_tools()
        self.place_badge()

    def set_image(self, pixmap) -> None:
        if pixmap is not None:
            self.image = pixmap
            self.setText("")
            self.update()

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return bool(self.ratio)

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        if not self.ratio:
            return PREVIEW_H
        return max(90, min(PREVIEW_MAX_H, round(width / self.ratio)))

    def sizeHint(self) -> QSize:  # noqa: N802
        width = max(PREVIEW_W, 1)
        return QSize(width, self.heightForWidth(width))

    def paintEvent(self, event) -> None:  # noqa: N802
        frame = self.movie.currentPixmap() if self.movie is not None else self.image
        if frame is None or frame.isNull():
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 60))
        size = (
            frame.deviceIndependentSize()
            .toSize()
            .scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        )
        target = QRect(0, 0, size.width(), size.height())
        target.moveCenter(self.rect().center())
        painter.drawPixmap(target, frame)

    def enterEvent(self, event) -> None:  # noqa: N802
        super().enterEvent(event)
        if self.buttons:
            self._place_tools()
            self.tools.show()
            self.tools.raise_()
        if self.movie is None and self._is_animated():
            self.movie = QMovie(self.path, parent=self)
            self.movie.frameChanged.connect(lambda _n: self.update())
            self.movie.start()

    def _is_animated(self) -> bool:
        if self._animated is None:
            found = is_animated(self.path)
            # Only an animated file not there yet (still syncing) is asked again on the
            # next hover; a still image is never animated, so it needs no stat.
            if (
                found
                or not self.path
                or not self.path.lower().endswith(ANIMATED)
                or os.path.exists(self.path)
            ):
                self._animated = found
            return found
        return self._animated

    def leaveEvent(self, event) -> None:  # noqa: N802
        super().leaveEvent(event)
        self.tools.hide()
        if self.movie is not None:
            self.movie.stop()
            self.movie.deleteLater()
            self.movie = None
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    # -- drops: an image file becomes the thumbnail --------------------------------------

    @staticmethod
    def dropped_image(mime) -> str:
        """The one local image file in a drag, else ""."""
        urls = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()] if mime.hasUrls() else []
        if len(urls) == 1 and urls[0].lower().endswith(PICKABLE):
            return os.path.normpath(urls[0])
        return ""

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if self.dropped_image(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        self.dragEnterEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        path = self.dropped_image(event.mimeData())
        if not path:
            event.ignore()
            return
        event.acceptProposedAction()
        self.replace_requested.emit("file", path)


#: The hover buttons: pills that read on any image, light or dark.
TOOL_STYLE = """
#thumbTools QPushButton {
    background: rgba(12, 14, 18, 200); color: white; border: 1px solid rgba(255,255,255,50);
    border-radius: 11px; padding: 4px 11px; margin: 0; min-width: 0; min-height: 0;
    font-size: 12px;
}
#thumbTools QPushButton:hover { background: rgba(12, 14, 18, 235); border-color: #ff8a00; }
"""


def _label(text: str, role: str = "", wrap: bool = True) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(wrap)
    if wrap:
        # A wrapped label is as narrow as the panel lets it be; one long word (a path,
        # a link in the notes) must never push the panel wider than the window.
        label.setMinimumWidth(1)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    if role:
        set_role(label, role)
    return label


def origin_text(body: dict[str, Any], number: int, numbers: dict[str, int]) -> str:
    """Where a work version came from, when it is worth saying: a publish (Work from
    Publish), or a version older than the one before it (a fork). ``numbers``: the work's
    version numbers by id. Every Increment records its source, so a plain increment
    says nothing."""
    if body.get("from_publish_version"):
        return "Saved from a publish version (Work from Publish)."
    source = body.get("derived_from")
    if not source:
        return ""
    source_number = numbers.get(str(source))
    if source_number is None:
        return "Saved from another version (a fork)."
    if source_number == number - 1:
        return ""
    return f"Saved from v{source_number:03d} (a fork)."


class DetailsPanel(QFrame):
    """Buttons emit what to do; the main window does it."""

    open_requested = Signal(object)
    reveal_requested = Signal(str)
    edit_notes_requested = Signal(object)
    #: Every field of the version, its history and links (TM5-160).
    info_requested = Signal(object)
    #: Bring one element in: (publish version, element, ingestor name, "import" or "reference").
    ingest_requested = Signal(object, object, str, str, object)
    #: Bring in chosen pieces of a bundle element: (publish version, element).
    bundle_requested = Signal(object, object)
    #: Promote a publish version (it asks first).
    promote_requested = Signal(object)
    #: Show what a version used and who uses its work's publish (TM5-30).
    dependencies_requested = Signal(object)
    #: Open a publish version's source and save it as a new work version (TM5-115).
    work_from_publish_requested = Signal(object)
    #: Open a publish version's scene element read-only (TM5-166).
    read_only_requested = Signal(object)
    #: Publish a work version's file or folder as it is (TM5-107).
    snapshot_requested = Signal(object)
    #: Open a published file in the viewer set for its type (Settings > Viewers).
    view_requested = Signal(str)
    #: The lightbox on the shown version's thumbnail (TM5-151).
    thumbnail_requested = Signal(object)
    #: The thumbnail's right-click menu: (version, global position).
    thumbnail_menu_requested = Signal(object, QPoint)
    #: Replace the shown version's thumbnail: (version, source, dropped file or "").
    thumbnail_replace_requested = Signal(object, str, str)
    #: Fix or Select a quick check's finding in the attached DCC: (version, plugin,
    #: "fix" or "select") (TM5-108).
    check_requested = Signal(object, str, str)
    #: Send the version for review, or take it back out.
    send_review_requested = Signal(object)
    withdraw_review_requested = Signal(object)
    #: Open the review of a version at one of its notes ("": the version) (TM5-200).
    review_requested = Signal(str, str)
    #: Tick a review note as answered, or reopen it: (version id, note id, answered).
    review_resolve_requested = Signal(str, str, bool)
    #: Answer a review note: (version id, review id, note id, text).
    review_reply_requested = Signal(str, str, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        set_role(self, "panel")
        self.dcc: dict[str, Any] | None = None
        #: The work version open in the attached DCC: its quick checks can be fixed there.
        self.open_work_version: str | None = None
        #: The attached DCC's ingestors (``dcc.ingestors``); None until they are known.
        self.ingestors: list[dict[str, Any]] | None = None
        #: The ingestor last used per element role, to start "Ingest with" on.
        self.preferred: dict[str, str] = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        self.content = QWidget()
        scroll.setWidget(self.content)
        self.body = QVBoxLayout(self.content)
        self.body.setContentsMargins(16, 16, 16, 16)
        self.body.setSpacing(6)
        self._preview_label: ThumbPreview | None = None
        self._preview_path: str | None = None
        #: Notices about the shown version, one row each, under its main button.
        self.notices = QVBoxLayout()
        #: The controls that need the version's file, off when it is not on this machine.
        self._open_controls: list[Any] = []
        #: The version whose issues the user folded away; they stay folded while it shows.
        self._issues_folded: str | None = None
        #: The id of the version shown, so late answers for another one are dropped.
        self._shown_id: str | None = None
        #: The Review block; None for a version that was never sent for review.
        self.review_block: ReviewBlock | None = None
        self.dependencies_fold: FoldSection | None = None
        #: How many works use the shown publish version; None until it is known.
        self.used_by_count: int | None = None
        self._uses_count = 0
        self._used_by_box = QVBoxLayout()
        #: The version whose validations the user folded away, the same way.
        self._validations_folded: str | None = None
        #: The project's thumbnail display ratio (W / H), None for "as captured".
        self.display_ratio: float | None = 16 / 9
        thumbnails().loaded.connect(self._thumbnail_loaded)
        self.show_nothing()

    # -- building ------------------------------------------------------------------------

    def _start(self, version: dict[str, Any]) -> None:
        """A new selection reopens what needs it and starts at the top; a redraw of the
        same version (after a Reference, a Promote, a refresh) keeps the reader's place."""
        bar = self.scroll.verticalScrollBar()
        if version.get("id") != self._shown_id:
            self._issues_folded = self._validations_folded = None
            place = 0
        else:
            place = bar.value()
        self._shown_id = version.get("id")
        # Tied to the bar: a panel closed before the timer fires is left alone.
        QTimer.singleShot(0, bar, lambda: bar.setValue(min(place, bar.maximum())))

    def _clear(self, version: dict[str, Any] | None = None) -> None:
        """Empty the panel for ``version``; the Review block stays when it is that
        version's, so a redraw never loses a reply being typed."""
        kept = self.review_block
        if kept is not None and (
            version is None or not version.get("review") or kept.version_id != version.get("id")
        ):
            kept = self.review_block = None
        if kept is not None:
            # Not takeAt: the item it gives lives on, and the block's next one then keeps
            # the height it first had. ``_review`` places it again.
            self.body.removeWidget(kept)
        self._preview_label, self._preview_path = None, None
        self._open_controls = []
        self.dependencies_fold = None
        self.used_by_count = None
        while self.body.count():
            item = self.body.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # Off the panel at once, so a lookup never finds the version shown before.
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
            elif item.layout() is not None:
                _delete_layout(item.layout())

    def _preview(self, version: dict[str, Any]) -> None:
        path = version.get("thumb", version.get("thumbnail_path"))
        fallback = version.get("number_text", "")
        if not path and version.get("card"):
            fallback = f"{version['card']}\n{fallback}"
        preview = ThumbPreview(path, fallback, self.display_ratio)
        preview.clicked.connect(lambda: self.thumbnail_requested.emit(version))
        preview.menu_requested.connect(lambda pos: self.thumbnail_menu_requested.emit(version, pos))
        if not version.get("deleted"):
            preview.set_replace_tools(self.thumbnail_tools())
        preview.replace_requested.connect(
            lambda source, path: self.thumbnail_replace_requested.emit(version, source, path)
        )
        self._preview_label, self._preview_path = preview, path
        self._set_preview(self._thumbnail(path))
        self.body.addWidget(preview)
        self.body.addSpacing(8)

    def thumbnail_tools(self) -> list[tuple[str, str, str]]:
        """The thumbnail's hover buttons: re-take from the attached DCC's view when it has
        one, a screen region, a file."""
        tools = []
        if (self.dcc or {}).get("can_capture_thumbnail"):
            name = display_name(self.dcc.get("name"))
            tools.append(("viewport", "Re-take", f"Re-take the thumbnail from the {name} view"))
        tools.append(("screen", "Region", "Snapshot a region of the screen"))
        tools.append(("file", "File", "Use an image, GIF or WebP file (or drop one here)"))
        return tools

    def _thumbnail(self, path: str | None):
        """The thumbnail with every pixel this screen can show of it (TM5-195)."""
        scale = self.devicePixelRatioF()
        return thumbnails().get(
            path, round(PREVIEW_MAX_W * scale), round(PREVIEW_MAX_H * scale), fit=True
        )

    def _set_preview(self, pixmap) -> None:
        if pixmap is not None and self._preview_label is not None:
            self._preview_label.set_image(pixmap)

    def _thumbnail_loaded(self, path: str) -> None:
        if path and path == self._preview_path:
            self._set_preview(self._thumbnail(path))

    def _ingest_row(
        self, version: dict[str, Any], element: dict[str, Any], into: QVBoxLayout
    ) -> None:
        """ "Ingest with", Follow, and Reference / Import for one element; nothing when no
        ingestor of the attached DCC takes it."""
        role = str(element.get("role", ""))
        ranked = rank_ingestors(
            self.ingestors or [],
            role,
            str(element.get("path", "")),
            folder=bundle_extensions(element),
        )
        dcc = display_name((self.dcc or {}).get("name"))
        deleted = bool(version.get("deleted"))
        follow = None
        if ranked:
            row = QHBoxLayout()
            row.setSpacing(6)
            choice = QComboBox()
            # Shrinks with a narrow panel instead of pushing it wider.
            choice.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            choice.setMinimumContentsLength(6)
            choice.setObjectName(f"ingest_with:{role}")
            choice.setToolTip(f"The {dcc} ingestor that brings this element in")
            for entry in ranked:
                choice.addItem(entry["label"], entry)
                choice.setItemData(
                    choice.count() - 1, entry.get("description") or "", Qt.ItemDataRole.ToolTipRole
                )
            names = [e["name"] for e in ranked]
            if self.preferred.get(role) in names:
                choice.setCurrentIndex(names.index(self.preferred[role]))
            row.addWidget(choice, 1)
            if version.get("follows"):
                follow = QComboBox()
                follow.setObjectName(f"follow:{role}")
                follow.setSizeAdjustPolicy(
                    QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
                )
                follow.setMinimumContentsLength(6)
                follow.setToolTip(
                    "Pinned keeps this version. Following LIVE or PROMOTED brings it in from "
                    "that folder, so the scene moves with the branch."
                )
                follow.addItem(f"Pinned to {version.get('number_text', '')}", None)
                for branch in version["follows"]:
                    follow.addItem(f"Follow {branch.upper()}", branch)
                row.addWidget(follow, 1)
            into.addLayout(row)
        line = QHBoxLayout()
        line.setSpacing(6)
        buttons = {}
        if ranked:
            for mode in ("reference", "import"):
                button = QPushButton(mode.title())
                button.setObjectName(f"{mode}:{role}")
                set_role(button, "primary-publish" if mode == "reference" else "small")
                button.clicked.connect(
                    lambda _=False, m=mode: self.ingest_requested.emit(
                        version,
                        element,
                        choice.currentData()["name"],
                        m,
                        follow.currentData() if follow is not None else None,
                    )
                )
                line.addWidget(button)
                buttons[mode] = button
                self._open_controls.append(button)

            def modes(_index: int = 0) -> None:
                entry = choice.currentData() or {}
                for mode, button in buttons.items():
                    can = mode in (entry.get("modes") or ())
                    button.setEnabled(can and not deleted)
                    button.setToolTip(
                        f"{mode.title()} it into the open {dcc} scene with {entry.get('label')}"
                        if can
                        else f"{entry.get('label')} cannot {mode} this element"
                    )

            choice.currentIndexChanged.connect(modes)
            modes()
        line.addStretch(1)
        if ranked:
            into.addLayout(line)
        else:
            _delete_layout(line)
        if element.get("pieces"):
            # Its own line: beside Reference and Import it would not fit a narrow panel.
            line = QHBoxLayout()
            count = len(element["pieces"])
            # Short: a long caption set the narrow panel's minimum width (Windows fonts).
            pieces = QPushButton(f"Pieces ({count})...")
            set_role(pieces, "small")
            pieces.setObjectName(f"pieces:{role}")
            pieces.setToolTip(
                f"Choose from its {count} piece{'s' if count != 1 else ''}: bring in some of the "
                "bundle's pieces, each with its own ingestor"
            )
            pieces.setEnabled(not deleted)
            pieces.clicked.connect(lambda: self.bundle_requested.emit(version, element))
            line.addWidget(pieces)
            line.addStretch(1)
            into.addLayout(line)
            self._open_controls.append(pieces)

    def _title(
        self,
        caption: str,
        number: str,
        badges: list[tuple[str, str]],
        version: dict[str, Any] | None = None,
    ) -> None:
        self.body.addWidget(_label(caption, "muted"))
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(_label(number, "hero", wrap=False))
        for text, role in badges:
            row.addWidget(_label(text, role, wrap=False))
        row.addStretch(1)
        if version is not None:
            info = icon_button(
                "info",
                "Every field of this version, its history and what it links to",
                "version_info",
            )
            info.clicked.connect(lambda: self.info_requested.emit(version))
            row.addWidget(info)
        self.body.addLayout(row)

    def show_nothing(self, text: str = "Pick a version to see its details.") -> None:
        self._clear()
        self.body.addStretch(1)
        label = _label(text, "muted")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.body.addWidget(label)
        self.body.addStretch(2)

    def show_work_version(
        self, work: dict[str, Any], version: dict[str, Any], presence: list[dict[str, Any]]
    ) -> None:
        """Thumbnail, title, one Open button with a menu, then only what is worth saying:
        who has it open, its issues, a missing file, its notes, what it used."""
        self._clear(version)
        self._start(version)
        record = version.get("record") or {}
        self._preview(version)
        self._play_badge(
            [(_preview_name(version.get("preview_media")), version["preview_media"])]
            if version.get("preview_media")
            else []
        )
        badges = [(t, _badge_role(fg)) for t, fg, _bg in version.get("badges", [])]
        self._title(str(work.get("label", "")), version.get("number_text", ""), badges, version)
        self.body.addWidget(_label(version_meta(record, work.get("dcc")), "muted"))
        self.body.addSpacing(8)

        dcc = work.get("dcc") or ""
        named = dcc and normalise_dcc(dcc) not in (None, "standalone")
        scene = version.get("abs_path") or ""
        deleted = bool(version.get("deleted"))
        snapshot_ok = version.get("scene_exists") is not False and not deleted
        main, more = split_button(
            f"Open in {display_name(dcc)}" if named else "Open",
            "primary",
            [
                ("Open folder", lambda: self.reveal_requested.emit(scene), bool(scene)),
                ("Copy path", lambda: QGuiApplication.clipboard().setText(scene), bool(scene)),
                None,
                ("Publish Snapshot...", lambda: self.snapshot_requested.emit(version), snapshot_ok),
                None,
                (*self._review_entry(version), not deleted),
            ],
        )
        main.setObjectName("open_version")
        more.setObjectName("open_more")
        more.setToolTip("More ways to use this version")
        actions = [a for a in more.menu().actions() if not a.isSeparator()]
        actions[0].setObjectName("open_folder")
        actions[1].setObjectName("copy_path")
        actions[1].setToolTip(scene)
        actions[2].setObjectName("publish_snapshot")
        actions[2].setToolTip("Publish this file or folder as it is, with no application")
        actions[3].setObjectName("send_to_review")
        more.menu().setToolTipsVisible(True)
        main.setEnabled(bool(version.get("scene_exists")) and not deleted)
        main.clicked.connect(lambda: self.open_requested.emit(version))
        self._open_controls = [main, actions[2]]
        self.body.addLayout(_joined(main, more))

        self.notices = QVBoxLayout()
        self.notices.setSpacing(6)
        self.body.addSpacing(4)
        self.body.addLayout(self.notices)
        for person in presence:
            self.notices.addWidget(_presence_notice(person, version.get("number")))
        self._quick_checks(version)
        if version.get("scene_exists") is False:  # None: not checked yet
            missing = NoticeRow("Scene file is missing", "danger")
            missing.setObjectName("notice:missing")
            missing.text_label.setToolTip(scene)
            self.notices.addWidget(missing)

        self._notes(version)
        self._review(version)
        inputs = version.get("inputs") or []
        if inputs:
            count = len(inputs)
            link = QPushButton(f"Uses {count} publish{'es' if count != 1 else ''}")
            link.setObjectName("dependencies")
            set_role(link, "link")
            link.setCursor(Qt.CursorShape.PointingHandCursor)
            link.setToolTip("What this version used, and which works use this work's publish")
            link.clicked.connect(lambda: self.dependencies_requested.emit(version))
            line = QHBoxLayout()
            line.addWidget(link)
            line.addStretch(1)
            self.body.addLayout(line)
        self.body.addStretch(1)
        lay_out_now(self.content)

    def disable_unreachable(self, why: str) -> None:
        """The version's file is not on this machine (local work, TM5-169): everything
        that needs the file is off, saying ``why``; Open folder and Copy path stay."""
        for control in self._open_controls:
            control.setEnabled(False)
            control.setToolTip(why)
        missing = self.findChild(QFrame, "notice:missing")
        if missing is not None:
            missing.text_label.setText("Not on this machine: see above.")
            missing.text_label.setToolTip(why)

    def _notes(self, version: dict[str, Any]) -> None:
        """The notes as plain text and a pencil to edit them; empty notes show the pencil."""
        row = QHBoxLayout()
        row.setSpacing(6)
        notes = str(version.get("notes") or "").strip()
        text = _label(notes)
        text.setObjectName("notes")
        row.addWidget(text, 1)
        edit = icon_button("pencil", "Edit notes", "edit_notes")
        edit.clicked.connect(lambda: self.edit_notes_requested.emit(version))
        row.addWidget(edit, 0, Qt.AlignmentFlag.AlignTop)
        self.body.addSpacing(6)
        self.body.addLayout(row)

    def _review(self, version: dict[str, Any]) -> None:
        """How the version's review ended and its notes; nothing for one never sent."""
        if not version.get("review"):
            return
        block = self.review_block
        if block is None:
            from tik_manager5_hub.views.review_block import ReviewBlock

            block = self.review_block = ReviewBlock(str(version.get("id")))
            block.review_requested.connect(self.review_requested)
            block.resolve_requested.connect(self.review_resolve_requested)
            block.reply_requested.connect(self.review_reply_requested)
        block.set_summary(version["review"])
        self.body.addWidget(block)
        if "reviews" in version:
            block.set_result(version["reviews"])

    def _review_entry(self, version: dict[str, Any]) -> tuple[str, Callable[[], None]]:
        """The ▾ menu's review entry and what it asks for."""
        if in_review(version):
            return "Withdraw from Review", lambda: self.withdraw_review_requested.emit(version)
        return "Send to Review", lambda: self.send_review_requested.emit(version)

    def review_of(self, version_id: str) -> ReviewBlock | None:
        """The Review block while it is ``version_id``'s, for an answer that comes late."""
        block = self.review_block
        return block if block is not None and block.version_id == version_id else None

    def _play_badge(self, targets: list[tuple[str, str]]) -> None:
        """The play button on the thumbnail: one preview plays, several give a menu."""
        if not targets or self._preview_label is None:
            return
        play = play_badge(self._preview_label)
        if len(targets) == 1:
            path = targets[0][1]
            play.clicked.connect(lambda: self.view_requested.emit(path))
        else:
            play.setToolTip("Play a preview")
            menu = QMenu(play)
            for label, path in targets:
                action = menu.addAction(label)
                action.triggered.connect(lambda _=False, p=path: self.view_requested.emit(p))
            play.setMenu(menu)
        self._preview_label.badge = play
        self._preview_label.place_badge()

    def show_publish_version(self, work: dict[str, Any], version: dict[str, Any]) -> None:
        """Thumbnail, title, Promote and Open ▾, notes, then a card per element with its
        ingest controls; validations and dependencies are folded under them."""
        self._clear(version)
        self._start(version)
        record = version.get("record") or {}
        self._preview(version)
        self._play_badge(preview_targets(version))
        badges = [(t, _badge_role(fg)) for t, fg, _bg in version.get("badges", [])]
        self._title(str(work.get("label", "")), version.get("number_text", ""), badges, version)
        meta = version_meta(record, work.get("dcc"))
        source = str(version.get("source_text") or "")
        if source:
            meta += f"  ·  from work {source.rsplit(' ', 1)[-1]}"
        self.body.addWidget(_label(meta, "muted"))
        self.body.addSpacing(8)
        deleted = bool(version.get("deleted"))

        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        if version.get("is_promoted"):
            mark = _label("Promoted", "tone-promoted", wrap=False)
            mark.setObjectName("promoted_mark")
            mark.setToolTip("Works that follow PROMOTED get this version")
            buttons.addWidget(mark)
        else:
            promote = QPushButton("Promote")
            promote.setObjectName("promote")
            promote.setIcon(icon("star", theme.current().promoted, fill=True))
            set_role(promote, "promote")
            promote.setToolTip("Works that follow PROMOTED switch to this version")
            promote.setEnabled(not deleted and not version.get("promote_refused"))
            if version.get("promote_refused"):
                promote.setToolTip(str(version["promote_refused"]))
            promote.clicked.connect(lambda: self.promote_requested.emit(version))
            buttons.addWidget(promote)
        # Its arrow after the text, drawn like the work side's ▾, not Qt's indicator.
        opener = QPushButton()
        opener.setIcon(icon("chevron-down", None, 14))
        opener.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        set_role(opener, "small-menu")
        opener.setObjectName("publish_more")
        opener.setToolTip("More ways to use this version")
        opener.setEnabled(not deleted)
        menu = QMenu(opener)
        menu.setToolTipsVisible(True)
        if (
            self.dcc is not None
            and normalise_dcc(work.get("dcc")) == normalise_dcc(self.dcc.get("name"))
            and has_scene_for(version, self.dcc)
        ):
            name = display_name(self.dcc.get("name"))
            opener.setText("Open")
            opener.setObjectName("open_publish")
            opener.setToolTip(f"Open the published scene in {name}")
            peek = menu.addAction("Open Read-only")
            peek.setObjectName("open_read_only")
            peek.setToolTip("A read-only copy: saving it is refused")
            peek.triggered.connect(lambda: self.read_only_requested.emit(version))
            again = menu.addAction("Create Work From...")
            again.setObjectName("work_from_publish")
            again.setToolTip("Open it and save it at once as a new work version")
            again.triggered.connect(lambda: self.work_from_publish_requested.emit(version))
            menu.addSeparator()
            self._open_controls += [peek, again]
        text, ask = self._review_entry(version)
        review = menu.addAction(text)
        review.setObjectName("send_to_review")
        review.triggered.connect(lambda: ask())
        opener.setMenu(menu)
        buttons.addWidget(opener)
        buttons.addStretch(1)
        self.body.addLayout(buttons)

        self.notices = QVBoxLayout()
        self.notices.setSpacing(6)
        self.body.addSpacing(4)
        self.body.addLayout(self.notices)
        self._notes(version)
        self._review(version)
        self.body.addSpacing(6)
        for element in version.get("elements") or []:
            self._element_card(version, element)
        if not version.get("elements"):
            self.body.addWidget(_label("No elements.", "muted"))
        self.body.addSpacing(8)
        self._validations(version)
        self._dependencies(version)
        self.body.addStretch(1)
        lay_out_now(self.content)

    def _element_card(self, version: dict[str, Any], element: dict[str, Any]) -> None:
        """One element: its role, its name and an ``i`` for the rest; under it the ingest
        controls when the attached DCC can take it."""
        card = QFrame()
        set_role(card, "element-card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(8)
        role = str(element.get("role", ""))
        head.addWidget(_label(role, "badge", wrap=False))
        name = os.path.basename(str(element.get("path", "")))
        text = name + ("  (entry)" if element.get("entry") else "")
        shown = _label(text, "strong", wrap=False)
        # A long name is cut at the panel's edge, never widening it; hover shows it all.
        shown.setMinimumWidth(1)
        shown.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        shown.setToolTip(text)
        head.addWidget(shown, 1)
        missing = element.get("exists", True) is False
        if missing:
            head.addWidget(_label("missing", "tone-danger", wrap=False))
        info = icon_button(
            "info", "Size, path, View, Copy path, Open folder", f"element_info:{role}"
        )
        info.clicked.connect(lambda: self._element_info(element, info))
        head.addWidget(info)
        layout.addLayout(head)
        if not missing and self.dcc is not None and self.ingestors is not None:
            self._ingest_row(version, element, layout)
        self.body.addWidget(card)

    def _element_info(self, element: dict[str, Any], anchor: QWidget) -> ElementInfo:
        popup = ElementInfo(element, [element_text(element), sequence_text(element)], self)
        popup.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        popup.view.connect(self.view_requested.emit)
        popup.reveal.connect(self.reveal_requested.emit)
        spot = anchor.mapToGlobal(QPoint(anchor.width(), anchor.height()))
        popup.adjustSize()
        popup.move(spot.x() - popup.width(), spot.y() + 4)
        popup.show()
        return popup

    def _validations(self, version: dict[str, Any]) -> None:
        """The validators the publish ran, folded to their counts. A failed, warned or
        ignored check opens it, unless the user folded it for this version."""
        checks = ((version.get("record") or {}).get("body") or {}).get("validations") or []
        counts = {"passed": 0, "failed": 0, "warning": 0, "ignored": 0}
        for check in checks:
            state = str(check.get("state"))
            if check.get("ignored"):
                counts["ignored"] += 1
            elif state == "ok":
                counts["passed"] += 1
            elif state in ("failed", "warning"):
                counts[state] += 1
        summary = [
            (f"{counts[key]} {key if key != 'warning' else 'warnings'}", role)
            for key, role in (
                ("passed", "live"),
                ("failed", "danger"),
                ("warning", "warning"),
                ("ignored", "warning"),
            )
            if counts[key]
        ]
        if counts["warning"] == 1:
            summary = [(t.replace("warnings", "warning"), r) for t, r in summary]
        vid = version.get("id")
        attention = counts["failed"] + counts["warning"] + counts["ignored"] > 0
        if attention:
            opened = self._validations_folded != vid
        else:
            opened = details_parts.FOLDS.get("validations", False)
        fold = FoldSection(
            "validations", "Validations", summary or [("No validators ran", "muted")], False
        )
        for check in checks:
            fold.body.addLayout(_validation_row(check))
        if not checks:
            fold.header.setEnabled(False)
        else:
            fold.set_open(opened)

        def toggled(_key: str, now: bool) -> None:
            self._validations_folded = None if now else vid

        fold.toggled.connect(toggled)
        self.body.addWidget(fold)

    def _dependencies(self, version: dict[str, Any]) -> None:
        """What this publish used and which works use it, folded to the two counts, and a
        link to the full tree. "Used by" arrives later (``set_used_by``)."""
        inputs = version.get("inputs") or []
        self._uses_count = len(inputs)
        fold = FoldSection(
            "dependencies",
            "Dependencies",
            [(f"uses {self._uses_count}", "muted"), ("used by …", "muted")],
            details_parts.FOLDS.get("dependencies", False),
        )
        if inputs:
            fold.body.addWidget(_label("Uses", "muted", wrap=False))
            for item in inputs:
                fold.body.addWidget(_input_label(item))
        self._used_by_box = QVBoxLayout()
        self._used_by_box.setSpacing(3)
        fold.body.addLayout(self._used_by_box)
        tree = QPushButton("Full tree...")
        tree.setObjectName("dependencies")
        set_role(tree, "link")
        tree.setCursor(Qt.CursorShape.PointingHandCursor)
        tree.setToolTip("What this version used, and which works use this work's publish")
        tree.clicked.connect(lambda: self.dependencies_requested.emit(version))
        fold.body.addWidget(tree)
        self.body.addWidget(fold)
        self.dependencies_fold = fold
        if "used_by" in version:
            self.set_used_by(str(version.get("id")), version["used_by"])

    def set_used_by(self, version_id: str, result: dict[str, Any] | None) -> None:
        """Fill "Used by" from ``publish_versions.dependencies`` (down, one level): one row
        per work that uses this work's publish, as the Dependencies dialog lists them. An
        answer for another version than the one shown is dropped; None says it failed."""
        fold = self.dependencies_fold
        if fold is None or version_id != self._shown_id:
            return
        _delete_layout(self._used_by_box)
        uses = (f"uses {self._uses_count}", "muted")
        if result is None:
            self.used_by_count = None
            fold.set_summary([uses, ("used by ?", "muted")])
            return
        children = (result.get("root") or {}).get("children") or []
        self.used_by_count = len(children)
        fold.set_summary([uses, (f"used by {len(children)}", "muted")])
        if not children:
            return
        self._used_by_box.addWidget(_label("Used by", "muted", wrap=False))
        for node in children:
            held = node.get("work_version") or node.get("publish_version") or {}
            text = str(node.get("work_name") or "")
            if held.get("uses_number"):
                text += f" uses v{int(held['uses_number']):03d}"
            line = _label(text, "warning" if node.get("out_of_date") else "")
            line.setToolTip(str(node.get("path") or ""))
            self._used_by_box.addWidget(line)
        lay_out_now(self._used_by_box.parentWidget())

    def gate_promote(self, version_id: str, reason: str) -> None:
        """The person may not promote the shown version: Promote is off, saying why."""
        promote = self.findChild(QPushButton, "promote")
        if promote is not None and self._shown_id == version_id:
            promote.setEnabled(False)
            promote.setToolTip(reason)

    def _quick_checks(self, version: dict[str, Any]) -> None:
        """What the fast validators found after the save (TM5-108): one amber notice, "2
        issues", that opens to a row per issue with Fix and Select. Those work when this
        work version is the one open in the attached DCC."""
        checks = version.get("checks") or {}
        issues = [r for r in checks.get("results") or [] if r.get("state") in _ISSUE_STATES]
        if not issues:
            return
        count = len(issues)
        toggle = QPushButton()
        set_role(toggle, "icon")
        toggle.setFixedSize(24, 24)
        row = NoticeRow(f"{count} issue{'s' if count != 1 else ''}", "warning", trail=toggle)
        row.setObjectName("notice:issues")
        if checks.get("stale"):
            row.text_label.setToolTip("Found before the last save; they run again on the next")
        live = (
            self.dcc is not None
            and bool(self.open_work_version)
            and self.open_work_version == version.get("id")
        )
        listing = QWidget()
        rows = QVBoxLayout(listing)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(4)
        for check in issues:
            plugin = str(check.get("step") or check.get("plugin"))
            line = QHBoxLayout()
            state = str(check.get("state"))
            name = _label(str(check.get("label") or check.get("plugin")), "", wrap=True)
            message = str(check.get("message") or "")
            items = check.get("items") or []
            if items:
                shown = ", ".join(str(i) for i in items[:5])
                more = f" and {len(items) - 5} more" if len(items) > 5 else ""
                message = f"{message} ({shown}{more})" if message else shown + more
            name.setToolTip(message)
            line.addWidget(name, 1)
            line.addWidget(_label(_ISSUE_STATES[state][0], _ISSUE_STATES[state][1], wrap=False))
            for action, can in (("fix", "fixable"), ("select", "selectable")):
                if not check.get(can):
                    continue
                button = QPushButton(action.title())
                button.setObjectName(f"check_{action}:{plugin}")
                set_role(button, "small")
                button.setEnabled(live and not checks.get("stale"))
                button.setToolTip(
                    f"{action.title()} in the open scene what {check.get('label')} found"
                    if live
                    else "Open this work version in its DCC first"
                )
                button.clicked.connect(
                    lambda _=False, a=action, p=plugin: self.check_requested.emit(version, p, a)
                )
                line.addWidget(button)
            rows.addLayout(line)
            if message:
                text = _label(message, "muted")
                text.setContentsMargins(12, 0, 0, 0)
                rows.addWidget(text)
        row.extra.addWidget(listing)
        vid = version.get("id")

        def show(opened: bool) -> None:
            listing.setVisible(opened)
            toggle.setIcon(icon("chevron-down" if opened else "chevron-right"))
            toggle.setToolTip("Hide the issues" if opened else "Show the issues")

        def flip() -> None:
            opened = listing.isHidden()
            self._issues_folded = None if opened else vid
            show(opened)

        toggle.clicked.connect(flip)
        show(self._issues_folded != vid)
        self.notices.addWidget(row)


#: Roles that are previews when the element does not say (published before TM5-167).
PREVIEW_ROLES = ("preview", "playblast", "turntable", "review")


#: How an issue's state reads in the quick checks, and its colour role.
_ISSUE_STATES = {"failed": ("Failed", "danger"), "warning": ("Warning", "warning")}


def issue_badge(checks: dict[str, Any] | None) -> tuple[str, str, str] | None:
    """The work version row's "3 issues" badge (TM5-108), or None: no checks ran, none
    found anything, or the scene was saved again since."""
    if not checks or checks.get("stale"):
        return None
    count = int(checks.get("issues") or 0)
    if count <= 0:
        return None
    return (f"{count} issue{'s' if count != 1 else ''}", "warning", "warning_soft")


def preview_targets(version: dict[str, Any]) -> list[tuple[str, str]]:
    """``[(label, absolute path)]`` a person can play from a publish version's previews:
    videos first (``review``: one per camera), then the first image of each sequence.
    Elements missing on disk are left out."""
    videos: list[tuple[str, str]] = []
    images: list[tuple[str, str]] = []
    for element in version.get("elements") or []:
        root = str(element.get("abs_path") or "")
        previewed = element.get("preview") or element.get("role") in PREVIEW_ROLES
        if not previewed or not root or element.get("exists") is False:
            continue
        role = str(element.get("role", ""))
        if not element.get("bundled"):
            if os.path.splitext(root)[1].lower() in VIDEO_EXTENSIONS:
                videos.append((f"{role}: {os.path.basename(root)}", root))
            continue
        for name, piece in (element.get("pieces") or {}).items():
            path = str(piece.get("path", ""))
            if os.path.splitext(path)[1].lower() in VIDEO_EXTENSIONS:
                videos.append((f"{name} ({role})", os.path.join(root, path)))
        sequences = [element["sequence"]] if element.get("sequence") else []
        sequences += element.get("sequences") or []
        for seq in sequences:
            first = str(seq.get("first_file") or "")
            if first:
                images.append((f"{seq.get('pattern')} ({role}, images)", os.path.join(root, first)))
    return videos + images


def delivery_text(body: dict[str, Any]) -> str:
    """``Delivered by ACME Scans: SH010_plate, 6 files`` for a work version copied in from
    outside the project (TM5-107), ``Ingested from /x/scene.ma on ws12 (sha256 ...)`` for
    one Ingest Version made (TM5-155); empty otherwise."""
    ingested = body.get("ingested_from") or {}
    if ingested.get("path") and not body.get("delivery"):
        # Ingest Version took in a scene (TM5-155): name it, where, and its hash.
        text = "Ingested from " + str(ingested["path"])
        if ingested.get("host"):
            text += f" on {ingested['host']}"
        if ingested.get("sha256"):
            text += f" (sha256 {str(ingested['sha256'])[:12]})"
        return text
    delivery = body.get("delivery") or {}
    source = str(delivery.get("source_path") or "")
    if not source:
        return ""
    vendor = delivery.get("vendor")
    text = f"Delivered by {vendor}: " if vendor else "Copied in from "
    text += os.path.basename(source.rstrip("/\\")) or source
    files = len(body.get("scene_files") or {})
    if files:
        text += f", {files} file{'s' if files != 1 else ''}"
    return text


def element_text(element: dict[str, Any]) -> str:
    """``Preview by playblast, 3 files``: what an element is (TM5-167); empty for
    elements published before it was recorded."""
    parts = []
    extractor = element.get("extractor")
    if element.get("preview"):
        named = extractor and extractor not in (element.get("role"), "preview")
        parts.append(f"Preview by {extractor}" if named else "Preview")
    elif extractor:
        parts.append(f"Made by {extractor}")
    files = element.get("files")
    if element.get("bundled") and files:
        parts.append(f"{files} file{'s' if files != 1 else ''}")
    return ", ".join(parts)


def sequence_text(element: dict[str, Any]) -> str:
    """``plate.####.exr, frames 1001-1100 (100), ACEScg; 2 missing: 1004, 1010``."""
    sequences = [element["sequence"]] if element.get("sequence") else []
    sequences += element.get("sequences") or []
    lines = []
    for seq in sequences[:4]:
        text = (
            f"{seq.get('pattern')}, frames {seq.get('first')}-{seq.get('last')} "
            f"({seq.get('count')})"
        )
        colorspace = seq.get("colorspace") or element.get("colorspace")
        if colorspace:
            text += f", {colorspace}"
        missing = int(seq.get("missing_count") or 0)
        if missing:
            spans = [f"{a}" if a == b else f"{a}-{b}" for a, b in seq.get("missing") or []]
            text += f"; {missing} missing: {', '.join(spans[:5])}"
            text += "..." if len(spans) > 5 else ""
        lines.append(text)
    if len(sequences) > 4:
        lines.append(f"and {len(sequences) - 4} more sequences")
    return "\n".join(lines)


#: How a recorded validator result reads, and its theme role.
VALIDATION_TEXT = {
    "ok": ("passed", "live"),
    "warning": ("warning", "warning"),
    "failed": ("failed", "danger"),
    "skipped": ("did not apply", "muted"),
    "unavailable": ("not available", "muted"),
    "not_run": ("did not run", "muted"),
}


#: A recorded check's state: its icon colour role.
_CHECK_ROLES = {"ok": "live", "warning": "warning", "failed": "danger"}


def _validation_row(check: dict[str, Any]) -> QHBoxLayout:
    """One recorded check: a state dot, its label, and on the right how it ended when that
    is more than "passed" (after Fix, ignored and why, failed). Its message is the tip."""
    state = str(check.get("state"))
    text, role = VALIDATION_TEXT.get(state, (state, ""))
    if check.get("ignored"):
        note, role = f"ignored: {check.get('reason') or 'no reason'}", "warning"
    elif check.get("fixed"):
        note = "after Fix"
    else:
        note = "" if state == "ok" else text
    row = QHBoxLayout()
    row.setSpacing(8)
    dot = _label(
        "●", _CHECK_ROLES.get(state, "muted") if not check.get("ignored") else "warning", wrap=False
    )
    row.addWidget(dot)
    name = _label(str(check.get("label") or check.get("plugin")), wrap=False)
    name.setMinimumWidth(1)
    name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    message = str(check.get("message") or "").strip()
    if message:
        name.setToolTip(message)
    row.addWidget(name, 1)
    if note:
        shown = _label(note, role or "muted", wrap=False)
        # A long ignore reason is cut at the panel's edge; hover shows it all.
        shown.setMinimumWidth(1)
        shown.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        shown.setToolTip(note)
        row.addWidget(shown, 1)
    return row


def _input_label(item: dict[str, Any]) -> QLabel:
    """``rig_main v003``; amber, saying so, when the scene no longer had it (TM5-175)."""
    text = item.get("label") or item.get("publish_label") or item.get("id", "")
    number = item.get("number")
    line = f"{text} v{number:03d}" if number else str(text)
    if item.get("in_scene") is False:
        found = _label(f"{line}  (not in scene)", "warning")
        found.setToolTip(
            "Recorded through Tik Manager, but the scene had no stamp of it at this save. "
            "It is kept; Scene Inventory > Remove drops it."
        )
        return found
    return _label(line)


def _badge_role(fg: str) -> str:
    return {
        "live": "badge-live",
        "promoted": "badge-promoted",
        "danger": "badge-deleted",
        "warning": "badge-warning",
        "muted": "badge-muted",
    }.get(fg, "badge")


def _presence_notice(person: dict[str, Any], number: Any = None) -> NoticeRow:
    """``Dave has this open in Maya``, their initials before it and since when after."""
    name = person.get("name") or person.get("user") or "Someone"
    held = person.get("work_version_number")
    what = f"v{held:03d}" if isinstance(held, int) and held != number else "this"
    text = f"{name} has {what} open"
    if person.get("dcc"):
        text += f" in {display_name(person.get('dcc'))}"
    since = local_time(person.get("since"))
    trail = _label(since, "muted", wrap=False) if since else None
    row = NoticeRow(text, lead=avatar(initials(str(name))), trail=trail)
    row.setObjectName("notice:presence")
    tip = [f"on {person['host']}" if person.get("host") else "", str(person.get("state") or "")]
    row.setToolTip(", ".join(t for t in tip if t))
    return row


def _joined(main: QPushButton, more: QPushButton) -> QHBoxLayout:
    """A main button and its ▾ side by side, touching."""
    row = QHBoxLayout()
    row.setSpacing(0)
    row.addWidget(main, 1)
    row.addWidget(more)
    return row


def _preview_name(path: str) -> str:
    return os.path.basename(str(path))


def _delete_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        elif item.layout() is not None:
            _delete_layout(item.layout())
