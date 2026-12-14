"""The shared GUI/demo-server helpers report why a start-up failed."""

from __future__ import annotations

import subprocess
import sys
import time

import pytest

from .gui_support import free_port, wait_for_port


def _spawn(code: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-c", code],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def test_a_server_that_exited_is_reported_with_its_output_and_code() -> None:
    process = _spawn("import sys; sys.stderr.write('boom: bad module'); sys.exit(3)")
    try:
        started = time.monotonic()
        with pytest.raises(RuntimeError) as excinfo:
            wait_for_port(free_port(), timeout=60.0, process=process)
        elapsed = time.monotonic() - started
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=10)

    message = str(excinfo.value)
    assert "exited with code 3" in message
    assert "boom: bad module" in message
    # It must not wait out a 60 s budget for a process that is already gone.
    assert elapsed < 20.0


def test_a_slow_but_live_server_reports_a_timeout_not_a_crash() -> None:
    process = _spawn("import time; time.sleep(30)")
    try:
        with pytest.raises(TimeoutError) as excinfo:
            wait_for_port(free_port(), timeout=0.3, process=process)
        assert process.poll() is None, "the helper must not kill a live server"
    finally:
        process.kill()
        process.communicate(timeout=10)

    message = str(excinfo.value)
    assert "did not open within" in message
    assert "the host is slow rather than the server broken" in message
