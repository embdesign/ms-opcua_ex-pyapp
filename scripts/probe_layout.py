"""Offscreen ergonomic probe: resize the window and report squashed widgets.

"Squashed" is measured, not guessed. A visible widget is reported when

* it is given less width or height than its ``minimumSizeHint`` (the layout is
  overriding what the widget says it needs), or
* a label/button is narrower than the text it must show and neither wraps nor
  elides (the operator sees a truncated word), or
* its ``sizeHint`` is far larger than the space it got while it neither
  expands nor scrolls (it renders cramped).

Run:

    QT_QPA_PLATFORM=offscreen uv run python scripts/probe_layout.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import (  # noqa: E402
    QAbstractButton,
    QAbstractScrollArea,
    QApplication,
    QComboBox,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QWidget,
)

from opcua_workbench.config import AppSettings, TrustStore  # noqa: E402
from opcua_workbench.gui.async_runner import AsyncRunner  # noqa: E402
from opcua_workbench.gui.main_window import MainWindow  # noqa: E402
from opcua_workbench.session import open_session_context  # noqa: E402

#: (label, width, height) sizes to probe, smallest first.
SIZES = [("minimum", 900, 600), ("narrow", 1024, 640), ("laptop", 1280, 800)]

#: Widgets that legitimately scroll or elide internally.
_SCROLLABLE = (QAbstractScrollArea, QComboBox, QLineEdit)


def _describe(widget: QWidget) -> str:
    name = widget.objectName() or ""
    kind = type(widget).__name__
    text = ""
    if isinstance(widget, QLabel):
        text = widget.text().replace("\n", " ")[:70]
    elif isinstance(widget, QAbstractButton):
        text = widget.text()[:70]
    elif isinstance(widget, QLineEdit):
        text = widget.placeholderText()[:70]
    trail: list[str] = []
    parent = widget.parentWidget()
    while parent is not None and len(trail) < 3:
        trail.append(parent.objectName() or type(parent).__name__)
        parent = parent.parentWidget()
    path = "<-".join(reversed(trail))
    return f"{kind}({name}) '{text}' in {path}"


def _walk(widget: QWidget):
    for child in widget.children():
        if isinstance(child, QWidget):
            yield child
            yield from _walk(child)


def _text_width(widget: QWidget) -> int:
    """The width the widget's own text needs, or 0 when it has none."""
    text = widget.text() if isinstance(widget, (QLabel, QAbstractButton)) else ""
    if not text.strip():
        return 0
    return widget.fontMetrics().horizontalAdvance(text)


def _is_clipped(widget: QWidget) -> bool:
    """A text widget too narrow to show its text, without wrap or elide."""
    if getattr(widget, "elides_text", False):
        # An ElidedLabel keeps its full text() but paints an elided copy with a
        # tooltip — honest, not clipped.
        return False
    if isinstance(widget, QLabel):
        if widget.wordWrap() or not widget.text().strip():
            return False
        return _text_width(widget) > widget.width() + 2
    if isinstance(widget, QAbstractButton) and not isinstance(widget, QComboBox):
        if not widget.text().strip():
            return False
        return _text_width(widget) > widget.width() + 2
    return False


def _visible(widget: QWidget) -> bool:
    if not widget.isVisible():
        return False
    parent = widget.parentWidget()
    while parent is not None:
        if not parent.isVisible():
            return False
        parent = parent.parentWidget()
    return True


def probe(window: MainWindow) -> list[str]:
    app = QApplication.instance()
    for _ in range(8):
        app.processEvents()
    regions = [region for region in (window.centralWidget(), window.statusBar()) if region]
    findings: list[str] = []
    seen: set[int] = set()
    for region in regions:
        for widget in _walk(region):
            if id(widget) in seen or not _visible(widget):
                continue
            seen.add(id(widget))
            available_w = widget.width()
            available_h = widget.height()
            if available_w <= 0 or available_h <= 0:
                continue
            minimum = widget.minimumSizeHint()
            hint = widget.sizeHint()
            scrolls = isinstance(widget, _SCROLLABLE)
            if _is_clipped(widget):
                findings.append(
                    f"CLIPPED text {available_w}px needs {_text_width(widget)}px :: "
                    f"{_describe(widget)}"
                )
                continue
            if available_w < minimum.width() - 1:
                findings.append(
                    f"UNDER-MIN W {available_w}<{minimum.width()} (hint {hint.width()}) :: "
                    f"{_describe(widget)}"
                )
                continue
            expands = widget.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Expanding
            # A wrapping label or an eliding label is *meant* to be narrower than
            # its single-line sizeHint (it reflows or truncates with a tooltip), so
            # the single-line hint says nothing about how it renders.
            reflows = getattr(widget, "elides_text", False) or (
                isinstance(widget, QLabel) and widget.wordWrap()
            )
            if not scrolls and not expands and not reflows and hint.width() > available_w + 24:
                findings.append(
                    f"CRAMPED W {available_w} vs hint {hint.width()} (min {minimum.width()}) :: "
                    f"{_describe(widget)}"
                )
            if available_h < minimum.height() - 1 and not scrolls:
                findings.append(
                    f"UNDER-MIN H {available_h}<{minimum.height()} (hint {hint.height()}) :: "
                    f"{_describe(widget)}"
                )
    return findings


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    tmp = Path(tempfile.mkdtemp())
    runner = AsyncRunner()
    runner.start()
    settings = AppSettings.load(tmp / "settings.json")
    trust = TrustStore(tmp / "trust.json")
    context = open_session_context(trust)
    window = MainWindow(runner, context.service, settings, trust, parent=None)
    window.add_session()
    window.show()
    app.processEvents()

    report: dict[str, list[str]] = {}
    for label, width, height in SIZES:
        window.resize(width, height)
        app.processEvents()
        for page_id in list(window._page_buttons):
            window._show_page(page_id)
            findings = probe(window)
            if findings:
                report[f"{label} {width}x{height} :: {page_id}"] = findings
    window.shutdown()
    runner.stop()

    total = sum(len(v) for v in report.values())
    for key, findings in report.items():
        print(f"\n=== {key} ({len(findings)}) ===")
        for line in findings[:60]:
            print("   ", line)
    print(f"\nTOTAL findings: {total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
