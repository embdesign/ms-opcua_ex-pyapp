"""The asyncio bridge: cancellation and the blocking-call path."""

from __future__ import annotations

import asyncio
import threading

from opcua_workbench.gui.async_runner import AsyncRunner

from .gui_support import pump_until


def test_cancelling_a_task_emits_cancelled_and_releases_the_key(qapp) -> None:
    runner = AsyncRunner()
    runner.start()
    try:
        seen: list[str] = []
        runner.cancelled.connect(seen.append)

        async def slow() -> None:
            await asyncio.sleep(30)

        handle = runner.submit(slow, key="cancel-me")
        assert pump_until(qapp, lambda: runner.is_active("cancel-me"), 5)
        handle.cancel()
        assert pump_until(qapp, lambda: "cancel-me" in seen, 10)
        assert not runner.is_active("cancel-me")
    finally:
        runner.stop()


def test_submit_call_runs_blocking_work_and_delivers_the_result(qapp) -> None:
    runner = AsyncRunner()
    runner.start()
    try:
        gui_thread = threading.get_ident()
        workers: list[int] = []
        results: list[object] = []
        errors: list[str] = []

        def work() -> int:
            workers.append(threading.get_ident())
            return 6 * 7

        runner.submit_call(work, on_done=results.append, on_error=errors.append)
        assert pump_until(qapp, lambda: bool(results) or bool(errors), 10), errors
        assert errors == []
        assert results == [42]
        assert workers and workers[0] != gui_thread
    finally:
        runner.stop()


def test_a_failing_task_reports_its_error_without_killing_the_loop(qapp) -> None:
    runner = AsyncRunner()
    runner.start()
    try:
        errors: list[str] = []
        results: list[str] = []

        async def boom() -> None:
            raise RuntimeError("expected failure")

        async def fine() -> str:
            return "still alive"

        runner.submit(boom, key="boom", on_error=errors.append)
        runner.submit(fine, key="fine", on_done=results.append)
        assert pump_until(qapp, lambda: bool(errors) and bool(results), 10)
        assert "expected failure" in errors[0]
        assert results == ["still alive"]
    finally:
        runner.stop()
