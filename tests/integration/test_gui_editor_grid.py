"""The editor grid: split editors, side-by-side sessions, and the merged view.

The central area is an :class:`EditorGridController`: splitter panes of tabbed
session editors. These tests pin what the grid promises and what it must never
do — it arranges, it never connects or disconnects. Closing a tab closes exactly
one session; splitting moves a widget and leaves its client alone; two sessions
side by side still aggregate in the window-level **All monitors** page.
"""

from __future__ import annotations

import time

from opcua_workbench.layouts import PaneState

from .gui_support import (
    close_window,
    connect_window,
    free_port,
    make_window,
    pump,
    start_demo_server,
    stop_demo_server,
)


def _titles(grid) -> list[str]:
    return [
        group.tab_bar.tabText(index)
        for group in grid.groups
        for index in range(group.tab_bar.count())
    ]


# ---------------------------------------------------------------------------
# Arrangement
# ---------------------------------------------------------------------------


def test_the_window_starts_with_one_pane_and_one_editor(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        grid = window.editor_grid
        assert grid.group_count() == 1
        assert grid.editors() == [window.workspaces[0]]
        assert grid.current_editor() is window.workspaces[0]
        assert grid.is_horizontal()
        # The grid is the central page the window shows by default.
        assert window.stack.currentWidget() is grid
        assert window.current_page_id() == "connection"
    finally:
        close_window(window)


def test_each_session_is_a_tab_of_the_active_pane(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        grid = window.editor_grid
        first = window.workspaces[0]
        second = window.add_session()
        third = window.add_session()

        assert grid.group_count() == 1
        assert grid.groups[0].editors() == [first, second, third]
        assert _titles(grid) == [first.title, second.title, third.title]
        assert grid.current_editor() is third  # the newest session is active
        assert window.active_workspace is third
    finally:
        close_window(window)


def test_splitting_moves_the_active_editor_into_a_second_pane(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        grid = window.editor_grid
        first = window.workspaces[0]
        second = window.add_session()

        window._split_active_editor()
        assert grid.group_count() == 2
        assert grid.groups[0].editors() == [first]
        assert grid.groups[1].editors() == [second]
        assert grid.current_editor() is second
        # The tab keeps its label across the move (the label is read before the
        # editor leaves its old pane).
        assert grid.groups[1].tab_bar.tabText(0) == second.title
        assert window.active_workspace is second
    finally:
        close_window(window)


def test_splitting_a_solo_editor_is_refused_and_says_so(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        grid = window.editor_grid
        window._split_active_editor()
        assert grid.group_count() == 1
        assert "Nothing to split" in window.status_message.text()

        # With two panes each holding one editor, splitting still has nothing to do.
        window.add_session()
        window._split_active_editor()
        assert grid.group_count() == 2
        window._split_active_editor()
        assert grid.group_count() == 2
        assert "Nothing to split" in window.status_message.text()
    finally:
        close_window(window)


def test_orientation_toggle_flips_the_panes(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        grid = window.editor_grid
        window.add_session()
        window._split_active_editor()

        assert grid.is_horizontal()
        window._toggle_split_orientation()
        assert not grid.is_horizontal()
        assert "above each other" in window.status_message.text()
        window._toggle_split_orientation()
        assert grid.is_horizontal()
        assert "side by side" in window.status_message.text()
    finally:
        close_window(window)


def test_focusing_next_pane_cycles_and_the_window_follows(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        grid = window.editor_grid
        first = window.workspaces[0]
        second = window.add_session()
        window._split_active_editor()
        assert grid.current_editor() is second

        # One pane only: the command reports it instead of pretending to cycle.
        window._focus_next_pane()
        assert "only one pane" not in window.status_message.text()  # two panes exist
        assert grid.current_editor() is first

        window._focus_next_pane()
        assert grid.current_editor() is second
        assert window.active_workspace is second
        # The Inspector follows the pane the operator focused.
        assert window.inspector_dock.panel._service is second.service

        window.close_session(second)
        window._focus_next_pane()
        assert "only one pane" in window.status_message.text()
    finally:
        close_window(window)


def test_clicking_a_tab_makes_its_editor_the_active_session(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        grid = window.editor_grid
        first = window.workspaces[0]
        second = window.add_session()
        assert window.active_workspace is second

        grid.groups[0].tab_bar.setCurrentIndex(0)
        assert grid.current_editor() is first
        assert window.active_workspace is first
        assert window.inspector_dock.panel._service is first.service
    finally:
        close_window(window)


# ---------------------------------------------------------------------------
# Closing
# ---------------------------------------------------------------------------


def test_closing_a_tab_closes_only_that_session(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        grid = window.editor_grid
        first = window.workspaces[0]
        second = window.add_session()
        second_service = second.service

        # The tab's close button is the operator's path; it is forwarded by the grid.
        grid.groups[0].tab_bar.setCurrentIndex(1)
        grid.groups[0]._on_close_requested(1)

        assert window.workspaces == [first]
        assert second_service not in window.services
        assert grid.editors() == [first]
        assert grid.group_count() == 1  # the emptied pane was dropped
        assert window.active_workspace is first
    finally:
        close_window(window)


def test_closing_the_last_editor_reopens_a_session(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        grid = window.editor_grid
        first = window.workspaces[0]

        grid.groups[0]._on_close_requested(0)

        assert len(window.workspaces) == 1
        replacement = window.workspaces[0]
        assert replacement is not first
        assert grid.editors() == [replacement]
        assert grid.group_count() == 1
        assert window.active_workspace is replacement
    finally:
        close_window(window)


def test_the_close_editor_command_closes_the_active_editor(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        first = window.workspaces[0]
        second = window.add_session()

        window.close_editor_action.trigger()

        assert window.workspaces == [first]
        assert second.service not in window.services
    finally:
        close_window(window)


# ---------------------------------------------------------------------------
# Pane state in named layouts
# ---------------------------------------------------------------------------


def test_a_saved_layout_carries_the_pane_arrangement(qapp, tmp_path, monkeypatch) -> None:
    from PySide6.QtWidgets import QInputDialog

    window = make_window(qapp, tmp_path)
    try:
        grid = window.editor_grid
        window.add_session()
        window._split_active_editor()
        window._toggle_split_orientation()  # vertical
        assert grid.group_count() == 2
        window.show()
        qapp.processEvents()

        monkeypatch.setattr(
            QInputDialog, "getText", staticmethod(lambda *a, **k: ("Side by side", True))
        )
        window._save_layout_as()

        layout = window.layout_store.get("Side by side")
        assert layout is not None
        assert layout.panes is not None
        assert layout.panes.orientation == "vertical"
        assert len(layout.panes.sizes) == 2
    finally:
        close_window(window)


def test_applying_a_layout_restores_the_orientation(qapp, tmp_path) -> None:
    window = make_window(qapp, tmp_path)
    try:
        grid = window.editor_grid
        window.add_session()
        window._split_active_editor()

        layout = window.layout_store.get("Default")
        assert layout is not None
        layout.panes = PaneState(orientation="vertical", sizes=[400, 400])
        window.layout_store.put(layout)
        window.layout_store.save()

        window._apply_layout("Default")
        assert not grid.is_horizontal()
        assert "pane arrangement was restored" in window.status_message.text()

        # A layout saved with three panes cannot resize a two-pane grid: the
        # orientation still applies and the mismatch is said out loud.
        layout.panes = PaneState(orientation="horizontal", sizes=[300, 300, 300])
        window.layout_store.put(layout)
        window.layout_store.save()
        window._apply_layout("Default")
        assert grid.is_horizontal()
        assert "pane sizes were skipped" in window.status_message.text()
    finally:
        close_window(window)


# ---------------------------------------------------------------------------
# Two sessions side by side, aggregated
# ---------------------------------------------------------------------------


def test_two_side_by_side_sessions_aggregate_in_all_monitors(qapp, tmp_path) -> None:
    """The plan's acceptance test: split editors, two subscriptions, one merged view."""
    port_a = free_port()
    port_b = free_port()
    server_a = start_demo_server(port_a)
    server_b = start_demo_server(port_b)
    window = make_window(qapp, tmp_path)
    try:
        first = window.workspaces[0]
        connect_window(window, port_a, qapp)
        assert first.service.is_connected

        second = window.add_session()
        second.connection_page.url_edit.setText(f"opc.tcp://127.0.0.1:{port_b}")
        second.connection_page._on_connect()
        pump(
            qapp,
            lambda: second.connection_page.chip.text().startswith("Connected"),
            message=f"connection to port {port_b}",
        )
        assert second.service.is_connected

        # Each session monitors its own server, from its own page.
        for workspace, node_id in ((first, "ns=2;s=Temperature"), (second, "ns=2;s=Temperature")):
            workspace.monitor_page.node_edit.setText(node_id)
            assert workspace.monitor_page.add_node(node_id)
            workspace.monitor_page.publishing_spin.setValue(200)
            workspace.monitor_page.sampling_spin.setValue(100)
            workspace.monitor_page._on_start()

        # Split so the two sessions really are side by side.
        window._split_active_editor()
        assert window.editor_grid.group_count() == 2

        unified = window.unified_monitor_page
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            qapp.processEvents()
            sessions_with_rows = {
                key
                for (key, _node) in unified._items
                if unified._items[(key, _node)]["count"] > 0
            }
            if {first, second} <= sessions_with_rows:
                break
            time.sleep(0.03)

        keys = {key for (key, _node) in unified._items}
        assert keys == {first, second}, unified.status_label.text()
        for workspace in (first, second):
            assert unified._items[(workspace, "ns=2;s=Temperature")]["count"] >= 1
        # Both sessions appear in the merged log, labelled with their own title.
        logged = {
            unified.notifications_table.item(row, 1).text()
            for row in range(unified.notifications_table.rowCount())
            if unified.notifications_table.item(row, 1) is not None
        }
        assert logged == {first.title, second.title}

        # Splitting never disturbed either subscription.
        assert first.monitor_page.is_running
        assert second.monitor_page.is_running

        # Closing one pane drops only that session's rows from the merged view.
        window.close_session(second)
        assert {key for (key, _node) in unified._items} == {first}
    finally:
        close_window(window)
        stop_demo_server(server_a)
        stop_demo_server(server_b)
