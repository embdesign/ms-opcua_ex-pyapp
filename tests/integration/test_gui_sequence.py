"""Sequences page: load, dry run, the guard, confirmation and one real run."""

from __future__ import annotations

import json

from opcua_workbench.config import AppSettings, TrustStore
from opcua_workbench.gui.async_runner import AsyncRunner
from opcua_workbench.gui.pages import sequence_page
from opcua_workbench.gui.pages.sequence_page import SequencePage
from opcua_workbench.gui.pages.sessions_page import SessionsPage
from opcua_workbench.gui.session_manager import SessionManager
from opcua_workbench.gui.shell import WorkbenchWindow
from opcua_workbench.layouts import LayoutStore
from opcua_workbench.logging_setup import LogBus
from opcua_workbench.sequence_document import SEQUENCE_FORMAT

from .gui_support import (
    free_port,
    pump_until,
    start_demo_server_process,
    stop_demo_server_process,
)


def _document() -> dict:
    return {
        "format": SEQUENCE_FORMAT,
        "version": 1,
        "name": "demo setpoint",
        "description": "Write a level, bump it and expect the result.",
        "inputs": {"level": 12.5},
        "preconditions": [
            {
                "kind": "assert",
                "id": "setpoint-readable",
                "node_id": "ns=2;s=Setpoint",
                "expected": 10,
            }
        ],
        "steps": [
            {"kind": "write", "id": "set", "node_id": "ns=2;s=Setpoint", "value": "${level}"},
            {
                "kind": "expect",
                "id": "read-back",
                "node_id": "ns=2;s=Setpoint",
                "expected": "${level}",
                "tolerance": 0.05,
            },
            {
                "kind": "call",
                "id": "bump",
                "node_id": "ns=2;s=Line1",
                "method_node_id": "ns=2;s=AddToSetpoint",
                "arguments": ["1.5"],
            },
            {
                "kind": "expect",
                "id": "after-call",
                "node_id": "ns=2;s=Setpoint",
                "expected": "14.0",
                "tolerance": 0.001,
            },
        ],
    }


def _write_sequence(tmp_path, payload: dict | None = None):
    path = tmp_path / "sequence.json"
    path.write_text(json.dumps(payload if payload is not None else _document()), encoding="utf-8")
    return path


def test_dry_runs_work_with_the_guard_off_and_a_run_is_refused(qapp, tmp_path) -> None:
    runner = AsyncRunner()
    runner.start()
    manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "t.json"))
    rows: list[tuple[str, str, str]] = []

    class FakeTap:
        def note_audit(self, operation: str, outcome: str, detail: str = "") -> bool:
            rows.append((operation, outcome, detail))
            return True

    page = SequencePage(
        runner,
        manager,
        AppSettings(),
        tap_provider=lambda: FakeTap(),
    )
    try:
        page.path_edit.setText(str(_write_sequence(tmp_path)))
        assert page.load() is True
        assert pump_until(qapp, lambda: page.document is not None, 10), page.status_label.text()

        assert "dry run sends nothing" in page.plan_view.toPlainText()
        assert "write 12.5 to ns=2;s=Setpoint" in page.plan_view.toPlainText()
        assert page.master_enabled() is False
        assert page.run_button.isEnabled() is False

        # An operator override changes only the dry run; nothing is sent.
        page.input_edits["level"].setText("13")
        assert page.dry_run() is True
        assert "write 13 to ns=2;s=Setpoint" in page.plan_view.toPlainText()

        assert page.run() is False
        assert "guarded operations are off" in page.status_label.text().lower()
        assert rows and rows[0][0] == "guarded-operation" and rows[0][1] == "skipped"
    finally:
        page.shutdown()
        page.deleteLater()
        manager.shutdown()
        runner.stop()
        qapp.processEvents()


def test_a_foreign_document_is_refused_by_name_and_sends_nothing(qapp, tmp_path) -> None:
    runner = AsyncRunner()
    runner.start()
    manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "t.json"))
    page = SequencePage(runner, manager, AppSettings(guarded_operations_enabled=True))
    try:
        bad = tmp_path / "foreign.json"
        bad.write_text(json.dumps({"format": "something-else", "version": 1}), encoding="utf-8")
        page.path_edit.setText(str(bad))
        assert page.load() is True
        assert pump_until(
            qapp, lambda: "could not be loaded" in page.status_label.text(), 10
        ), page.status_label.text()
        assert page.document is None
        assert "not an opcua-workbench-sequence document" in page.status_label.text()
        assert page.run_button.isEnabled() is False
    finally:
        page.shutdown()
        page.deleteLater()
        manager.shutdown()
        runner.stop()
        qapp.processEvents()


def test_a_declined_run_sends_nothing_and_a_confirmed_run_reports_every_step(
    qapp, tmp_path, monkeypatch
) -> None:
    port = free_port()
    process = start_demo_server_process(port)
    runner = AsyncRunner()
    window = None
    manager = None
    try:
        runner.start()
        manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "t.json"))
        window = WorkbenchWindow(
            runner=runner,
            manager=manager,
            settings=AppSettings(guarded_operations_enabled=True),
            layouts=LayoutStore(tmp_path / "l.json"),
            log_bus=LogBus(),
        )
        sessions = window._open_activity("sessions")
        assert isinstance(sessions, SessionsPage)
        sessions.endpoint_edit.setText(f"opc.tcp://127.0.0.1:{port}")
        sessions.connect_button.click()
        assert pump_until(
            qapp, lambda: manager.active is not None and manager.active.is_connected, 60
        )

        page = window._open_activity("sequences")
        assert isinstance(page, SequencePage)
        assert page.run_button.isEnabled() is False, "nothing loaded yet"

        page.path_edit.setText(str(_write_sequence(tmp_path)))
        assert page.load() is True
        assert pump_until(qapp, lambda: page.document is not None, 10), page.status_label.text()
        assert "demo setpoint" in page.document_label.text()
        assert "write 12.5 to ns=2;s=Setpoint" in page.plan_view.toPlainText()
        assert page.run_button.isEnabled() is True

        monkeypatch.setattr(sequence_page, "ask_confirmation", lambda *args, **kwargs: False)
        assert page.run() is False
        assert "not confirmed" in page.status_label.text()
        context = manager.active
        assert context is not None
        details = runner.run_until_complete(
            context.service.read_node_details("ns=2;s=Setpoint")
        )
        assert float(details.value_text) == 10.0

        asked: list[str] = []
        monkeypatch.setattr(
            sequence_page,
            "ask_confirmation",
            lambda parent, title, text: (asked.append(text), True)[1],
        )
        assert page.run() is True
        assert pump_until(qapp, lambda: page.run_result is not None, 30), page.status_label.text()
        run = page.run_result
        assert run is not None and run.ok is True, page.status_label.text()
        assert asked and "cannot be undone" in asked[0]
        assert "demo setpoint" in asked[0]
        assert "PASSED  after-call" in page.result_view.toPlainText()
        assert "Setpoint is 14.0" in page.result_view.toPlainText()
        assert "passed" in page.result_view.toPlainText().lower()

        sessions.disconnect_button.click()
        assert pump_until(qapp, lambda: not manager.active.is_connected, 30)
    finally:
        if window is not None:
            window.shutdown()
        if manager is not None:
            manager.shutdown()
        runner.stop()
        if window is not None:
            window.close()
            window.deleteLater()
        qapp.processEvents()
        output = stop_demo_server_process(process)
        assert "Traceback" not in output, output


def test_a_cancelled_run_reports_what_it_did_not_do(qapp, tmp_path, monkeypatch) -> None:
    port = free_port()
    process = start_demo_server_process(port)
    runner = AsyncRunner()
    window = None
    manager = None
    try:
        runner.start()
        manager = SessionManager(runner=runner, trust_store=TrustStore(tmp_path / "t.json"))
        window = WorkbenchWindow(
            runner=runner,
            manager=manager,
            settings=AppSettings(guarded_operations_enabled=True),
            layouts=LayoutStore(tmp_path / "l.json"),
            log_bus=LogBus(),
        )
        sessions = window._open_activity("sessions")
        sessions.endpoint_edit.setText(f"opc.tcp://127.0.0.1:{port}")
        sessions.connect_button.click()
        assert pump_until(
            qapp, lambda: manager.active is not None and manager.active.is_connected, 60
        )

        page = window._open_activity("sequences")
        document = {
            "format": SEQUENCE_FORMAT,
            "version": 1,
            "name": "slow write",
            "steps": [
                {"kind": "delay", "id": "wait", "seconds": 5},
                {"kind": "write", "id": "set", "node_id": "ns=2;s=Setpoint", "value": "12.5"},
            ],
        }
        page.path_edit.setText(str(_write_sequence(tmp_path, document)))
        assert page.load() is True
        assert pump_until(qapp, lambda: page.document is not None, 10), page.status_label.text()
        monkeypatch.setattr(sequence_page, "ask_confirmation", lambda *args, **kwargs: True)
        assert page.run() is True
        assert pump_until(qapp, lambda: page.running, 5)
        assert page.cancel() is True
        assert pump_until(qapp, lambda: not page.running, 10), page.status_label.text()
        assert "cancelled" in page.status_label.text().lower()
        assert "did not roll back" in page.result_view.toPlainText()
        assert page.run_result is None

        context = manager.active
        assert context is not None
        details = runner.run_until_complete(
            context.service.read_node_details("ns=2;s=Setpoint")
        )
        assert float(details.value_text) == 10.0, "the step after the delay was never sent"

        sessions.disconnect_button.click()
        assert pump_until(qapp, lambda: not manager.active.is_connected, 30)
    finally:
        if window is not None:
            window.shutdown()
        if manager is not None:
            manager.shutdown()
        runner.stop()
        if window is not None:
            window.close()
            window.deleteLater()
        qapp.processEvents()
        output = stop_demo_server_process(process)
        assert "Traceback" not in output, output
