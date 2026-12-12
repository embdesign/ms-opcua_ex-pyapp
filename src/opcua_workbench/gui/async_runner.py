"""Safe asyncio ↔ Qt integration.

One asyncio loop runs in a dedicated thread. Every OPC UA call happens there; the
GUI thread only receives results through queued Qt signals. Cancellation is
scheduled on the loop thread with ``call_soon_threadsafe`` — an asyncio object is
never touched from the GUI thread.

Coroutines are submitted as *factories* (zero-argument callables) so that a
coroutine object can never be created and then dropped un-awaited when scheduling
fails.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import itertools
import logging
import threading
from collections.abc import Awaitable, Callable
from typing import Any

from PySide6.QtCore import QObject, Signal

_logger = logging.getLogger(__name__)

Callback = Callable[[Any], None]
ErrorCallback = Callable[[str], None]


class TaskHandle:
    """Handle for one submitted task."""

    __slots__ = ("_runner", "key")

    def __init__(self, runner: AsyncRunner, key: str) -> None:
        self._runner = runner
        self.key = key

    def cancel(self) -> None:
        self._runner.cancel(self.key)

    @property
    def is_active(self) -> bool:
        return self._runner.is_active(self.key)

    def progress_callback(self) -> Callback:
        return self._runner.progress_callback(self.key)


class AsyncRunner(QObject):
    """Runs one asyncio loop in a worker thread and marshals results to Qt."""

    #: key, result
    done = Signal(str, object)
    #: key, explained error text
    failed = Signal(str, str)
    #: key
    cancelled = Signal(str)
    #: key, payload
    progress = Signal(str, object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._callbacks: dict[str, tuple[Callback | None, ErrorCallback | None, Callback | None]] = {}
        self._listeners: dict[str, Callback] = {}
        #: Submitted but not yet started on the loop thread.
        self._pending: set[str] = set()
        #: Keys cancelled while still pending; the starter must not create them.
        self._cancelled_before_start: set[str] = set()
        self._lock = threading.Lock()
        self._keys = itertools.count(1)

        self.done.connect(self._dispatch_done)
        self.failed.connect(self._dispatch_failed)
        self.cancelled.connect(self._dispatch_cancelled)
        self.progress.connect(self._dispatch_progress)

    # -- lifecycle --------------------------------------------------------
    def start(self, timeout: float = 5.0) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._thread_main, name="opcua-asyncio", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise RuntimeError("The asyncio worker thread did not start in time.")

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()
            self._loop = None

    def stop(self, timeout: float = 8.0) -> None:
        loop = self._loop
        if loop is None:
            return

        def _cancel_all() -> None:
            for task in list(self._tasks.values()):
                task.cancel()

        try:
            loop.call_soon_threadsafe(_cancel_all)
            loop.call_soon_threadsafe(loop.stop)
        except RuntimeError:  # pragma: no cover - loop already closed
            pass
        self._listeners.clear()
        with self._lock:
            self._callbacks.clear()
            self._pending.clear()
            self._cancelled_before_start.clear()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    # -- submission -------------------------------------------------------
    def new_key(self) -> str:
        return f"task-{next(self._keys)}"

    def submit(
        self,
        coro: Awaitable[Any] | Callable[[], Awaitable[Any]],
        *,
        key: str | None = None,
        on_done: Callback | None = None,
        on_error: ErrorCallback | None = None,
        on_progress: Callback | None = None,
    ) -> TaskHandle:
        """Schedule a coroutine (or a factory) on the worker loop."""
        loop = self._loop
        if loop is None or not loop.is_running():
            raise RuntimeError("The asyncio worker loop is not running.")
        task_key = key or self.new_key()
        factory: Callable[[], Awaitable[Any]] = (
            coro if callable(coro) else functools.partial(_fixed, coro)
        )
        with self._lock:
            self._callbacks[task_key] = (on_done, on_error, on_progress)
            self._pending.add(task_key)
        loop.call_soon_threadsafe(self._start, task_key, factory)
        return TaskHandle(self, task_key)

    def submit_call(
        self,
        function: Callable[..., Any],
        *args: Any,
        key: str | None = None,
        on_done: Callback | None = None,
        on_error: ErrorCallback | None = None,
        **kwargs: Any,
    ) -> TaskHandle:
        """Run a blocking callable on the loop's executor (file I/O, parsing)."""
        loop = self._loop
        if loop is None or not loop.is_running():
            raise RuntimeError("The asyncio worker loop is not running.")
        call = functools.partial(function, *args, **kwargs)

        async def runner() -> Any:
            return await loop.run_in_executor(None, call)

        return self.submit(runner, key=key, on_done=on_done, on_error=on_error)

    def _start(self, key: str, factory: Callable[[], Awaitable[Any]]) -> None:
        loop = self._loop
        if loop is None:
            return
        with self._lock:
            self._pending.discard(key)
            cancelled = key in self._cancelled_before_start
            if cancelled:
                self._cancelled_before_start.discard(key)
                self._callbacks.pop(key, None)
        if cancelled:
            self.cancelled.emit(key)
            return
        try:
            task = loop.create_task(self._run(key, factory))
        except Exception as exc:  # pragma: no cover - scheduling failure
            self.failed.emit(key, f"{type(exc).__name__}: {exc}")
            return
        with self._lock:
            self._tasks[key] = task

    async def _run(self, key: str, factory: Callable[[], Awaitable[Any]]) -> None:
        try:
            result = await factory()
        except asyncio.CancelledError:
            self.cancelled.emit(key)
            return
        except Exception as exc:
            _logger.debug("Task %s failed", key, exc_info=True)
            self.failed.emit(key, f"{type(exc).__name__}: {exc}")
        else:
            self.done.emit(key, result)
        finally:
            with self._lock:
                self._tasks.pop(key, None)

    # -- cancellation and observation -------------------------------------
    def cancel(self, key: str) -> None:
        loop = self._loop
        with self._lock:
            if key in self._pending:
                self._pending.discard(key)
                self._cancelled_before_start.add(key)
                return
            task = self._tasks.get(key)
        if loop is not None and task is not None and not task.done():
            loop.call_soon_threadsafe(task.cancel)

    def is_active(self, key: str) -> bool:
        with self._lock:
            return key in self._pending or key in self._tasks

    def progress_callback(self, key: str) -> Callback:
        def report(payload: Any) -> None:
            self.progress.emit(key, payload)

        return report

    def listen(self, key: str, slot: Callback) -> None:
        """Observe progress of a task that may outlive the submitting caller."""
        with self._lock:
            self._listeners[key] = slot

    def unlisten(self, key: str) -> None:
        with self._lock:
            self._listeners.pop(key, None)

    def run_until_complete(
        self, coro: Awaitable[Any] | Callable[[], Awaitable[Any]], timeout: float = 5.0
    ) -> Any:
        """Run one coroutine from the GUI thread; intended for orderly shutdown."""
        loop = self._loop
        if loop is None or not loop.is_running():
            raise RuntimeError("The asyncio worker loop is not running.")
        if not asyncio.iscoroutine(coro) and not callable(coro):
            raise TypeError("run_until_complete() expects a coroutine or a callable returning one")

        async def runner() -> Any:
            return await (coro() if callable(coro) else coro)

        return asyncio.run_coroutine_threadsafe(runner(), loop).result(timeout)

    # -- dispatch (GUI thread) --------------------------------------------
    def _claim(self, key: str) -> tuple[Callback | None, ErrorCallback | None, Callback | None]:
        with self._lock:
            return self._callbacks.pop(key, (None, None, None))

    def _dispatch_done(self, key: str, result: Any) -> None:
        on_done, _on_error, _on_progress = self._claim(key)
        if on_done is not None:
            on_done(result)

    def _dispatch_failed(self, key: str, message: str) -> None:
        _on_done, on_error, _on_progress = self._claim(key)
        if on_error is not None:
            on_error(message)

    def _dispatch_cancelled(self, key: str) -> None:
        # Dropping the callbacks keeps a cancelled task from leaking them; a page
        # that needs to react observes the ``cancelled`` signal itself.
        self._claim(key)

    def _dispatch_progress(self, key: str, payload: Any) -> None:
        with self._lock:
            listener = self._listeners.get(key)
            _on_done, _on_error, on_progress = self._callbacks.get(key, (None, None, None))
        if listener is not None:
            listener(payload)
        if on_progress is not None:
            on_progress(payload)


async def _fixed(coro: Awaitable[Any]) -> Any:
    return await coro


def await_with_time_limit(
    awaitable: Awaitable[Any], limit: float, *, on_timeout: Callable[[], BaseException]
) -> Awaitable[Any]:
    """Await with a caller budget; a timeout raised inside the call stays distinct."""

    async def runner() -> Any:
        task: asyncio.Task[Any] = asyncio.ensure_future(awaitable)
        done, _pending = await asyncio.wait({task}, timeout=float(limit))
        if not done:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
            raise on_timeout()
        return task.result()

    return runner()
