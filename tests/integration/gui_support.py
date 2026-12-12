"""Helpers shared by the headless GUI integration tests."""

from __future__ import annotations

import contextlib
import socket
import subprocess
import sys
import time


def free_port() -> int:
    """Reserve a loopback port for one demo server."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def wait_for_port(port: int, timeout: float = 120.0) -> None:
    """Wait until the demo server accepts connections on ``port``."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket() as probe:
            probe.settimeout(0.5)
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.25)
    raise AssertionError(f"demo server did not start on port {port}")


def start_demo_server(port: int, *extra_args: str) -> subprocess.Popen:
    """Start the packaged demo server as a separate process.

    The GUI's asyncio worker owns its own event loop, so the server must not
    run in-process with the test's loop.
    """
    return subprocess.Popen(
        [sys.executable, "-m", "opcua_workbench.demo.demo_server", "--port", str(port), *extra_args],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def stop_demo_server(process: subprocess.Popen) -> None:
    """Terminate a demo server process, escalating to kill if it does not exit."""
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:  # pragma: no cover - defensive
        process.kill()
        process.wait(timeout=10)


def pump(qapp, predicate, timeout: float = 45.0, message: str = "condition") -> None:
    """Process Qt events until ``predicate()`` is true or the timeout expires."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if predicate():
            return
        time.sleep(0.03)
    raise AssertionError(f"timed out waiting for {message}")


def connect_window(window, port: int, qapp, timeout: float = 45.0) -> None:
    """Drive the Connection page to ``Connected`` and wait for the GUI to reflect it."""
    wait_for_port(port)
    window.connection_page.url_edit.setText(f"opc.tcp://127.0.0.1:{port}")
    window.connection_page._on_connect()
    pump(
        qapp,
        lambda: window.connection_page.chip.text().startswith("Connected"),
        timeout=timeout,
        message=f"connection to port {port} (status: {window.connection_page.status_label.text()})",
    )


def make_window(qapp, tmp_path):
    """Build a MainWindow over a fresh runner, trust store and session context."""
    from opcua_workbench.config import AppSettings, TrustStore
    from opcua_workbench.gui.async_runner import AsyncRunner
    from opcua_workbench.gui.main_window import MainWindow
    from opcua_workbench.session import open_session_context

    runner = AsyncRunner()
    runner.start()
    trust_store = TrustStore(tmp_path / "trust.json")
    context = open_session_context(trust_store)
    window = MainWindow(runner, context.service, AppSettings.load(), trust_store=trust_store)
    window._wb_runner = runner  # owned by the test for teardown
    window._wb_context = context
    return window


def close_window(window) -> None:
    """Shut a window down in the same order ``gui.app.main`` uses.

    Every recorder is flushed after the window's UI work stopped and before the
    worker loop dies, then every session the window opened (``add_session``
    included) is released inside the worker loop, not just the one the test
    passed in.
    """
    window.shutdown()
    runner = window._wb_runner
    try:
        for recorder in window.recordings:
            with contextlib.suppress(Exception):  # best effort on teardown
                recorder.close(timeout=5.0, reason="shutdown")
        for service in list(window.services):
            with contextlib.suppress(Exception):  # best effort on teardown
                runner.run_until_complete(service.shutdown, timeout=6.0)
    finally:
        runner.stop()
