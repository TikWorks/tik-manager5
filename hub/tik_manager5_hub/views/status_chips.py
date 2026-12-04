"""The header's status chips and the colour legend (TM5-173).

One row: the project (its path to copy), the studio its settings come from, the linked
tracker, the version-number relay, and who the hub acts as. Each chip says its state in
words, in the tone ``tik_manager5_hub.status`` gives it, and opens what it describes.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub.status import LEGEND
from tik_manager5_hub.theme import set_role

__all__ = ["CHIPS", "ChipRow", "LegendDialog"]

#: The chips, left to right.
CHIPS = ("project", "studio", "tracker", "relay", "person")


class ChipRow(QWidget):
    """``clicked(name)`` when a chip is pressed."""

    clicked = Signal(str)

    def __init__(self, parent=None, custom: dict[str, QPushButton] | None = None):
        """``custom``: chips that fill themselves (the studio and person chips read the
        studio binding and the person's role, TM5-121..124) in place of plain ones."""
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.chips: dict[str, QPushButton] = {}
        for name in CHIPS:
            chip = (custom or {}).get(name)
            if chip is None:
                chip = QPushButton("")
                chip.setObjectName(f"chip:{name}")
                chip.setCursor(Qt.CursorShape.PointingHandCursor)
                set_role(chip, "status-muted")
            chip.clicked.connect(lambda _=False, n=name: self.clicked.emit(n))
            row.addWidget(chip)
            self.chips[name] = chip
        row.addStretch(1)

    def __getitem__(self, name: str) -> QPushButton:
        return self.chips[name]

    def set(self, name: str, words: str, tone: str, tip: str = "") -> None:
        chip = self.chips[name]
        chip.setText(words)
        chip.setToolTip(tip)
        chip.setProperty("tone", tone)
        set_role(chip, f"status-{tone}")
        # "No tracker" and the like say nothing worth a place on screen (the tooltip and
        # Help still explain them); the project's name is in the menu bar already.
        chip.setVisible(bool(words) and not words.startswith("No ") and name != "project")

    def tone(self, name: str) -> str:
        return str(self.chips[name].property("tone") or "")


class LegendDialog(QDialog):
    """Help > Colours and Badges: each colour's one meaning, with examples."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Colours and Badges")
        self.setMinimumWidth(620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(12)
        intro = QLabel(
            "Each colour means one thing everywhere in Tik Manager, and always comes with "
            "words: a badge or a chip says its state, so nothing depends on colour alone. "
            "Orange marks the selection and the main action; it is never a status."
        )
        intro.setWordWrap(True)
        set_role(intro, "muted")
        layout.addWidget(intro)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        self.rows: list[tuple[QLabel, QLabel]] = []
        for row, (tone, colour, meaning, examples) in enumerate(LEGEND):
            swatch = QLabel(colour)
            swatch.setAlignment(Qt.AlignmentFlag.AlignCenter)
            swatch.setMinimumWidth(64)
            set_role(swatch, f"tone-{tone}")
            text = QLabel(f"<b>{meaning}</b><br>{examples}")
            text.setWordWrap(True)
            grid.addWidget(swatch, row, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(text, row, 1)
            self.rows.append((swatch, text))
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        layout.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
        self.resize(660, self.heightForWidth(660) if self.hasHeightForWidth() else 440)
