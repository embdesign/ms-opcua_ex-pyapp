"""Light and dark palettes.

Themes change colour only: no behaviour, layout or text depends on them. The
``system`` choice follows the OS colour scheme reported by ``QStyleHints`` and
falls back to dark when the platform states no preference.
"""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

from ..defaults import SYSTEM_THEME, THEMES

ACCENT = "#2f81f7"
DANGER = "#d9534f"
MUTED_DARK = "#8b949e"
MUTED_LIGHT = "#57606a"

_DARK = {
    "window": "#1e1f22",
    "base": "#26282c",
    "alternate": "#2c2f33",
    "text": "#e6e6e6",
    "muted": MUTED_DARK,
    "highlight": "#2f5d9e",
    "border": "#3a3d42",
}

_LIGHT = {
    "window": "#f4f5f7",
    "base": "#ffffff",
    "alternate": "#f0f1f3",
    "text": "#1f2328",
    "muted": MUTED_LIGHT,
    "highlight": "#bcd4f6",
    "border": "#d0d7de",
}


def palette_tokens(mode: str) -> dict[str, str]:
    return dict(_LIGHT if mode == "light" else _DARK)


def system_mode(app: QApplication) -> str:
    """The light/dark palette the platform asks for; dark when it says nothing."""
    scheme = app.styleHints().colorScheme()
    return "light" if str(scheme).lower().endswith("light") else "dark"


def resolve_mode(app: QApplication, mode: str) -> str:
    """The concrete palette for one setting value."""
    if mode == SYSTEM_THEME:
        return system_mode(app)
    return mode if mode in THEMES else "dark"


def apply_theme(app: QApplication, mode: str = "dark") -> str:
    """Apply a palette and return the concrete mode applied."""
    chosen = resolve_mode(app, mode)
    tokens = palette_tokens(chosen)

    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(tokens["window"]))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(tokens["text"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(tokens["base"]))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(tokens["alternate"]))
    palette.setColor(QPalette.ColorRole.Text, QColor(tokens["text"]))
    palette.setColor(QPalette.ColorRole.Button, QColor(tokens["window"]))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(tokens["text"]))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(tokens["highlight"]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(tokens["text"]))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(tokens["base"]))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(tokens["text"]))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(tokens["muted"]))
    app.setPalette(palette)
    app.setStyleSheet(
        f"QToolTip {{ color: {tokens['text']}; background: {tokens['base']}; border: 1px solid {tokens['border']}; }}"
        f"QStatusBar {{ color: {tokens['muted']}; }}"
        f"QLabel#mutedLabel {{ color: {tokens['muted']}; }}"
        f"QLabel#errorLabel {{ color: {DANGER}; }}"
        f"QLabel#accentLabel {{ color: {ACCENT}; }}"
        f"QToolBar {{ border: none; spacing: 2px; }}"
    )
    app.setProperty("workbench_theme", chosen)
    app.setProperty("workbench_theme_setting", mode)
    return chosen


def monospace_font() -> QFont:
    font = QFont("monospace")
    font.setStyleHint(QFont.StyleHint.Monospace)
    return font
