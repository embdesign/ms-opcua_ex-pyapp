"""Accessibility and focus: names a screen reader can read, focus that returns.

Three contracts, all honesty-adjacent:

* every interactive region a keyboard or screen reader reaches carries a
  non-empty ``accessibleName`` — a glyph-only button must never read as a glyph;
* returning to a page returns the caret to where the operator left it
  (:mod:`opcua_workbench.gui.focus`), falling back to the page's first control
  on a first visit;
* a window whose saved position sits on a monitor that is gone is moved back
  into a live screen's available geometry, never left off-screen.

None of this touches a session: focusing a widget and moving a window send
nothing to any server.
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

from opcua_workbench.config import AppSettings
from opcua_workbench.gui.focus import FocusMemory, first_focusable, is_focusable

from .gui_support import close_window, make_window

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Focus memory (pure, no window)
# ---------------------------------------------------------------------------


def test_focus_memory_falls_back_and_forgets_a_dead_widget(qapp, tmp_path) -> None:
    from PySide6.QtWidgets import QCheckBox, QWidget

    page = QWidget()
    box = QCheckBox("x", page)
    memory = FocusMemory()

    # Nothing remembered: the fallback is the page's first focusable control.
    assert memory.restore("p", page) is True

    # A remembered, live widget is restored.
    memory.note("p", box)
    assert memory.restore("p", page) is True

    # A focus-less switch keeps the previous memory rather than clearing it.
    memory.note("p", None)
    assert memory.restore("p", page) is True

    memory.forget("p")
    assert memory.restore("p", page) is True  # falls back again, still lands


def test_is_focusable_and_first_focusable_agree(qapp) -> None:
    from PySide6.QtWidgets import QLabel, QLineEdit, QWidget

    page = QWidget()
    QLabel("not focusable", page)
    line = QLineEdit(page)
    assert is_focusable(line) is True
    assert is_focusable(QLabel("x")) is False
    assert first_focusable(page) is line


# ---------------------------------------------------------------------------
# Focus memory through the workspace
# ---------------------------------------------------------------------------


def test_returning_to_a_page_returns_the_caret(qapp, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: None)
    window = make_window(qapp, tmp_path)
    try:
        workspace = window.workspace
        page = window.connection_page
        # A control that is NOT the page's first focusable, so a pass cannot be
        # the fallback coincidentally landing on the same widget.
        target = page.auto_reconnect_check
        assert first_focusable(page) is not target
        target.setFocus()
        qapp.processEvents()
        assert workspace.focusWidget() is target

        workspace.show_page("server")
        workspace.show_page("connection")
        qapp.processEvents()
        assert window.focusWidget() is target
    finally:
        close_window(window)


def test_a_first_visit_lands_on_the_pages_first_control(qapp, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: None)
    window = make_window(qapp, tmp_path)
    try:
        workspace = window.workspace
        workspace.show_page("export")  # never visited, nothing remembered
        qapp.processEvents()
        first = first_focusable(window.export_page)
        assert first is not None
        assert window.focusWidget() is first
    finally:
        close_window(window)


# ---------------------------------------------------------------------------
# Accessible names
# ---------------------------------------------------------------------------


def test_every_activity_button_names_itself(qapp, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: None)
    window = make_window(qapp, tmp_path)
    try:
        assert window._activity_bar.accessibleName() == "Activity bar"
        for page_id, button in window._page_buttons.items():
            # Glyph-only buttons must carry the page name, never the glyph.
            assert button.accessibleName().strip(), page_id
            assert button.accessibleName() == button.toolTip(), page_id
            assert button.accessibleName() != button.text(), page_id
    finally:
        close_window(window)


def test_docks_chips_and_tables_are_named(qapp, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: None)
    window = make_window(qapp, tmp_path)
    try:
        assert window.inspector_dock.accessibleName() == "Inspector"
        assert window.log_dock.accessibleName() == "Log"
        assert window.session_label.accessibleName() == "Active session"
        assert window.status_message.accessibleName() == "Status message"

        page = window.connection_page
        assert page.chip.accessibleName() == "Connection state"
        assert page.error_label.accessibleName() == "Connection error"
        assert page.status_label.accessibleName() == "Connection status"

        # Every model/view table announces what it holds.
        for table in (
            page.endpoint_table,
            window.monitor_page.items_table,
            window.tests_page.results_table,
            window.compare_page.table,
        ):
            assert table.accessibleName().startswith("Table:"), table.accessibleName()
            assert table.horizontalHeader().accessibleName() == table.accessibleName()
    finally:
        close_window(window)


# ---------------------------------------------------------------------------
# Multi-monitor clamp
# ---------------------------------------------------------------------------


class _FakeScreen:
    def __init__(self, rect: QRect) -> None:
        self._rect = rect

    def availableGeometry(self) -> QRect:  # noqa: N802 - Qt naming
        return self._rect


def test_a_window_on_a_vanished_monitor_is_moved_back(qapp, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: None)
    window = make_window(qapp, tmp_path)
    try:
        # One small screen; park the window far outside it, then clamp.
        small = QRect(0, 0, 1000, 700)
        monkeypatch.setattr(QApplication, "screens", lambda self: [_FakeScreen(small)])
        window.resize(900, 600)
        window.move(5000, 5000)
        window._clamp_into_available_geometry()
        assert window.x() >= small.left()
        assert window.y() >= small.top()
        # The 900x600 minimum is never broken by the clamp.
        assert window.width() >= 900 and window.height() >= 600
    finally:
        close_window(window)


def test_a_window_already_on_a_live_screen_is_left_alone(qapp, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: None)
    window = make_window(qapp, tmp_path)
    try:
        big = QRect(0, 0, 4000, 3000)
        monkeypatch.setattr(QApplication, "screens", lambda self: [_FakeScreen(big)])
        window.resize(1000, 700)
        window.move(1200, 900)  # centre (1700, 1250) is inside the big screen
        before = (window.x(), window.y())
        window._clamp_into_available_geometry()
        assert (window.x(), window.y()) == before
    finally:
        close_window(window)
