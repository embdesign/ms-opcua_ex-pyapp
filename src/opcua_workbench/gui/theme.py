"""Application theme: light, dark and system (Qt Fusion + one stylesheet per mode).

Keeping all styling in one place makes the GUI consistent and avoids per-widget
inline styles. Blocks that need dynamic colours (the connection status chip) use
Qt dynamic properties and :func:`set_chip_state`.

``apply_theme(app, mode)`` is the only entry point; the window calls it again
when the operator switches appearance, so a theme change never needs a restart.
"""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication, QLabel

ACCENT = "#14639e"
ACCENT_DARK = "#4d9fd6"
ERROR = "#b3261e"

THEME_LIGHT = "light"
THEME_DARK = "dark"
THEME_SYSTEM = "system"
THEME_MODES = (THEME_LIGHT, THEME_DARK, THEME_SYSTEM)

_LIGHT = """
QWidget {
    color: #1b2533;
    font-size: 10pt;
}
QMainWindow, QDialog {
    background: #f2f4f7;
}
QMenuBar {
    background: #f2f4f7;
    border-bottom: 1px solid #e0e5ec;
}
QMenuBar::item { padding: 4px 10px; background: transparent; }
QMenuBar::item:selected { background: #e3ebf5; border-radius: 4px; }
QMenu { background: #ffffff; border: 1px solid #d9dfe7; padding: 4px; }
QMenu::item { padding: 6px 22px; border-radius: 4px; }
QMenu::item:selected { background: #e3ebf5; }

QGroupBox {
    background: #ffffff;
    border: 1px solid #d9dfe7;
    border-radius: 8px;
    margin-top: 16px;
    padding: 14px 12px 12px 12px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 5px;
    color: #3b4d63;
}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background: #ffffff;
    border: 1px solid #c8d1dc;
    border-radius: 6px;
    padding: 6px 8px;
    min-height: 18px;
    selection-background-color: #14639e;
    selection-color: #ffffff;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
    border: 1px solid #14639e;
}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
    background: #eef1f5;
    color: #8b97a5;
}
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView {
    background: #ffffff;
    border: 1px solid #c8d1dc;
    selection-background-color: #dcebf8;
    selection-color: #12314a;
    padding: 4px;
}

QPushButton {
    background: #ffffff;
    border: 1px solid #c8d1dc;
    border-radius: 6px;
    padding: 7px 16px;
    font-weight: 600;
    color: #22303f;
    min-height: 18px;
}
QPushButton:hover { background: #f4f7fb; border-color: #9fb0c4; }
QPushButton:pressed { background: #e8eef6; }
QPushButton:disabled { color: #9aa6b4; background: #eef1f5; border-color: #dde3ea; }
QPushButton#primary {
    background: #14639e;
    border-color: #14639e;
    color: #ffffff;
}
QPushButton#primary:hover { background: #0f5286; border-color: #0f5286; }
QPushButton#primary:disabled { background: #a9c3d8; border-color: #a9c3d8; color: #f2f6fa; }
QPushButton#danger { color: #b3261e; border-color: #e2b8b4; }
QPushButton#danger:hover { background: #fdeceb; }
QPushButton#flat { border: none; background: transparent; color: #14639e; }

QTabWidget::pane {
    border: 1px solid #d9dfe7;
    border-radius: 8px;
    background: #ffffff;
    top: -1px;
}
QTabBar::tab {
    background: transparent;
    padding: 9px 18px;
    margin-right: 3px;
    border-radius: 6px 6px 0 0;
    color: #51637a;
    font-weight: 600;
}
QTabBar::tab:selected {
    background: #ffffff;
    color: #14639e;
    border: 1px solid #d9dfe7;
    border-bottom-color: #ffffff;
}
QTabBar::tab:hover { color: #14639e; }

QTreeWidget, QTableWidget, QTableView, QListWidget {
    background: #ffffff;
    border: 1px solid #d9dfe7;
    border-radius: 8px;
    alternate-background-color: #f7f9fc;
    gridline-color: #e6ebf1;
    selection-background-color: #dcebf8;
    selection-color: #12314a;
}
QTreeWidget::item, QListWidget::item, QTableView::item { padding: 4px 2px; }
QTreeWidget::item:selected, QListWidget::item:selected, QTableView::item:selected { border-radius: 4px; }
QHeaderView::section {
    background: #eef2f7;
    border: none;
    border-bottom: 1px solid #d9dfe7;
    padding: 6px 8px;
    font-weight: 600;
    color: #42536a;
}
QTableCornerButton::section { background: #eef2f7; border: none; }

QProgressBar {
    border: 1px solid #d9dfe7;
    border-radius: 6px;
    background: #eef1f5;
    max-height: 14px;
    text-align: center;
    font-size: 8pt;
    color: #38495c;
}
QProgressBar::chunk { background: #14639e; border-radius: 5px; }

QPlainTextEdit, QTextEdit {
    background: #ffffff;
    border: 1px solid #d9dfe7;
    border-radius: 8px;
    padding: 6px;
}
QPlainTextEdit#console {
    background: #11161d;
    color: #d8e2ec;
    border: 1px solid #1f2a36;
    selection-background-color: #27496d;
}
QPlainTextEdit#summary { background: #fbfcfe; }

QLabel#hintLabel { color: #5b6a7d; }
QLabel#warnLabel {
    color: #8a5a00;
    border: 1px solid #f0d9a6;
    border-radius: 6px;
    padding: 2px 6px;
}
QLabel#warningLabel {
    color: #8a5a00;
    background: #fff6e0;
    border: 1px solid #f0d9a6;
    border-radius: 6px;
    padding: 6px 9px;
}
QLabel#errorLabel {
    color: #8c1d18;
    background: #fdeceb;
    border: 1px solid #f2c4c1;
    border-radius: 6px;
    padding: 6px 9px;
}
QLabel#sectionTitle {
    font-size: 15pt;
    font-weight: 700;
    color: #16222f;
}
QLabel#subTitle { color: #5b6a7d; }

QLabel#chip {
    border-radius: 10px;
    padding: 4px 12px;
    font-weight: 700;
    background: #e8ecf2;
    color: #4a586b;
    border: 1px solid #d5dce5;
}
QLabel#chip[state="connected"] {
    background: #e2f4ea;
    color: #17603a;
    border: 1px solid #b6e0c8;
}
QLabel#chip[state="connecting"] {
    background: #fff3d6;
    color: #7a5200;
    border: 1px solid #f0d9a6;
}
QLabel#chip[state="error"] {
    background: #fdeceb;
    color: #8c1d18;
    border: 1px solid #f2c4c1;
}

/* Activity bar: the VS Code-like vertical strip of page buttons. */
QFrame#activityBar {
    background: #22303f;
    border: none;
}
QPushButton#activityButton {
    border: none;
    background: transparent;
    color: #9fb0c4;
    font-size: 14pt;
    padding: 10px 0;
    border-radius: 0;
}
QPushButton#activityButton:hover { background: #2d3e52; color: #ffffff; }
QPushButton#activityButton:checked {
    background: #f2f4f7;
    color: #14639e;
    border-left: 3px solid #14639e;
}

/* Docks (inspector, log). */
QDockWidget {
    titlebar-close-icon: none;
    font-weight: 600;
    color: #3b4d63;
}
QDockWidget::title {
    background: #e9edf3;
    padding: 6px 10px;
    border-bottom: 1px solid #d9dfe7;
}

QSplitter::handle { background: #dfe5ec; }
QScrollArea { border: none; background: transparent; }
QCheckBox, QRadioButton { spacing: 8px; }
QStatusBar { background: #e9edf3; color: #3d4c5f; }
QStatusBar::item { border: none; }
QToolTip {
    background: #1e2a36;
    color: #ffffff;
    border: none;
    padding: 5px 7px;
}
"""

_DARK = """
QWidget {
    color: #d8e2ec;
    font-size: 10pt;
    background: #171d26;
}
QMainWindow, QDialog {
    background: #171d26;
}
QMenuBar {
    background: #171d26;
    border-bottom: 1px solid #263140;
}
QMenuBar::item { padding: 4px 10px; background: transparent; }
QMenuBar::item:selected { background: #24344a; border-radius: 4px; }
QMenu { background: #1d2530; border: 1px solid #2c3948; padding: 4px; }
QMenu::item { padding: 6px 22px; border-radius: 4px; }
QMenu::item:selected { background: #24344a; }

QGroupBox {
    background: #1d2530;
    border: 1px solid #2c3948;
    border-radius: 8px;
    margin-top: 16px;
    padding: 14px 12px 12px 12px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 5px;
    color: #9fb0c4;
}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background: #141a22;
    border: 1px solid #33415280;
    border-radius: 6px;
    padding: 6px 8px;
    min-height: 18px;
    selection-background-color: #27496d;
    selection-color: #ffffff;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
    border: 1px solid #4d9fd6;
}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
    background: #1a212b;
    color: #5d6b7d;
}
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView {
    background: #1d2530;
    border: 1px solid #2c3948;
    selection-background-color: #24344a;
    selection-color: #d8e2ec;
    padding: 4px;
}

QPushButton {
    background: #242e3c;
    border: 1px solid #33415280;
    border-radius: 6px;
    padding: 7px 16px;
    font-weight: 600;
    color: #d8e2ec;
    min-height: 18px;
}
QPushButton:hover { background: #2b3747; border-color: #46586e; }
QPushButton:pressed { background: #1f2833; }
QPushButton:disabled { color: #5d6b7d; background: #1a212b; border-color: #263140; }
QPushButton#primary {
    background: #1c6fae;
    border-color: #1c6fae;
    color: #ffffff;
}
QPushButton#primary:hover { background: #2583c9; border-color: #2583c9; }
QPushButton#primary:disabled { background: #234459; border-color: #234459; color: #7d93a8; }
QPushButton#danger { color: #ef9a94; border-color: #6e3b38; }
QPushButton#danger:hover { background: #3a2422; }
QPushButton#flat { border: none; background: transparent; color: #4d9fd6; }

QTabWidget::pane {
    border: 1px solid #2c3948;
    border-radius: 8px;
    background: #1d2530;
    top: -1px;
}
QTabBar::tab {
    background: transparent;
    padding: 9px 18px;
    margin-right: 3px;
    border-radius: 6px 6px 0 0;
    color: #8b9cb0;
    font-weight: 600;
}
QTabBar::tab:selected {
    background: #1d2530;
    color: #4d9fd6;
    border: 1px solid #2c3948;
    border-bottom-color: #1d2530;
}
QTabBar::tab:hover { color: #4d9fd6; }

QTreeWidget, QTableWidget, QTableView, QListWidget {
    background: #141a22;
    border: 1px solid #2c3948;
    border-radius: 8px;
    alternate-background-color: #1a212b;
    gridline-color: #232e3c;
    selection-background-color: #24344a;
    selection-color: #d8e2ec;
}
QTreeWidget::item, QListWidget::item, QTableView::item { padding: 4px 2px; }
QTreeWidget::item:selected, QListWidget::item:selected, QTableView::item:selected { border-radius: 4px; }
QHeaderView::section {
    background: #1a212b;
    border: none;
    border-bottom: 1px solid #2c3948;
    padding: 6px 8px;
    font-weight: 600;
    color: #9fb0c4;
}
QTableCornerButton::section { background: #1a212b; border: none; }

QProgressBar {
    border: 1px solid #2c3948;
    border-radius: 6px;
    background: #141a22;
    max-height: 14px;
    text-align: center;
    font-size: 8pt;
    color: #9fb0c4;
}
QProgressBar::chunk { background: #1c6fae; border-radius: 5px; }

QPlainTextEdit, QTextEdit {
    background: #141a22;
    border: 1px solid #2c3948;
    border-radius: 8px;
    padding: 6px;
    color: #d8e2ec;
}
QPlainTextEdit#console {
    background: #0d1117;
    color: #c9d5e1;
    border: 1px solid #1c2530;
    selection-background-color: #27496d;
}
QPlainTextEdit#summary { background: #1a212b; }

QLabel { background: transparent; }
QLabel#hintLabel { color: #8b9cb0; }
QLabel#warnLabel {
    color: #e6c07a;
    border: 1px solid #6e5a2e;
    border-radius: 6px;
    padding: 2px 6px;
}
QLabel#warningLabel {
    color: #e6c07a;
    background: #33290f;
    border: 1px solid #6e5a2e;
    border-radius: 6px;
    padding: 6px 9px;
}
QLabel#errorLabel {
    color: #ef9a94;
    background: #3a2422;
    border: 1px solid #6e3b38;
    border-radius: 6px;
    padding: 6px 9px;
}
QLabel#sectionTitle {
    font-size: 15pt;
    font-weight: 700;
    color: #eaf1f8;
}
QLabel#subTitle { color: #8b9cb0; }

QLabel#chip {
    border-radius: 10px;
    padding: 4px 12px;
    font-weight: 700;
    background: #242e3c;
    color: #9fb0c4;
    border: 1px solid #33415280;
}
QLabel#chip[state="connected"] {
    background: #14351f;
    color: #7fd6a2;
    border: 1px solid #2c5e3e;
}
QLabel#chip[state="connecting"] {
    background: #33290f;
    color: #e6c07a;
    border: 1px solid #6e5a2e;
}
QLabel#chip[state="error"] {
    background: #3a2422;
    color: #ef9a94;
    border: 1px solid #6e3b38;
}

QFrame#activityBar {
    background: #10151c;
    border: none;
}
QPushButton#activityButton {
    border: none;
    background: transparent;
    color: #7d8ea3;
    font-size: 14pt;
    padding: 10px 0;
    border-radius: 0;
}
QPushButton#activityButton:hover { background: #1a2330; color: #ffffff; }
QPushButton#activityButton:checked {
    background: #171d26;
    color: #4d9fd6;
    border-left: 3px solid #4d9fd6;
}

QDockWidget {
    titlebar-close-icon: none;
    font-weight: 600;
    color: #9fb0c4;
}
QDockWidget::title {
    background: #1a212b;
    padding: 6px 10px;
    border-bottom: 1px solid #2c3948;
}

QSplitter::handle { background: #232e3c; }
QScrollArea { border: none; background: transparent; }
QCheckBox, QRadioButton { spacing: 8px; background: transparent; }
QStatusBar { background: #10151c; color: #9fb0c4; }
QStatusBar::item { border: none; }
QToolTip {
    background: #0d1117;
    color: #ffffff;
    border: 1px solid #2c3948;
    padding: 5px 7px;
}
"""

STYLESHEETS = {THEME_LIGHT: _LIGHT, THEME_DARK: _DARK}


def _pick_family(candidates: list[str], fallback: str) -> str:
    available = set(QFontDatabase.families())
    for name in candidates:
        if name in available:
            return name
    return fallback


def _dark_palette() -> QPalette:
    palette = QPalette()
    background = QColor("#171d26")
    base = QColor("#141a22")
    text = QColor("#d8e2ec")
    disabled = QColor("#5d6b7d")
    palette.setColor(QPalette.Window, background)
    palette.setColor(QPalette.WindowText, text)
    palette.setColor(QPalette.Base, base)
    palette.setColor(QPalette.AlternateBase, QColor("#1a212b"))
    palette.setColor(QPalette.Text, text)
    palette.setColor(QPalette.Button, QColor("#242e3c"))
    palette.setColor(QPalette.ButtonText, text)
    palette.setColor(QPalette.BrightText, "#ffffff")
    palette.setColor(QPalette.ToolTipBase, QColor("#0d1117"))
    palette.setColor(QPalette.ToolTipText, "#ffffff")
    palette.setColor(QPalette.Highlight, QColor("#24344a"))
    palette.setColor(QPalette.HighlightedText, text)
    palette.setColor(QPalette.Link, QColor(ACCENT_DARK))
    palette.setColor(QPalette.PlaceholderText, disabled)
    for group in (QPalette.Disabled,):
        palette.setColor(group, QPalette.WindowText, disabled)
        palette.setColor(group, QPalette.Text, disabled)
        palette.setColor(group, QPalette.ButtonText, disabled)
    return palette


def resolve_mode(mode: str) -> str:
    """Map the persisted setting to a concrete stylesheet mode.

    ``system`` keeps the platform palette and uses the light stylesheet as the
    base; the dark stylesheet is only applied when the operator chose dark.
    """
    return THEME_DARK if mode == THEME_DARK else THEME_LIGHT


def apply_theme(app: QApplication, mode: str = THEME_LIGHT) -> None:
    """Apply one of the three appearance modes. Safe to call again on a change."""
    app.setStyle("Fusion")
    family = _pick_family(
        ["Inter", "Segoe UI Variable Text", "Segoe UI", "Noto Sans", "DejaVu Sans"],
        "Sans Serif",
    )
    font = QFont(family)
    font.setPointSize(10)
    app.setFont(font)

    if mode == THEME_DARK:
        app.setPalette(_dark_palette())
        app.setStyleSheet(STYLESHEETS[THEME_DARK])
    elif mode == THEME_SYSTEM:
        app.setPalette(app.style().standardPalette())
        app.setStyleSheet(STYLESHEETS[THEME_LIGHT])
    else:
        palette = QPalette()
        palette.setColor(QPalette.Window, QColor("#f2f4f7"))
        app.setPalette(palette)
        app.setStyleSheet(STYLESHEETS[THEME_LIGHT])


def mono_font(point_size: int = 9) -> QFont:
    family = _pick_family(
        ["JetBrains Mono", "Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Liberation Mono"],
        "Monospace",
    )
    font = QFont(family)
    font.setStyleHint(QFont.Monospace)
    font.setPointSize(point_size)
    return font


def set_chip_state(label: QLabel, state: str) -> None:
    """Repolish a chip label after changing its ``state`` dynamic property."""
    label.setProperty("state", state)
    style = label.style()
    style.unpolish(label)
    style.polish(label)
    label.update()
