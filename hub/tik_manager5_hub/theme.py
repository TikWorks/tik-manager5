"""The hub's dark and light themes: one palette each and one style sheet for both.

The look is a workbench, not a web page (2026-12-04): one flat window whose panes meet at
hairlines, square corners, neutral greys that sit beside a DCC, state in coloured words
rather than pills, and colour only where it means something.

The colours are TikWorks': orange (``BRAND_ORANGE``) is the primary accent (primary buttons,
the selected tab, selection, the logo), and cyan (``BRAND_CYAN``) is the contrast (focus
rings, badges). Bright yellow (``filtered``) means one thing only: a list is filtered, so
what is shown is not everything.

Widgets opt into a look with a ``role`` property (``primary``, ``ghost``, ``danger``,
``panel``, ``section``, ``muted``, ``title``...); the style sheet does the rest, so no widget
hard-codes a colour.
"""

from __future__ import annotations

from pathlib import Path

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
    "apply_theme_to",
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
    background="#1D1D1D",
    surface="#242424",
    surface_alt="#2C2C2C",
    hover="#313131",
    border="#383838",
    text="#DCDCDC",
    muted="#8F8F8F",
    accent=BRAND_ORANGE,
    accent_soft="#3E2B18",
    on_accent="#1A1005",
    contrast=BRAND_CYAN,
    contrast_soft="#173840",
    live="#6DBE77",
    live_soft="#24342A",
    assumed="#D9A441",
    stale="#6E6E6E",
    danger="#E5645F",
    danger_soft="#3A2423",
    thumb="#2F2F2F",
    promoted="#D8B34E",
    promoted_soft="#36301E",
    warning="#D9A444",
    warning_soft="#382F1E",
    filtered="#FFD60A",
    filtered_text="#FFD60A",
    filtered_soft="#3A3412",
    on_filtered="#1A1500",
    # A task's status (TM5-176): never orange, cyan or yellow, which mean works, publish
    # and filtered. Each also has its own shape, so colour is never the only cue.
    task_not_started="#8A92A4",
    task_in_progress="#3B82F6",
    task_review="#A77BFF",
    task_retake="#D9706A",
    task_done="#3FBF7F",
)

LIGHT = Palette(
    background="#E4E4E4",
    surface="#F2F2F2",
    surface_alt="#FFFFFF",
    hover="#E6E6E6",
    border="#CFCFCF",
    text="#1F1F1F",
    muted="#6A6A6A",
    accent=BRAND_ORANGE,
    accent_soft="#FBE0C6",
    on_accent="#1A1005",
    # Cyan text on white is hard to read; this darker cyan keeps the hue.
    contrast="#04809E",
    contrast_soft="#D3ECF3",
    live="#1F9D3A",
    live_soft="#E1EFE3",
    assumed="#C08410",
    stale="#A5A5A5",
    danger="#D93A40",
    danger_soft="#FDECEC",
    thumb="#DEDEDE",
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
    task_retake="#B0453F",
    task_done="#1F9D57",
)

#: The style sheet's images (a tick, a chevron), as a path Qt reads on every OS.
RESOURCES = (Path(__file__).resolve().parent / "resources").as_posix()

_current = {"palette": DARK, "name": "dark"}


def current() -> Palette:
    return _current["palette"]


def resolve_theme(name: str) -> str:
    """``dark`` or ``light`` for a setting of ``system``, ``dark`` or ``light``."""
    if name in ("dark", "light"):
        return name
    hints = QGuiApplication.styleHints()
    if hints is not None and hasattr(hints, "unsetColorScheme"):
        hints.unsetColorScheme()  # the system's, not the one apply_theme set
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

QFrame[role="panel"] {{ background: {surface}; border: none; }}
QFrame[role="bar"] {{ background: {background}; border-bottom: 1px solid {border}; }}
QFrame[role="dccbar"] {{ background: {surface_alt}; border: 1px solid {border};
                        border-radius: 2px; }}
QFrame[role="card"] {{ background: {surface_alt}; border: 1px solid {border};
                      border-radius: 2px; }}
QFrame[role="banner"] {{ background: {warning_soft}; border: 1px solid {warning};
                        border-radius: 2px; }}
QFrame[role="publish-mode"] {{ background: transparent; border: none; }}
QLabel[role="publish-mode"] {{ color: {contrast}; background: transparent; border: none; }}
QFrame[role="notice"] {{ background: {surface_alt}; border: 1px solid {border};
                        border-radius: 2px; }}
QFrame[role="notice-warning"] {{ background: {warning_soft}; border: 1px solid {warning_soft};
                                border-radius: 2px; }}
QFrame[role="notice-danger"] {{ background: {danger_soft}; border: 1px solid {danger_soft};
                               border-radius: 2px; }}
QFrame[role="element-card"] {{ background: {surface_alt}; border: 1px solid {border};
                              border-radius: 2px; }}
QFrame[role="popup"] {{ background: {hover}; border: 1px solid {border};
                       border-radius: 2px; }}
QLabel[role="strong"] {{ font-weight: 600; }}
QLabel[role="avatar"] {{ color: {accent}; background: {accent_soft}; border-radius: 12px;
                        font-size: 10px; font-weight: 700; }}
QLabel[role="fold-title"] {{ font-weight: 600; }}
QLabel[role="fold-muted"] {{ color: {muted}; font-size: 12px; }}
QLabel[role="fold-live"] {{ color: {live}; font-size: 12px; }}
QLabel[role="fold-warning"] {{ color: {warning}; font-size: 12px; }}
QLabel[role="fold-danger"] {{ color: {danger}; font-size: 12px; }}
QFrame[role="error"] {{ background: {danger_soft}; border: 1px solid {danger};
                       border-radius: 2px; }}
QFrame[role="thumb"], QLabel[role="thumb"] {{ background: {thumb}; border-radius: 2px;
                                              color: {muted}; }}

QLabel[role="section"] {{ color: {muted}; font-size: 12px; font-weight: 600; }}
QLabel[role="section-publish"] {{ color: {contrast}; font-size: 12px; font-weight: 600; }}
QLabel[role="muted"] {{ color: {muted}; }}
QLabel[role="title"] {{ font-size: 16px; font-weight: 600; }}
QLabel[role="hero"] {{ font-size: 18px; font-weight: 600; }}
QLabel[role="appname"] {{ font-size: 14px; font-weight: 700; }}
QLabel[role="logo"] {{ background: {accent}; color: {on_accent}; border-radius: 2px;
                      font-weight: 800; font-size: 12px; }}
QLabel[role="live"] {{ color: {live}; }}
QLabel[role="danger"] {{ color: {danger}; }}
QLabel[role="warning"] {{ color: {warning}; }}
QLabel[role="badge"] {{ color: {contrast}; font-size: 12px; font-weight: 600; }}
QLabel[role="badge-live"] {{ color: {live}; font-size: 12px; font-weight: 600; }}
QLabel[role="badge-promoted"] {{ color: {promoted}; font-size: 12px; font-weight: 600; }}
QLabel[role="badge-deleted"] {{ color: {danger}; font-size: 12px; font-weight: 600; }}
QLabel[role="badge-warning"] {{ color: {warning}; font-size: 12px; font-weight: 600; }}
QLabel[role="badge-muted"] {{ color: {muted}; font-size: 12px; font-weight: 600; }}
QLabel[role="tone-live"] {{ color: {live}; font-weight: 600; }}
QLabel[role="tone-info"] {{ color: {contrast}; font-weight: 600; }}
QLabel[role="tone-promoted"] {{ color: {promoted}; font-weight: 600; }}
QLabel[role="tone-warning"] {{ color: {warning}; font-weight: 600; }}
QLabel[role="tone-danger"] {{ color: {danger}; font-weight: 600; }}
QLabel[role="tone-muted"] {{ color: {muted}; font-weight: 600; }}
QLabel[role="mono"] {{ font-family: "JetBrains Mono", "Cascadia Mono", Consolas, Menlo,
                      monospace; font-size: 12px; color: {muted}; }}

QPushButton {{ background: {surface_alt}; border: 1px solid {border}; border-radius: 2px;
              padding: 4px 10px; }}
QPushButton[role="small"] {{ padding: 2px 8px; }}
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
QPushButton[role="promote"] {{ color: {text}; border: 1px solid {border};
                              background: {surface_alt}; }}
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
                           min-width: 0; border-radius: 2px; }}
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
                          font-size: 13px; border-bottom: 2px solid transparent; }}
QPushButton[role="tab"]:checked {{ color: {text}; border-bottom: 2px solid {accent}; }}
QPushButton[role="tab-publish"] {{ background: transparent; border: none; border-radius: 0;
                          padding: 6px 4px; margin-right: 14px; color: {muted};
                          font-size: 13px; border-bottom: 2px solid transparent; }}
QPushButton[role="tab-publish"]:checked {{ color: {contrast}; font-weight: 600;
                                          border-bottom: 2px solid {contrast}; }}
QFrame[role="segmented"] {{ background: {surface_alt}; border: 1px solid {border};
                           border-radius: 2px; }}
QPushButton[role="segment"] {{ background: transparent; border: none; border-radius: 0;
                              padding: 4px 8px; color: {muted}; }}
QPushButton[role="segment"]:checked {{ background: {hover}; color: {text}; font-weight: 600; }}
QPushButton[role="task-status"] {{ border: none; background: transparent; padding: 2px 4px;
                                  color: {muted}; }}
QPushButton[role="task-status"]:hover {{ color: {text}; background: transparent; }}
QPushButton[role="task-status"]::menu-indicator {{ image: none; width: 0; }}
QFrame[role="person-chip"] {{ background: {surface_alt}; border: 1px solid {border};
                             border-radius: 2px; }}
QToolButton[role="chip-x"] {{ background: transparent; border: none; color: {muted};
                             padding: 0 2px; }}
QToolButton[role="chip-x"]:hover {{ color: {text}; }}
QPushButton[role="round"] {{ border-radius: 2px; padding: 0; min-width: 24px;
                            max-width: 24px; min-height: 24px; max-height: 24px; }}
QPushButton[role="chip"] {{ padding: 3px 10px; border-radius: 2px; color: {muted}; }}
QPushButton[role="chip"]:checked {{ background: {accent_soft}; color: {text};
                               border: 1px solid {accent}; }}
QPushButton[role="status-live"], QPushButton[role="status-info"],
QPushButton[role="status-warning"], QPushButton[role="status-danger"],
QPushButton[role="status-muted"] {{ background: transparent; border: none; padding: 0 8px;
                                    font-size: 12px; color: {muted}; }}
QPushButton[role="status-live"] {{ color: {live}; }}
QPushButton[role="status-warning"] {{ color: {warning}; }}
QPushButton[role="status-danger"] {{ color: {danger}; }}
QPushButton[role="status-live"]:hover, QPushButton[role="status-info"]:hover,
QPushButton[role="status-warning"]:hover, QPushButton[role="status-danger"]:hover,
QPushButton[role="status-muted"]:hover {{ color: {text}; background: transparent; }}

QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {surface_alt}; border: 1px solid {border}; border-radius: 2px;
    padding: 4px 6px; selection-background-color: {accent}; selection-color: {on_accent}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus,
QDoubleSpinBox:focus {{ border: 1px solid {contrast}; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    color: {muted}; background: {surface}; font-style: italic; }}
QLineEdit[role="invalid"], QLineEdit[role="invalid"]:focus {{ border: 1px solid {danger}; }}
QLineEdit[role="search"] {{ border-radius: 2px; padding: 3px 8px; }}
QLineEdit[role="filter"] {{ border-radius: 2px; padding: 4px 8px; }}
QLineEdit[role="filter-active"] {{ border-radius: 2px; padding: 4px 8px;
                                  border: 1px solid {filtered}; }}
QFrame[role="pill"] {{ background: {filtered_soft}; border: 1px solid {filtered};
                      border-radius: 2px; }}
QLabel[role="pill"] {{ color: {text}; background: transparent; border: none;
                      font-size: 12px; }}
QToolButton[role="pill-close"] {{ background: transparent; border: none; color: {muted};
                                 padding: 0 2px; font-size: 11px; }}
QToolButton[role="pill-close"]:hover {{ color: {text}; }}
QToolButton[role="filter-menu"] {{ background: {surface_alt}; border: 1px solid {border};
                                  border-radius: 2px; padding: 3px 6px; }}
QToolButton[role="filter-menu"]:hover {{ background: {hover}; }}
QToolButton[role="filter-menu-active"] {{ background: {filtered}; color: {on_filtered};
    border: 1px solid {filtered}; border-radius: 2px; padding: 3px 6px; font-weight: 600; }}
QToolButton[role="filter-menu"]::menu-indicator,
QToolButton[role="filter-menu-active"]::menu-indicator {{ image: none; width: 0; }}
QLabel[role="section-filtered"] {{ color: {filtered_text}; font-size: 11px; font-weight: 700;
                                  letter-spacing: 1px; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox::down-arrow {{ image: url({res}/chevron.svg); width: 10px; height: 10px; }}
QComboBox QAbstractItemView {{ background: {surface}; border: 1px solid {border};
                              selection-background-color: {accent_soft};
                              selection-color: {text}; }}

QTreeView, QListView, QListWidget, QTreeWidget {{ background: transparent; border: none;
    outline: 0; show-decoration-selected: 1; }}
QTreeView::item, QListView::item {{ padding: 2px 2px; border-radius: 0; }}
QTreeView::item:hover, QListView::item:hover {{ background: {hover}; }}
QTreeView::item:selected, QListView::item:selected {{ background: {accent_soft};
                                                     color: {text}; }}

QTableView {{ background: transparent; border: 1px solid {border}; border-radius: 2px;
             gridline-color: {border}; }}
QHeaderView::section {{ background: {surface_alt}; color: {muted}; border: none;
                       border-bottom: 1px solid {border}; padding: 5px 8px;
                       font-size: 11px; font-weight: 600; }}
QTableCornerButton::section {{ background: {surface_alt}; border: none; }}

QTabWidget::pane {{ background: {background}; border: none; border-top: 1px solid {border}; }}
QTabBar {{ background: transparent; qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; border: none; border-bottom: 2px solid transparent;
               padding: 6px 4px; margin-right: 14px; color: {muted}; }}
QTabBar::tab:hover {{ color: {text}; }}
QTabBar::tab:selected {{ color: {text}; border-bottom: 2px solid {accent}; }}

QMenu {{ background: {surface}; border: 1px solid {border}; padding: 4px; }}
QMenu::item {{ padding: 5px 22px 5px 14px; }}
QMenuBar {{ background: {background}; border: none; padding: 0 4px; }}
QMenuBar::item {{ padding: 6px 10px; background: transparent; }}
QMenuBar::item:selected {{ background: {hover}; }}
QMenu::item:selected {{ background: {accent_soft}; }}
QMenu::item:disabled {{ color: {stale}; }}
QMenu::separator {{ height: 1px; background: {border}; margin: 4px 6px; }}

QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {border};
                       border-radius: 2px; background: {surface_alt}; }}
QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent};
                               image: url({res}/check.svg); }}
QTreeView::indicator {{ width: 14px; height: 14px; border: 1px solid {muted};
                     border-radius: 2px; background: {surface_alt}; }}
QTreeView::indicator:checked {{ background: {accent}; border-color: {accent}; }}
QListWidget[role="plugin-list"] {{ background: {surface}; border: 1px solid {border}; }}
QListWidget[role="plugin-list"]::item {{ padding: 0; }}
QPushButton[role="dcc-toggle"] {{ background: transparent; border: 1px solid transparent;
                                 padding: 0; min-width: 0; }}
QPushButton[role="dcc-toggle"]:hover {{ background: {hover}; }}
QPushButton[role="dcc-toggle"]:checked {{ background: {accent_soft};
                                         border: 1px solid {accent}; }}
QListWidget[role="people"]::indicator {{ width: 16px; height: 16px; border: 1px solid {muted};
                                       border-radius: 2px; background: {surface_alt}; }}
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
QScrollBar::handle {{ background: {border}; border-radius: 0; min-height: 24px;
                     min-width: 24px; }}
QScrollBar::handle:hover {{ background: {stale}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QSplitter::handle {{ background: transparent; }}
QSplitter#body::handle {{ background: {border}; }}
QStatusBar {{ background: {background}; border-top: 1px solid {border}; color: {muted}; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ padding: 0 8px; }}
"""


def _qt_palette(palette: Palette) -> QPalette:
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
    return qt_palette


def apply_theme(app: QApplication, setting: str) -> str:
    """Apply ``setting`` (system, dark or light) to ``app``; returns dark or light."""
    name = resolve_theme(setting)
    palette = DARK if name == "dark" else LIGHT
    _current.update(palette=palette, name=name)
    app.setPalette(_qt_palette(palette))
    hints = QGuiApplication.styleHints()
    if hints is not None and hasattr(hints, "setColorScheme"):
        # Qt 6.8+: windows' own title bars (Windows) follow the hub's theme, also when a
        # DCC that runs light owns the window.
        hints.setColorScheme(Qt.ColorScheme.Dark if name == "dark" else Qt.ColorScheme.Light)
    app.setStyleSheet(STYLE.format(res=RESOURCES, **palette))
    return name


def apply_theme_to(widget: QWidget, setting: str) -> str:
    """Apply ``setting`` to ``widget`` and the windows it opens only, not to the
    application: the hub's dialogs inside a DCC look like the hub's, and the DCC keeps
    its own look. Returns dark or light."""
    name = resolve_theme(setting)
    palette = DARK if name == "dark" else LIGHT
    _current.update(palette=palette, name=name)
    widget.setAttribute(Qt.WidgetAttribute.WA_WindowPropagation, True)
    widget.setPalette(_qt_palette(palette))
    widget.setStyleSheet(STYLE.format(res=RESOURCES, **palette))
    return name
