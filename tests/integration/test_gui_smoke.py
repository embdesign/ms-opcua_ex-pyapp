"""The window opens offscreen, switches pages, themes, docks and shuts down cleanly."""

from __future__ import annotations

import pytest

from .gui_support import (
    close_window,
    connect_window,
    free_port,
    make_window,
    pump,
    start_demo_server,
    stop_demo_server,
)

pytestmark = pytest.mark.integration


def test_window_opens_with_activity_bar_and_docks(qapp, tmp_path):
    window = make_window(qapp, tmp_path)
    try:
        window.show()
        assert window.windowTitle().startswith("OPC UA Workbench")
        assert window.current_page_id() == "connection"
        # One activity button per page, exclusive: the eleven session pages in
        # the on-site workflow order (connect, check the server, browse, observe,
        # events, history, write & call, verify, run sequences, report, record)
        # plus the window-level pages (all monitors, compare, logs, recordings). A
        # new page means updating this list.
        assert list(window._page_buttons) == [
            "connection",
            "server",
            "browser",
            "monitor",
            "events",
            "history",
            "write",
            "tests",
            "sequences",
            "export",
            "recording",
            "monitors",
            "compare",
            "logs",
            "recordings",
        ]
        assert window._page_buttons["connection"].isChecked()
        # Both docks exist and are attached.
        assert window.inspector_dock.isWidgetType()
        assert window.log_dock.isWidgetType()
        assert window.inspector_dock in window.findChildren(type(window.inspector_dock))
    finally:
        close_window(window)


def test_activity_bar_switches_pages(qapp, tmp_path):
    window = make_window(qapp, tmp_path)
    try:
        window._page_buttons["browser"].click()
        assert window.current_page_id() == "browser"
        assert window._page_buttons["browser"].isChecked()
        assert not window._page_buttons["connection"].isChecked()
        window._page_buttons["connection"].click()
        assert window.current_page_id() == "connection"
    finally:
        close_window(window)


def test_hiding_docks_never_touches_the_session(qapp, tmp_path):
    window = make_window(qapp, tmp_path)
    try:
        window.log_dock.hide()
        window.inspector_dock.hide()
        assert not window.log_dock.isVisible()
        assert not window._service.is_connected
        window.log_dock.show()
        window.inspector_dock.show()
    finally:
        close_window(window)


def test_theme_toggle_persists(qapp, tmp_path):
    window = make_window(qapp, tmp_path)
    try:
        window._apply_theme_mode("dark")
        assert window._settings.theme == "dark"
        window._apply_theme_mode("light")
        assert window._settings.theme == "light"
    finally:
        close_window(window)


def test_connect_browse_and_inspect_through_the_gui(qapp, tmp_path):
    """The Phase 1 acceptance path: connect, browse the tree, inspect a node."""
    port = None
    server = None
    window = make_window(qapp, tmp_path)
    try:
        port = free_port()
        server = start_demo_server(port)
        connect_window(window, port, qapp)
        assert window.session_label.text().startswith(f"opc.tcp://127.0.0.1:{port}")

        # The window switched to the browser page and auto-loaded the start node.
        assert window.current_page_id() == "browser"
        pump(
            qapp,
            lambda: window.browser_page.tree.topLevelItemCount() > 0,
            message="browser root",
        )
        root = window.browser_page.tree.topLevelItem(0)
        pump(
            qapp,
            lambda: root is not None and root.childCount() > 0,
            message="children of the start node",
        )
        names = [root.child(i).text(0) for i in range(root.childCount())]
        assert "Plant" in names

        # Expand Plant, then Line1 — each expansion triggers exactly one browse.
        def child_of(item, name):
            return next(
                (item.child(i) for i in range(item.childCount()) if item.child(i).text(0) == name),
                None,
            )

        plant = child_of(root, "Plant")
        window.browser_page.tree.expandItem(plant)
        pump(qapp, lambda: child_of(plant, "Line1") is not None, message="Line1 under Plant")
        line1 = child_of(plant, "Line1")
        window.browser_page.tree.expandItem(line1)
        pump(qapp, lambda: child_of(line1, "Temperature") is not None, message="Temperature under Line1")
        temperature = child_of(line1, "Temperature")

        # Selecting the temperature row feeds the inspector target…
        window.browser_page.tree.setCurrentItem(temperature, 0)
        window.inspector_dock.panel.node_edit.setText("ns=2;s=Temperature")

        # …and inspecting reads attributes and the value through the same service.
        window.inspector_dock.panel._on_inspect()
        pump(
            qapp,
            lambda: window.inspector_dock.panel.attribute_table.rowCount() > 0,
            message="inspector attributes",
        )
        attribute_names = [
            window.inspector_dock.panel.attribute_table.item(r, 0).text()
            for r in range(window.inspector_dock.panel.attribute_table.rowCount())
        ]
        assert "NodeId" in attribute_names

        window.inspector_dock.panel._on_read_value()
        pump(
            qapp,
            lambda: "status:" in window.inspector_dock.panel.value_view.toPlainText(),
            message="inspector value",
        )
        assert "Good" in window.inspector_dock.panel.value_view.toPlainText()

        # Disconnect returns the window to the idle state.
        window.connection_page._on_disconnect()
        pump(
            qapp,
            lambda: window.connection_page.chip.text() == "Disconnected",
            message="disconnect",
        )
    finally:
        if server is not None:
            stop_demo_server(server)
        close_window(window)
