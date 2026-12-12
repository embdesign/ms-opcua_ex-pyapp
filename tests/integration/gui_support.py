"""Helpers shared by GUI integration tests."""

from __future__ import annotations

import socket
import subprocess
import sys
import time
from collections.abc import Callable

DEMO_MODULE = "opcua_workbench.demo.demo_server"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_port(port: int, timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.05)
    raise TimeoutError(f"127.0.0.1:{port} did not open within {timeout:.0f} s")


def start_demo_server_process(port: int, *args: str, no_updates: bool = True) -> subprocess.Popen[str]:
    """Start the demo server as a subprocess (the runner owns its own loop)."""
    command = [sys.executable, "-m", DEMO_MODULE, "--port", str(port)]
    if no_updates:
        command.append("--no-updates")
    command.extend(args)
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    wait_for_port(port)
    return process


def stop_demo_server_process(process: subprocess.Popen[str]) -> str:
    """Terminate and always reap the process; returns its output for diagnosis."""
    if process.poll() is None:
        process.terminate()
    try:
        output, _ = process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        output, _ = process.communicate(timeout=10)
    return output or ""


def pump_until(app, predicate: Callable[[], bool], timeout: float = 30.0) -> bool:
    """Process Qt events until ``predicate`` is true or the budget expires."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return predicate()
