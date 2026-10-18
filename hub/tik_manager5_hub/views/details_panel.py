"""The right pane: the selected work version or publish version in full.

A work version shows its thumbnail, notes, who has it open and its scene file, with Open in
<DCC> and Open folder. A publish version shows its elements, where it came from, what it
consumed, and Import / Reference into the attached DCC.
"""

from __future__ import annotations

import os
from typing import Any

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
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
from tik_manager5_hub.dccs import display_name, has_scene_for, normalise_dcc
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.views.access_gate import live_action_text
from tik_manager5_hub.views.display import human_size, initials, local_time, version_meta
from tik_manager5_hub.views.thumbnail_tools import PICKABLE, is_animated
from tik_manager5_hub.views.thumbs import thumbnails

__all__ = ["DetailsPanel", "ThumbPreview", "issue_badge", "parse_ratio"]

PREVIEW_W, PREVIEW_H = 366, 206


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
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if ratio:
            # Its height follows its width through heightForWidth. Setting a fixed height
            # from resizeEvent re-entered the layout pass and could crash Qt.
            policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            policy.setHeightForWidth(True)
            self.setSizePolicy(policy)
            self.setMinimumHeight(90)
            self.setMaximumHeight(420)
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

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._place_tools()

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
        return max(90, min(420, round(width / self.ratio)))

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
        if self.movie is None and is_animated(self.path):
            self.movie = QMovie(self.path, parent=self)
            self.movie.frameChanged.connect(lambda _n: self.update())
            self.movie.start()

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


def _breakable_path(path: str) -> str:
    """``path`` with a zero-width space after each separator, so it wraps at folders."""
    return path.replace("\\", "\\\u200b").replace("/", "/\u200b")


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
    import_requested = Signal(object, bool)
    #: Bring one element in: (publish version, element, ingestor name, "import" or "reference").
    ingest_requested = Signal(object, object, str, str, object)
    #: Bring in chosen pieces of a bundle element: (publish version, element).
    bundle_requested = Signal(object, object)
    set_live_requested = Signal(object)
    #: Show what a version used and who uses its work's publish (TM5-30).
    dependencies_requested = Signal(object)
    #: Open a publish version's source and save it as a new work version (TM5-115).
    work_from_publish_requested = Signal(object)
    #: Open a publish version's scene element read-only (TM5-166).
    read_only_requested = Signal(object)
    #: Import or Reference a work version, unprotected: (work version, mode) (TM5-166).
    work_version_ingest_requested = Signal(object, str)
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
        scroll = QScrollArea()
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
        #: The project's thumbnail display ratio (W / H), None for "as captured".
        self.display_ratio: float | None = 16 / 9
        thumbnails().loaded.connect(self._thumbnail_loaded)
        self.show_nothing()

    # -- building ------------------------------------------------------------------------

    def _clear(self) -> None:
        self._preview_label, self._preview_path = None, None
        while self.body.count():
            item = self.body.takeAt(0)
            widget = item.widget()
            if widget is not None:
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
        self._set_preview(thumbnails().get(path, PREVIEW_W * 2, PREVIEW_H * 2, fit=True))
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

    def _set_preview(self, pixmap) -> None:
        if pixmap is not None and self._preview_label is not None:
            self._preview_label.set_image(pixmap)

    def _thumbnail_loaded(self, path: str) -> None:
        if path and path == self._preview_path:
            self._set_preview(thumbnails().get(path, PREVIEW_W * 2, PREVIEW_H * 2, fit=True))

    def _section(self, title: str, button: QPushButton | None = None) -> None:
        row = QHBoxLayout()
        row.addWidget(_label(title.upper(), "section", wrap=False))
        row.addStretch(1)
        if button is not None:
            row.addWidget(button)
        self.body.addSpacing(10)
        self.body.addLayout(row)

    def _ingest_row(self, version: dict[str, Any], element: dict[str, Any]) -> None:
        """ "Ingest with" and Import / Reference for one element, or why it cannot come in."""
        role = str(element.get("role", ""))
        ranked = rank_ingestors(
            self.ingestors or [],
            role,
            str(element.get("path", "")),
            folder=bundle_extensions(element),
        )
        dcc = display_name((self.dcc or {}).get("name"))
        if not ranked and not element.get("pieces"):
            self.body.addWidget(_label(f"No {dcc} ingestor takes this element.", "muted"))
            return
        row = QHBoxLayout()
        row.setContentsMargins(12, 0, 0, 4)
        choice = QComboBox()
        # Shrinks with a narrow panel instead of pushing it wider.
        choice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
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
        follow = None
        if version.get("follows"):
            follow = QComboBox()
            follow.setObjectName(f"follow:{role}")
            follow.setToolTip(
                "Pinned keeps this version. Following LIVE or PROMOTED brings it in from "
                "that folder, so the scene moves with the branch."
            )
            follow.addItem(f"Pinned to {version.get('number_text', '')}", None)
            for branch in version["follows"]:
                follow.addItem(f"Follow {branch.upper()}", branch)
        buttons = {}
        for mode in ("import", "reference"):
            button = QPushButton(mode.title())
            button.setObjectName(f"{mode}:{role}")
            set_role(button, "small")
            button.setEnabled(not version.get("deleted"))
            button.clicked.connect(
                lambda _=False, m=mode: self.ingest_requested.emit(
                    version,
                    element,
                    choice.currentData()["name"],
                    m,
                    follow.currentData() if follow is not None else None,
                )
            )
            row.addWidget(button)
            buttons[mode] = button

        def modes(_index: int = 0) -> None:
            entry = choice.currentData() or {}
            for mode, button in buttons.items():
                can = mode in (entry.get("modes") or ())
                button.setEnabled(can and not version.get("deleted"))
                button.setToolTip(
                    f"{mode.title()} it into the open {dcc} scene with {entry.get('label')}"
                    if can
                    else f"{entry.get('label')} cannot {mode} this element"
                )

        choice.currentIndexChanged.connect(modes)
        modes()
        if ranked:
            self.body.addLayout(row)
            if follow is not None:  # its own line: the panel stays narrow
                line = QHBoxLayout()
                line.setContentsMargins(12, 0, 0, 4)
                line.addWidget(follow)
                line.addStretch(1)
                self.body.addLayout(line)
        else:  # only its pieces can come in
            _delete_layout(row)
            if follow is not None:
                follow.deleteLater()
        if element.get("pieces"):
            line = QHBoxLayout()
            line.setContentsMargins(12, 0, 0, 4)
            count = len(element["pieces"])
            pieces = QPushButton(f"Choose from its {count} piece{'s' if count != 1 else ''}...")
            set_role(pieces, "small")
            pieces.setObjectName(f"pieces:{role}")
            pieces.setToolTip("Bring in some of the bundle's pieces, each with its own ingestor")
            pieces.setEnabled(not version.get("deleted"))
            pieces.clicked.connect(lambda: self.bundle_requested.emit(version, element))
            line.addWidget(pieces)
            line.addStretch(1)
            self.body.addLayout(line)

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
            info = QPushButton("Info")
            info.setObjectName("version_info")
            set_role(info, "small")
            info.setToolTip("Every field of this version, its history and what it links to")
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
        self._clear()
        record = version.get("record") or {}
        body = record.get("body") or {}
        self._preview(version)
        badges = [(t, _badge_role(fg)) for t, fg, _bg in version.get("badges", [])]
        self._title(str(work.get("label", "")), version.get("number_text", ""), badges, version)
        self.body.addWidget(_label(version_meta(record, work.get("dcc")), "muted"))
        self.body.addSpacing(8)

        buttons = QHBoxLayout()
        dcc = work.get("dcc") or ""
        named = dcc and normalise_dcc(dcc) not in (None, "standalone")
        open_button = QPushButton(f"Open in {display_name(dcc)}" if named else "Open")
        set_role(open_button, "primary")
        open_button.setEnabled(bool(version.get("scene_exists")) and not version.get("deleted"))
        open_button.clicked.connect(lambda: self.open_requested.emit(version))
        folder_button = QPushButton("Open folder")
        scene = version.get("abs_path") or ""
        folder_button.clicked.connect(lambda: self.reveal_requested.emit(scene))
        folder_button.setEnabled(bool(scene))
        buttons.addWidget(open_button, 2)
        buttons.addWidget(folder_button, 1)
        self.body.addLayout(buttons)
        snapshot = QPushButton("Publish Snapshot...")
        snapshot.setObjectName("publish_snapshot")
        set_role(snapshot, "small")
        snapshot.setToolTip("Publish this file or folder as it is, with no application")
        snapshot.setEnabled(version.get("scene_exists") is not False and not version.get("deleted"))
        snapshot.clicked.connect(lambda: self.snapshot_requested.emit(version))
        line = QHBoxLayout()
        line.addWidget(snapshot)
        media = version.get("preview_media")
        if media:  # Create Preview's newest run (TM5-152)
            count = int(version.get("previews") or 1)
            play = QPushButton("Play preview")
            play.setObjectName("play_work_preview")
            set_role(play, "small")
            play.setToolTip(
                "Play the newest preview in the viewer set for its type in Settings > Viewers"
                + (f" ({count} kept: right-click the version for the others)" if count > 1 else "")
            )
            play.clicked.connect(lambda: self.view_requested.emit(media))
            line.addWidget(play)
        line.addStretch(1)
        self.body.addLayout(line)
        delivered = delivery_text(body)
        if delivered:
            self.body.addWidget(_label(delivered, "muted"))
        if (
            self.dcc is not None
            and dcc
            and normalise_dcc(dcc) == normalise_dcc(self.dcc.get("name"))
            and not version.get("deleted")
        ):
            # TM4's Import / Reference of a work version: allowed, but never quietly.
            line = QHBoxLayout()
            for mode in ("import", "reference"):
                button = QPushButton(f"{mode.title()} (unprotected)")
                button.setObjectName(f"work_version_{mode}")
                set_role(button, "small")
                button.setToolTip(
                    f"{mode.title()} this work version into the open scene. A work version "
                    "can be saved over or deleted: publish it to bring it in safely."
                )
                button.setEnabled(version.get("scene_exists") is not False)
                button.clicked.connect(
                    lambda _=False, m=mode: self.work_version_ingest_requested.emit(version, m)
                )
                line.addWidget(button)
            line.addStretch(1)
            self.body.addLayout(line)

        edit = QPushButton("Edit notes")
        edit.clicked.connect(lambda: self.edit_notes_requested.emit(version))
        self._section("Notes", edit)
        notes = str(version.get("notes") or "").strip()
        self.body.addWidget(_label(notes or "No notes.", "" if notes else "muted"))

        self._quick_checks(version)

        self._section("Who has this open")
        if presence:
            for person in presence:
                self.body.addLayout(_presence_row(person))
        else:
            self.body.addWidget(_label("Nobody right now", "muted"))

        copy = QPushButton("Copy path")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(scene))
        self._section("Scene file", copy)
        path = _label(_breakable_path(scene) if scene else "(missing)", "mono")
        self.body.addWidget(path)
        if scene and not version.get("scene_exists"):
            self.body.addWidget(_label("The scene file is missing on disk.", "danger"))
        origin = origin_text(
            body, int(body.get("number") or 0), getattr(self, "version_numbers", {}) or {}
        )
        if origin:
            self.body.addWidget(_label(origin, "muted"))
        self._inputs(version)
        self.body.addStretch(1)

    def show_publish_version(self, work: dict[str, Any], version: dict[str, Any]) -> None:
        self._clear()
        record = version.get("record") or {}
        self._preview(version)
        badges = [(t, _badge_role(fg)) for t, fg, _bg in version.get("badges", [])]
        self._title(str(work.get("label", "")), version.get("number_text", ""), badges, version)
        self.body.addWidget(_label(version_meta(record, work.get("dcc")), "muted"))
        self.body.addSpacing(8)

        folder = version.get("folder") or ""
        buttons = QHBoxLayout()
        if self.dcc is not None:
            name = display_name(self.dcc.get("name"))
            for text, reference, allowed in (
                ("Import", False, self.dcc.get("can_import", True)),
                ("Reference", True, self.dcc.get("can_reference", True)),
            ):
                button = QPushButton(text)
                button.setToolTip(f"{text} into the open {name} scene")
                button.setEnabled(bool(allowed) and bool(folder) and not version.get("deleted"))
                button.clicked.connect(
                    lambda _=False, r=reference: self.import_requested.emit(version, r)
                )
                if not reference:
                    set_role(button, "primary")
                buttons.addWidget(button, 1)
        live = QPushButton(live_action_text(version))
        live.setToolTip(
            "Everything that follows the live publish gets this version until the next "
            "publish moves live forward again."
        )
        live.setEnabled(not version.get("is_live") and not version.get("deleted"))
        live.clicked.connect(lambda: self.set_live_requested.emit(version))
        buttons.addWidget(live, 1)
        reveal = QPushButton("Open folder")
        reveal.setEnabled(bool(folder))
        reveal.clicked.connect(lambda: self.reveal_requested.emit(folder))
        buttons.addWidget(reveal, 1)
        self.body.addLayout(buttons)
        self._play_row(version)
        if (
            self.dcc is not None
            and normalise_dcc(work.get("dcc")) == normalise_dcc(self.dcc.get("name"))
            and has_scene_for(version, self.dcc)
        ):
            name = display_name(self.dcc.get("name"))
            again = QPushButton("Work from This Publish...")
            again.setObjectName("work_from_publish")
            again.setToolTip(
                f"Open the published scene in {name} and save it at once as a new work "
                "version, so the published file is never edited"
            )
            again.setEnabled(not version.get("deleted"))
            again.clicked.connect(lambda: self.work_from_publish_requested.emit(version))
            peek = QPushButton("Open Read-only")
            peek.setObjectName("open_read_only")
            peek.setToolTip(
                f"Look at the published scene in {name} without a work version: a "
                "read-only copy, and saving it is refused"
            )
            peek.setEnabled(not version.get("deleted"))
            peek.clicked.connect(lambda: self.read_only_requested.emit(version))
            line = QHBoxLayout()
            line.addWidget(again)
            line.addWidget(peek)
            line.addStretch(1)
            self.body.addLayout(line)

        edit = QPushButton("Edit notes")
        edit.clicked.connect(lambda: self.edit_notes_requested.emit(version))
        self._section("Notes", edit)
        notes = str(version.get("notes") or "").strip()
        self.body.addWidget(_label(notes or "No notes.", "" if notes else "muted"))

        self._section("Elements")
        for element in version.get("elements") or []:
            row = QHBoxLayout()
            role = _label(str(element.get("role", "")), "badge", wrap=False)
            row.addWidget(role)
            name = os.path.basename(str(element.get("path", "")))
            text = name + ("  (entry)" if element.get("entry") else "")
            shown = _label(text, wrap=False)
            # A long name is cut at the panel's edge, never widening it; hover shows it all.
            shown.setMinimumWidth(1)
            shown.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            shown.setToolTip(text)
            row.addWidget(shown, 1)
            row.addWidget(_label(human_size(element.get("size")), "muted", wrap=False))
            path = str(element.get("abs_path") or "")
            view = QPushButton("View")
            set_role(view, "small")
            view.setToolTip("Open it in the viewer set for its type in Settings > Viewers")
            view.setEnabled(bool(path) and element.get("exists", True) is not False)
            view.clicked.connect(lambda _=False, p=path: self.view_requested.emit(p))
            row.addWidget(view)
            copy = QPushButton("Copy")
            copy.setObjectName("copy_element_path")
            set_role(copy, "small")
            copy.setToolTip(f"Copy its path: {path}" if path else "It has no path")
            copy.setEnabled(bool(path))
            copy.clicked.connect(lambda _=False, p=path: QGuiApplication.clipboard().setText(p))
            row.addWidget(copy)
            self.body.addLayout(row)
            made = element_text(element)
            if made:
                self.body.addWidget(_label(made, "muted"))
            frames = sequence_text(element)
            if frames:
                self.body.addWidget(_label(frames, "muted"))
            if not element.get("exists", True):
                self.body.addWidget(_label("Missing on disk.", "danger"))
            elif self.dcc is not None and self.ingestors is not None:
                self._ingest_row(version, element)
        if not version.get("elements"):
            self.body.addWidget(_label("No elements.", "muted"))

        source = version.get("source_text")
        if source:
            self._section("Published from")
            self.body.addWidget(_label(source))
        self._section("Validations")
        checks = (record.get("body") or {}).get("validations") or []
        for check in checks:
            self.body.addWidget(_validation_row(check))
        if not checks:
            self.body.addWidget(_label("No validators ran.", "muted"))
        self._inputs(version)
        self.body.addStretch(1)

    def _play_row(self, version: dict[str, Any]) -> None:
        """Play preview (TM5-105): the publish's video, or a menu when there are several
        (one per camera). A preview without video plays its first image."""
        targets = preview_targets(version)
        if not targets:
            return
        play = QPushButton("Play preview" + ("..." if len(targets) > 1 else ""))
        play.setObjectName("play_preview")
        set_role(play, "primary" if self.dcc is None else "")
        play.setToolTip("Play it in the viewer set for its type in Settings > Viewers")
        if len(targets) == 1:
            path = targets[0][1]
            play.clicked.connect(lambda: self.view_requested.emit(path))
        else:
            menu = QMenu(play)
            for label, path in targets:
                action = menu.addAction(label)
                action.triggered.connect(lambda _=False, p=path: self.view_requested.emit(p))
            play.setMenu(menu)
        line = QHBoxLayout()
        line.addWidget(play)
        line.addStretch(1)
        self.body.addLayout(line)

    def _quick_checks(self, version: dict[str, Any]) -> None:
        """What the fast validators found after the save (TM5-108): one row per issue with
        Fix and Select, live when this work version is the one open in the attached DCC."""
        checks = version.get("checks") or {}
        issues = [r for r in checks.get("results") or [] if r.get("state") in _ISSUE_STATES]
        if not issues:
            return
        count = len(issues)
        self._section(f"Quick checks · {count} issue{'s' if count != 1 else ''}")
        live = (
            self.dcc is not None
            and bool(self.open_work_version)
            and self.open_work_version == version.get("id")
        )
        if checks.get("stale"):
            note = "Found before the last save; they run again on the next one."
        elif live:
            note = "Advisory: they never block a save. Fix or select them in the open scene."
        else:
            note = "Advisory. Open this work version in its DCC to fix or select them there."
        self.body.addWidget(_label(note, "muted"))
        for check in issues:
            plugin = str(check.get("plugin"))
            row = QHBoxLayout()
            row.setContentsMargins(0, 2, 0, 0)
            state = str(check.get("state"))
            name = _label(str(check.get("label") or check.get("plugin")), "", wrap=True)
            row.addWidget(name, 1)
            row.addWidget(_label(_ISSUE_STATES[state][0], _ISSUE_STATES[state][1], wrap=False))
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
                row.addWidget(button)
            self.body.addLayout(row)
            message = str(check.get("message") or "")
            items = check.get("items") or []
            if items:
                shown = ", ".join(str(i) for i in items[:5])
                more = f" and {len(items) - 5} more" if len(items) > 5 else ""
                message = f"{message} ({shown}{more})" if message else shown + more
            if message:
                text = _label(message, "muted")
                text.setContentsMargins(12, 0, 0, 0)
                self.body.addWidget(text)

    def _inputs(self, version: dict[str, Any]) -> None:
        """What this version used: every ingest through Tik Manager, its scene's stamps
        and paths (TM5-175). One the DCC no longer found in the scene says so."""
        inputs = version.get("inputs") or []
        tree = QPushButton("Dependencies...")
        tree.setObjectName("dependencies")
        set_role(tree, "small")
        tree.setToolTip("What this version used, and which works use this work's publish")
        tree.clicked.connect(lambda: self.dependencies_requested.emit(version))
        self._section("Inputs", tree)
        if inputs:
            for item in inputs:
                text = item.get("label") or item.get("publish_label") or item.get("id", "")
                number = item.get("number")
                line = f"{text} v{number:03d}" if number else str(text)
                if item.get("in_scene") is False:
                    found = _label(f"{line}  (not found in scene)", "warning")
                    found.setToolTip(
                        "Recorded through Tik Manager, but the scene had no stamp of it at "
                        "this save. It is kept; Scene Inventory > Remove drops it."
                    )
                    self.body.addWidget(found)
                    continue
                self.body.addWidget(_label(line))
        else:
            self.body.addWidget(_label("Nothing recorded.", "muted"))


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


def _validation_row(check: dict[str, Any]) -> QLabel:
    """One recorded check: its label, how it ended, and who ignored it and why."""
    state, role = VALIDATION_TEXT.get(str(check.get("state")), (str(check.get("state")), ""))
    if check.get("ignored"):
        state, role = f"{state}, ignored: {check.get('reason') or 'no reason'}", "warning"
    elif check.get("fixed"):
        state += " after Fix"
    text = f"{check.get('label') or check.get('plugin')}: {state}"
    message = str(check.get("message") or "").strip()
    label = _label(text, role)
    if message:
        label.setToolTip(message)
    return label


def _badge_role(fg: str) -> str:
    return {
        "live": "badge-live",
        "promoted": "badge-promoted",
        "danger": "badge-deleted",
        "warning": "badge-warning",
        "muted": "badge-muted",
    }.get(fg, "badge")


def _presence_row(person: dict[str, Any]) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(10)
    avatar = QLabel(initials(str(person.get("name") or person.get("user") or "")))
    avatar.setFixedSize(30, 30)
    avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
    set_role(avatar, "badge")
    row.addWidget(avatar, 0, Qt.AlignmentFlag.AlignTop)
    name = person.get("name") or person.get("user") or "Someone"
    host = person.get("host")
    number = person.get("work_version_number")
    what = f"v{number:03d}" if isinstance(number, int) else "this work"
    dcc = display_name(person.get("dcc")) if person.get("dcc") else ""
    since = local_time(person.get("since"))
    text = f"{name}{f' ({host})' if host else ''} has had {what} open"
    if dcc:
        text += f" in {dcc}"
    if since:
        text += f" since {since}"
    column = QVBoxLayout()
    column.setSpacing(0)
    column.addWidget(_label(text))
    state = str(person.get("state") or "")
    column.addWidget(_label(state, "live" if state == "live" else "muted"))
    row.addLayout(column, 1)
    return row


def _delete_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().deleteLater()
        elif item.layout() is not None:
            _delete_layout(item.layout())
