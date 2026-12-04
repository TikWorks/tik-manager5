"""The hub's dark and light themes: one palette each and one style sheet for both.

The colours are TikWorks': orange (``BRAND_ORANGE``) is the primary accent (primary buttons,
the selected tab, selection, the logo), and cyan (``BRAND_CYAN``) is the contrast (focus
rings, badges). Bright yellow (``filtered``) means one thing only: a list is filtered, so
what is shown is not everything.

Widgets opt into a look with a ``role`` property (``primary``, ``ghost``, ``danger``,
``panel``, ``section``, ``muted``, ``title``...); the style sheet does the rest, so no widget
hard-codes a colour.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QWidget

__all__ = [
    "BRAND_CYAN",
    "BRAND_ORANGE",
    "DARK",
    "LIGHT",
    "Palette",
    "apply_theme",
    "current",
    "resolve_theme",
    "set_role",
]

#: TikWorks' official colours.
BRAND_ORANGE = "#FE7E00"
BRAND_CYAN = "#07B2DA"


class Palette(dict):
    def __getattr__(self, name: str) -> str:
        return self[name]


DARK = Palette(
    background="#14161B",
    surface="#1B1E25",
    surface_alt="#232732",
    hover="#2A2F3B",
    border="#2C313D",
    text="#E7E9EF",
    muted="#8A92A4",
    accent=BRAND_ORANGE,
    accent_soft="#3D2812",
    on_accent="#1A1005",
    contrast=BRAND_CYAN,
    contrast_soft="#123A45",
    live="#3FB950",
    live_soft="#1C3324",
    assumed="#D9A441",
    stale="#5F6676",
    danger="#F2555A",
    danger_soft="#3A1F24",
    thumb="#262B36",
    promoted="#E3B341",
    promoted_soft="#3A3020",
    warning="#F0A22E",
    warning_soft="#3B2D17",
    filtered="#FFD60A",
    filtered_text="#FFD60A",
    filtered_soft="#3A3412",
    on_filtered="#1A1500",
    # A task's status (TM5-176): never orange, cyan or yellow, which mean works, publish
    # and filtered. Each also has its own shape, so colour is never the only cue.
    task_not_started="#8A92A4",
    task_in_progress="#3B82F6",
    task_review="#A77BFF",
    task_done="#3FBF7F",
)

LIGHT = Palette(
    background="#F3F4F7",
    surface="#FFFFFF",
    surface_alt="#F1F3F7",
    hover="#EAEDF3",
    border="#E0E3EA",
    text="#1B2130",
    muted="#687084",
    accent=BRAND_ORANGE,
    accent_soft="#FFE8D1",
    on_accent="#1A1005",
    # Cyan text on white is hard to read; this darker cyan keeps the hue.
    contrast="#04809E",
    contrast_soft="#DDF4FA",
    live="#1F9D3A",
    live_soft="#E3F5E7",
    assumed="#C08410",
    stale="#A2A8B5",
    danger="#D93A40",
    danger_soft="#FDECEC",
    thumb="#E6E9F0",
    promoted="#A86A00",
    promoted_soft="#FFF3D6",
    warning="#C77700",
    warning_soft="#FFF0D9",
    # Yellow on white needs a deeper shade to read; it stays unmistakably yellow.
    filtered="#E0B400",
    filtered_text="#8A6D00",
    filtered_soft="#FFF6C7",
    on_filtered="#1A1500",
    task_not_started="#687084",
    task_in_progress="#2563EB",
    task_review="#7C4DDB",
    task_done="#1F9D57",
)

_current = {"palette": DARK, "name": "dark"}


def current() -> Palette:
    return _current["palette"]


def resolve_theme(name: str) -> str:
    """``dark`` or ``light`` for a setting of ``system``, ``dark`` or ``light``."""
    if name in ("dark", "light"):
        return name
    hints = QGuiApplication.styleHints()
    scheme = hints.colorScheme() if hints is not None else Qt.ColorScheme.Unknown
    return "light" if scheme == Qt.ColorScheme.Light else "dark"


def set_role(widget: QWidget, role: str) -> QWidget:
    """Give ``widget`` a style role and re-polish it."""
    widget.setProperty("role", role)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    return widget


STYLE = """
* {{ font-size: 13px; }}
QWidget {{ color: {text}; background: transparent; }}
QMainWindow, QDialog, QWidget#HubRoot {{ background: {background}; }}
QToolTip {{ background: {surface_alt}; color: {text}; border: 1px solid {border};
           padding: 4px 6px; }}

QFrame[role="panel"] {{ background: {surface}; border: 1px solid {border};
                       border-radius: 10px; }}
QFrame[role="bar"] {{ background: {surface}; border-bottom: 1px solid {border}; }}
QFrame[role="dccbar"] {{ background: {surface_alt}; border: 1px solid {border};
                        border-radius: 8px; }}
QFrame[role="card"] {{ background: {surface_alt}; border: 1px solid {border};
                      border-radius: 8px; }}
QFrame[role="banner"] {{ background: {warning_soft}; border: 1px solid {warning};
                        border-radius: 8px; }}
QFrame[role="publish-mode"] {{ background: {contrast_soft}; border: 1px solid {contrast};
                              border-radius: 8px; }}
QLabel[role="publish-mode"] {{ color: {text}; background: transparent; border: none; }}
QLabel[role="publish-mode-tag"] {{ color: {surface}; background: {contrast}; border: none;
                                  border-radius: 4px;
                                  padding: 1px 6px; font-size: 11px; font-weight: 700;
                                  letter-spacing: 1px; }}
QFrame[role="notice"] {{ background: {surface_alt}; border: 1px solid {border};
                        border-radius: 8px; }}
QFrame[role="notice-warning"] {{ background: {warning_soft}; border: 1px solid {warning_soft};
                                border-radius: 8px; }}
QFrame[role="notice-danger"] {{ background: {danger_soft}; border: 1px solid {danger_soft};
                               border-radius: 8px; }}
QFrame[role="element-card"] {{ background: {surface_alt}; border: 1px solid {border};
                              border-radius: 8px; }}
QFrame[role="popup"] {{ background: {hover}; border: 1px solid {border};
                       border-radius: 8px; }}
QLabel[role="strong"] {{ font-weight: 600; }}
QLabel[role="avatar"] {{ color: {accent}; background: {accent_soft}; border-radius: 12px;
                        font-size: 10px; font-weight: 700; }}
QLabel[role="fold-title"] {{ font-weight: 600; }}
QLabel[role="fold-muted"] {{ color: {muted}; font-size: 12px; }}
QLabel[role="fold-live"] {{ color: {live}; font-size: 12px; }}
QLabel[role="fold-warning"] {{ color: {warning}; font-size: 12px; }}
QLabel[role="fold-danger"] {{ color: {danger}; font-size: 12px; }}
QFrame[role="error"] {{ background: {danger_soft}; border: 1px solid {danger};
                       border-radius: 8px; }}
QFrame[role="thumb"], QLabel[role="thumb"] {{ background: {thumb}; border-radius: 8px;
                                              color: {muted}; }}

QLabel[role="section"] {{ color: {muted}; font-size: 11px; font-weight: 600;
                         letter-spacing: 1px; }}
QLabel[role="section-publish"] {{ color: {contrast}; font-size: 11px; font-weight: 600;
                                 letter-spacing: 1px; }}
QLabel[role="muted"] {{ color: {muted}; }}
QLabel[role="title"] {{ font-size: 20px; font-weight: 600; }}
QLabel[role="hero"] {{ font-size: 24px; font-weight: 700; }}
QLabel[role="appname"] {{ font-size: 14px; font-weight: 700; }}
QLabel[role="logo"] {{ background: {accent}; color: {on_accent}; border-radius: 7px;
                      font-weight: 800; font-size: 12px; }}
QLabel[role="live"] {{ color: {live}; }}
QLabel[role="danger"] {{ color: {danger}; }}
QLabel[role="warning"] {{ color: {warning}; }}
QLabel[role="badge"] {{ color: {contrast}; background: {contrast_soft}; border-radius: 4px;
                       padding: 1px 6px; font-size: 11px; font-weight: 600; }}
QLabel[role="badge-live"] {{ color: {live}; background: {live_soft}; border-radius: 4px;
                            padding: 1px 6px; font-size: 11px; font-weight: 600; }}
QLabel[role="badge-promoted"] {{ color: {promoted}; background: {promoted_soft};
                                border-radius: 4px; padding: 1px 6px; font-size: 11px;
                                font-weight: 600; }}
QLabel[role="badge-deleted"] {{ color: {danger}; background: {danger_soft};
                               border-radius: 4px; padding: 1px 6px; font-size: 11px;
                               font-weight: 600; }}
QLabel[role="badge-warning"] {{ color: {warning}; background: {warning_soft};
                               border-radius: 4px; padding: 1px 6px; font-size: 11px;
                               font-weight: 600; }}
QLabel[role="badge-muted"] {{ color: {muted}; background: {hover}; border-radius: 4px;
                             padding: 1px 6px; font-size: 11px; font-weight: 600; }}
QLabel[role="tone-live"] {{ color: {live}; background: {live_soft}; border-radius: 4px;
                           padding: 3px 8px; font-weight: 600; }}
QLabel[role="tone-info"] {{ color: {contrast}; background: {contrast_soft}; border-radius: 4px;
                           padding: 3px 8px; font-weight: 600; }}
QLabel[role="tone-promoted"] {{ color: {promoted}; background: {promoted_soft};
                               border-radius: 4px; padding: 3px 8px; font-weight: 600; }}
QLabel[role="tone-warning"] {{ color: {warning}; background: {warning_soft};
                              border-radius: 4px; padding: 3px 8px; font-weight: 600; }}
QLabel[role="tone-danger"] {{ color: {danger}; background: {danger_soft}; border-radius: 4px;
                             padding: 3px 8px; font-weight: 600; }}
QLabel[role="tone-muted"] {{ color: {muted}; background: {hover}; border-radius: 4px;
                            padding: 3px 8px; font-weight: 600; }}
QLabel[role="mono"] {{ font-family: "JetBrains Mono", "Cascadia Mono", Consolas, Menlo,
                      monospace; font-size: 12px; color: {muted}; }}

QPushButton {{ background: {surface_alt}; border: 1px solid {border}; border-radius: 6px;
              padding: 5px 10px; }}
QPushButton[role="small"] {{ padding: 3px 8px; }}
QPushButton:hover {{ background: {hover}; }}
QPushButton:disabled {{ color: {stale}; }}
QPushButton[role="primary"] {{ background: {accent}; color: {on_accent}; border: none;
                              font-weight: 600; }}
QPushButton[role="primary"]:hover {{ background: {accent}; }}
QPushButton[role="primary"]:disabled {{ background: {accent_soft}; color: {muted}; }}
QPushButton[role="primary-more"] {{ background: {accent}; color: {on_accent}; border: none;
                                   border-left: 1px solid {on_accent}; padding: 5px 0; }}
QPushButton[role="primary-more"]::menu-indicator {{ image: none; width: 0; }}
QPushButton[role="primary-more"]:disabled {{ background: {accent_soft}; }}
QPushButton[role="primary-publish"] {{ background: {contrast}; color: {surface}; border: none;
                                      font-weight: 600; padding: 3px 10px; }}
QPushButton[role="primary-publish"]:disabled {{ background: {contrast_soft}; color: {muted}; }}
QPushButton[role="promote"] {{ color: {promoted}; border: 1px solid {promoted};
                              background: {promoted_soft}; font-weight: 600; }}
QPushButton[role="promote"]:disabled {{ color: {muted}; border-color: {border};
                                       background: {surface_alt}; }}
QPushButton[role="fold"] {{ background: transparent; border: none; border-radius: 0;
                           border-top: 1px solid {border}; text-align: left; padding: 0; }}
QPushButton[role="fold"]:hover {{ background: {hover}; }}
QPushButton[role="small"]::menu-indicator {{ image: none; width: 0; }}
QPushButton[role="danger"] {{ background: {danger}; color: white; border: none;
                             font-weight: 600; }}
QPushButton[role="conflicts"] {{ background: transparent; border: none; color: {warning};
                                 text-align: left; padding: 2px 0; }}
QPushButton[role="conflicts"]:hover {{ text-decoration: underline; }}
QPushButton[role="ghost"] {{ background: transparent; border: none; color: {muted};
                            padding: 5px 10px; }}
QPushButton[role="ghost"]:hover {{ color: {text}; background: {hover}; }}
QPushButton[role="ghost"]::menu-indicator {{ image: none; width: 0; }}
QPushButton[role="icon"] {{ background: transparent; border: none; padding: 0;
                           min-width: 0; border-radius: 6px; }}
QPushButton[role="icon"]:hover {{ background: {hover}; }}
QPushButton[role="icon"]::menu-indicator {{ image: none; width: 0; }}
QPushButton[role="small-menu"] {{ padding: 5px 10px; }}
QPushButton[role="small-menu"]::menu-indicator {{ image: none; width: 0; }}
QPushButton[role="link"] {{ background: transparent; border: none; color: {muted};
                           text-align: left; padding: 2px 0; min-width: 0; }}
QPushButton[role="link"]:hover {{ color: {text}; text-decoration: underline; }}
QPushButton[role="updates"] {{ background: transparent; border: 1px solid {warning};
                              color: {warning}; padding: 4px 10px; }}
QPushButton[role="updates"]:hover {{ background: {hover}; }}
QPushButton[role="tab"] {{ background: transparent; border: none; border-radius: 0;
                          padding: 6px 4px; margin-right: 14px; color: {muted};
                          font-size: 14px; border-bottom: 2px solid transparent; }}
QPushButton[role="tab"]:checked {{ color: {text}; border-bottom: 2px solid {accent}; }}
QPushButton[role="tab-publish"] {{ background: transparent; border: none; border-radius: 0;
                          padding: 6px 4px; margin-right: 14px; color: {muted};
                          font-size: 14px; border-bottom: 2px solid transparent; }}
QPushButton[role="tab-publish"]:checked {{ color: {contrast}; font-weight: 600;
                                          border-bottom: 2px solid {contrast}; }}
QFrame[role="segmented"] {{ background: {background}; border: 1px solid {border};
                           border-radius: 7px; }}
QPushButton[role="segment"] {{ background: transparent; border: none; border-radius: 5px;
                              padding: 4px 8px; color: {muted}; }}
QPushButton[role="segment"]:checked {{ background: {hover}; color: {text}; font-weight: 600; }}
QPushButton[role="task-status"] {{ padding: 3px 10px 3px 8px; border-radius: 12px; }}
QPushButton[role="task-status"]::menu-indicator {{ image: none; width: 0; }}
QFrame[role="person-chip"] {{ background: {surface_alt}; border: 1px solid {border};
                             border-radius: 12px; }}
QToolButton[role="chip-x"] {{ background: transparent; border: none; color: {muted};
                             padding: 0 2px; }}
QToolButton[role="chip-x"]:hover {{ color: {text}; }}
QPushButton[role="round"] {{ border-radius: 12px; padding: 0; min-width: 24px;
                            max-width: 24px; min-height: 24px; max-height: 24px; }}
QPushButton[role="chip"] {{ padding: 3px 10px; border-radius: 11px; color: {muted}; }}
QPushButton[role="chip"]:checked {{ background: {accent_soft}; color: {text};
                               border: 1px solid {accent}; }}
QPushButton[role="status-live"] {{ color: {live}; background: {live_soft};
    border: 1px solid {live_soft}; border-radius: 10px; padding: 2px 10px; font-size: 12px; }}
QPushButton[role="status-live"]:hover {{ border: 1px solid {live}; }}
QPushButton[role="status-info"] {{ color: {contrast}; background: {contrast_soft};
    border: 1px solid {contrast_soft}; border-radius: 10px; padding: 2px 10px; font-size: 12px; }}
QPushButton[role="status-info"]:hover {{ border: 1px solid {contrast}; }}
QPushButton[role="status-warning"] {{ color: {warning}; background: {warning_soft};
    border: 1px solid {warning}; border-radius: 10px; padding: 2px 10px; font-size: 12px; }}
QPushButton[role="status-warning"]:hover {{ border: 1px solid {warning}; }}
QPushButton[role="status-danger"] {{ color: {danger}; background: {danger_soft};
    border: 1px solid {danger}; border-radius: 10px; padding: 2px 10px; font-size: 12px; }}
QPushButton[role="status-danger"]:hover {{ border: 1px solid {danger}; }}
QPushButton[role="status-muted"] {{ color: {muted}; background: {surface};
    border: 1px solid {border}; border-radius: 10px; padding: 2px 10px; font-size: 12px; }}
QPushButton[role="status-muted"]:hover {{ border: 1px solid {muted}; }}

QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {surface_alt}; border: 1px solid {border}; border-radius: 6px;
    padding: 5px 8px; selection-background-color: {accent}; selection-color: {on_accent}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus,
QDoubleSpinBox:focus {{ border: 1px solid {contrast}; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    color: {muted}; background: {surface}; font-style: italic; }}
QLineEdit[role="search"] {{ border-radius: 8px; padding: 6px 10px; }}
QLineEdit[role="filter"] {{ border-radius: 8px; padding: 5px 10px; }}
QLineEdit[role="filter-active"] {{ border-radius: 8px; padding: 5px 10px;
                                  border: 1px solid {filtered}; }}
QFrame[role="pill"] {{ background: {filtered_soft}; border: 1px solid {filtered};
                      border-radius: 10px; }}
QLabel[role="pill"] {{ color: {text}; background: transparent; border: none;
                      font-size: 12px; }}
QToolButton[role="pill-close"] {{ background: transparent; border: none; color: {muted};
                                 padding: 0 2px; font-size: 11px; }}
QToolButton[role="pill-close"]:hover {{ color: {text}; }}
QToolButton[role="filter-menu"] {{ background: {surface_alt}; border: 1px solid {border};
                                  border-radius: 6px; padding: 3px 6px; }}
QToolButton[role="filter-menu"]:hover {{ background: {hover}; }}
QToolButton[role="filter-menu-active"] {{ background: {filtered}; color: {on_filtered};
    border: 1px solid {filtered}; border-radius: 6px; padding: 3px 6px; font-weight: 600; }}
QToolButton[role="filter-menu"]::menu-indicator,
QToolButton[role="filter-menu-active"]::menu-indicator {{ image: none; width: 0; }}
QLabel[role="section-filtered"] {{ color: {filtered_text}; font-size: 11px; font-weight: 700;
                                  letter-spacing: 1px; }}
QComboBox QAbstractItemView {{ background: {surface}; border: 1px solid {border};
                              selection-background-color: {accent_soft};
                              selection-color: {text}; }}

QTreeView, QListView, QListWidget, QTreeWidget {{ background: transparent; border: none;
    outline: 0; show-decoration-selected: 1; }}
QTreeView::item, QListView::item {{ padding: 4px 4px; border-radius: 6px; }}
QTreeView::item:hover, QListView::item:hover {{ background: {hover}; }}
QTreeView::item:selected, QListView::item:selected {{ background: {accent_soft};
                                                     color: {text}; }}

QTableView {{ background: transparent; border: 1px solid {border}; border-radius: 8px;
             gridline-color: {border}; }}
QHeaderView::section {{ background: {surface_alt}; color: {muted}; border: none;
                       border-bottom: 1px solid {border}; padding: 5px 8px;
                       font-size: 11px; font-weight: 600; }}
QTableCornerButton::section {{ background: {surface_alt}; border: none; }}

QMenu {{ background: {surface}; border: 1px solid {border}; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: {accent_soft}; }}
QMenu::item:disabled {{ color: {stale}; }}
QMenu::separator {{ height: 1px; background: {border}; margin: 4px 6px; }}

QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {border};
                       border-radius: 4px; background: {surface_alt}; }}
QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; }}
QTreeView::indicator {{ width: 14px; height: 14px; border: 1px solid {muted};
                     border-radius: 3px; background: {surface_alt}; }}
QTreeView::indicator:checked {{ background: {accent}; border-color: {accent}; }}
QListWidget[role="people"]::indicator {{ width: 16px; height: 16px; border: 1px solid {muted};
                                       border-radius: 4px; background: {surface_alt}; }}
QListWidget[role="people"]::indicator:checked {{ background: {accent}; border-color: {accent}; }}
QListWidget[role="people"]::indicator:indeterminate {{ background: {accent_soft};
                                                     border-color: {accent}; }}
QListWidget[role="people"]::item {{ padding: 4px 2px; }}
QRadioButton {{ spacing: 8px; }}
QRadioButton::indicator {{ width: 14px; height: 14px; border: 1px solid {muted};
                          border-radius: 8px; background: {surface_alt}; }}
QRadioButton::indicator:checked {{ border: 4px solid {accent}; width: 8px; height: 8px;
                                  background: {on_accent}; }}

QScrollBar:vertical {{ width: 10px; background: transparent; margin: 2px; }}
QScrollBar:horizontal {{ height: 10px; background: transparent; margin: 2px; }}
QScrollBar::handle {{ background: {border}; border-radius: 4px; min-height: 24px;
                     min-width: 24px; }}
QScrollBar::handle:hover {{ background: {stale}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QSplitter::handle {{ background: transparent; }}
QStatusBar {{ background: {surface}; border-top: 1px solid {border}; color: {muted}; }}
QStatusBar::item {{ border: none; }}
"""


def apply_theme(app: QApplication, setting: str) -> str:
    """Apply ``setting`` (system, dark or light) to ``app``; returns dark or light."""
    name = resolve_theme(setting)
    palette = DARK if name == "dark" else LIGHT
    _current.update(palette=palette, name=name)
    qt_palette = QPalette()
    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
        qt_palette.setColor(group, QPalette.ColorRole.Window, QColor(palette.background))
        qt_palette.setColor(group, QPalette.ColorRole.Base, QColor(palette.surface))
        qt_palette.setColor(group, QPalette.ColorRole.AlternateBase, QColor(palette.surface_alt))
        qt_palette.setColor(group, QPalette.ColorRole.Text, QColor(palette.text))
        qt_palette.setColor(group, QPalette.ColorRole.WindowText, QColor(palette.text))
        qt_palette.setColor(group, QPalette.ColorRole.ButtonText, QColor(palette.text))
        qt_palette.setColor(group, QPalette.ColorRole.Button, QColor(palette.surface_alt))
        qt_palette.setColor(group, QPalette.ColorRole.Highlight, QColor(palette.accent_soft))
        qt_palette.setColor(group, QPalette.ColorRole.HighlightedText, QColor(palette.text))
        qt_palette.setColor(group, QPalette.ColorRole.PlaceholderText, QColor(palette.muted))
    qt_palette.setColor(
        QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(palette.stale)
    )
    qt_palette.setColor(
        QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(palette.stale)
    )
    app.setPalette(qt_palette)
    app.setStyleSheet(STYLE.format(**palette))
    return name
