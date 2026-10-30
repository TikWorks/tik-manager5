"""Bundle ingest: bring in the pieces of a bundle element one by one (TM5-113).

A bundle is a folder element (a multi-camera playblast, a texture set, render passes)
whose pieces the extractor listed. Each piece is a row: tick it, pick its ingestor
(matched by the piece's own extension) and Import or Reference. Ingest Ticked runs the
ticked rows in order and writes each row's own result in it, so one failing piece never
reads as a blanket success.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tik_manager5.plugins.ingest import rank_ingestors
from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.theme import set_role

__all__ = ["BundleDialog"]

COLUMNS = ["", "Piece", "Files", "Ingest with", "As", "Result"]


class BundleDialog(QDialog):
    """The pieces of ``element`` (a ``PublishVersionDetail`` element with ``pieces``) of
    ``version``, brought in through ``api`` (attached to the DCC). ``preferred`` is the
    hub's last ingestor per role; ``changed`` fires after anything came in."""

    changed = Signal()

    def __init__(
        self,
        api: HubApi,
        background,
        version: dict[str, Any],
        element: dict[str, Any],
        ingestors: list[dict[str, Any]],
        dcc_label: str,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.api = api
        self.background = background
        self.version = version
        self.element = element
        self.results: dict[str, dict[str, Any]] = {}
        self._busy = False
        self._queue: list[str] = []
        role = str(element.get("role", ""))
        self.setWindowTitle(f"Ingest pieces of {role}")
        self.resize(900, 420)

        outer = QVBoxLayout(self)
        title = QLabel(f"{role} bundle of {version.get('number_text', '')}")
        set_role(title, "title")
        outer.addWidget(title)
        hint = QLabel(
            f"Tick the pieces to bring into the open {dcc_label} scene. Each one goes "
            "through its own ingestor and is stamped."
        )
        set_role(hint, "muted")
        hint.setWordWrap(True)
        outer.addWidget(hint)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().hide()
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        outer.addWidget(self.table, 1)
        self.rows: dict[str, dict[str, Any]] = {}
        for name, piece in sorted((element.get("pieces") or {}).items()):
            self._add_row(name, piece, role, ingestors, dcc_label)

        footer = QHBoxLayout()
        self.tick_all = QPushButton("Tick All")
        self.tick_all.clicked.connect(self._toggle_all)
        footer.addWidget(self.tick_all)
        footer.addStretch(1)
        self.ingest_button = QPushButton("Ingest Ticked")
        set_role(self.ingest_button, "primary")
        self.ingest_button.clicked.connect(self.ingest_ticked)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        footer.addWidget(self.ingest_button)
        footer.addWidget(close)
        outer.addLayout(footer)
        self._update_buttons()

    def _add_row(self, name, piece, role, ingestors, dcc_label) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        tick = QTableWidgetItem()
        ranked = rank_ingestors(ingestors, role, str(piece.get("path", "")))
        flags = Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
        tick.setFlags(flags if ranked else Qt.ItemFlag.NoItemFlags)
        tick.setCheckState(Qt.CheckState.Unchecked)
        self.table.setItem(row, 0, tick)
        self.table.setItem(row, 1, QTableWidgetItem(name))
        files = QTableWidgetItem(str(piece.get("path", "")))
        files.setToolTip("An image sequence" if piece.get("sequential") else "One file")
        self.table.setItem(row, 2, files)
        result = QLabel("" if ranked else f"No {dcc_label} ingestor takes it.")
        set_role(result, "muted")
        result.setWordWrap(True)
        choice = QComboBox()
        choice.setObjectName(f"ingest_with:{name}")
        for entry in ranked:
            choice.addItem(entry["label"], entry)
        choice.setEnabled(bool(ranked))
        mode = QComboBox()
        mode.setObjectName(f"mode:{name}")

        def modes(_index: int = 0) -> None:
            entry = choice.currentData() or {}
            current = mode.currentData()
            mode.clear()
            for m in entry.get("modes") or ():
                mode.addItem(m.title(), m)
            if current is not None and mode.findData(current) >= 0:
                mode.setCurrentIndex(mode.findData(current))

        choice.currentIndexChanged.connect(modes)
        modes()
        self.table.setCellWidget(row, 3, choice)
        self.table.setCellWidget(row, 4, mode)
        self.table.setCellWidget(row, 5, result)
        self.rows[name] = {"tick": tick, "choice": choice, "mode": mode, "result": result}

    # -- actions ---------------------------------------------------------------------------

    def ticked(self) -> list[str]:
        return [
            name
            for name, row in self.rows.items()
            if row["tick"].checkState() == Qt.CheckState.Checked
        ]

    def _toggle_all(self) -> None:
        usable = [r for r in self.rows.values() if r["tick"].flags() & Qt.ItemFlag.ItemIsEnabled]
        state = (
            Qt.CheckState.Unchecked
            if usable and all(r["tick"].checkState() == Qt.CheckState.Checked for r in usable)
            else Qt.CheckState.Checked
        )
        for row in usable:
            row["tick"].setCheckState(state)

    def _update_buttons(self) -> None:
        self.ingest_button.setEnabled(not self._busy)
        self.tick_all.setEnabled(not self._busy)

    def ingest_ticked(self) -> None:
        """Bring each ticked piece in, one after another, each with its own result."""
        self._queue = queue = self.ticked()
        if not queue:
            return
        self._busy = True
        self._update_buttons()

        def next_piece() -> None:
            if not queue:
                self._busy = False
                self._update_buttons()
                self.changed.emit()
                return
            name = queue.pop(0)
            row = self.rows[name]
            entry = row["choice"].currentData() or {}
            mode = row["mode"].currentData() or "import"
            self._show(name, "Bringing it in...", "muted")
            params = {
                "publish_version_id": self.version["id"],
                "element": self.element.get("path") or self.element.get("role"),
                "piece": name,
                "ingestor": entry.get("name"),
            }
            self._run(f"dcc.{mode}", params, lambda result: self._done(name, result, next_piece))

        next_piece()

    def done(self, code: int) -> None:
        # Closing stops the queue after the piece already in the DCC: nothing more comes
        # into the scene unseen. That piece's result still ends the run and fires changed.
        self._queue.clear()
        super().done(code)

    def _run(self, method: str, params: dict[str, Any], done: Callable[[dict], None]) -> None:
        def failed(exc: BaseException) -> None:
            text = exc.message if isinstance(exc, HubError) else str(exc)
            done({"ok": False, "message": text})

        self.background.run(lambda: self.api.call(method, **params), done, failed)

    def _done(self, name: str, result: dict[str, Any], then: Callable[[], None]) -> None:
        self.results[name] = result
        ok = bool(result.get("ok"))
        text = result.get("message") or ("Done" if ok else "Failed")
        self._show(name, text, "live" if ok else "danger")
        if ok:
            self.rows[name]["tick"].setCheckState(Qt.CheckState.Unchecked)
        then()

    def _show(self, name: str, text: str, role: str) -> None:
        label = self.rows[name]["result"]
        label.setText(text)
        set_role(label, role)
