"""Replay never contacts a server (Phase 4, Increment 4).

The product contract says replay and offline analysis must never construct a
client or reach a device. The unit tests prove the clock; this proves the
*isolation*, the way the contract is actually enforced:

* with every socket constructor and every ``asyncua`` import poisoned, a full
  replay (load → play → advance → seek → step → finished) still runs to
  completion — so replay touches neither the network nor the protocol layer;
* the replay reads exactly the rows a real store committed, proving it is a
  view of stored data and not a re-read of a live session.

The store that produced the file is closed before the replay starts, so the
only thing the replay can possibly read is the file on disk.
"""

from __future__ import annotations

import importlib.abc
import socket
from pathlib import Path

import pytest

from opcua_workbench.recording import RecordingStore, ReplayController, ValueSampleRow, open_recording

pytestmark = pytest.mark.integration


def _record(tmp_path: Path, rows: int) -> str:
    path = str(tmp_path / "replay.db")
    store = RecordingStore(path, session_name="S1", endpoint_url="opc.tcp://forbidden:4840", batch_size=20)
    store.start(name="shift-A")
    for i in range(rows):
        assert store.submit(
            ValueSampleRow(
                segment_id=0,
                sequence=i,
                node_id="ns=2;s=Tag",
                status="Good",
                value_text=str(i),
                value_json=str(i),
                received_utc=f"2026-01-01T00:00:{i // 60:02d}:{i % 60:02d}.000Z",
                variant_type="Double",
            )
        ) is True
    store.close()
    return path


class _ForbiddenFinder(importlib.abc.MetaPathFinder):
    """A finder that refuses to resolve any asyncua module."""

    def find_spec(self, fullname, path=None, target=None):  # type: ignore[no-untyped-def]
        if fullname == "asyncua" or fullname.startswith("asyncua."):
            raise ImportError(f"replay must not import {fullname!r}")
        return None


@pytest.fixture()
def no_device(monkeypatch: pytest.MonkeyPatch) -> None:
    """Poison every route to a device: sockets and the asyncua package."""
    # No socket may be created or used (constructor, connect, DNS, helper).
    for name in ("socket", "create_connection", "getaddrinfo"):
        monkeypatch.setattr(socket, name, _forbid(name))
    monkeypatch.setattr(socket.socket, "connect", _forbid("socket.connect"), raising=False)
    # No asyncua module may be imported, even lazily.
    import sys

    monkeypatch.setattr(sys, "meta_path", [_ForbiddenFinder(), *sys.meta_path])


def _forbid(name: str):
    def _blocked(*args: object, **kwargs: object) -> None:
        raise AssertionError(f"replay must not touch the network: {name} was called")

    return _blocked


def test_a_full_replay_runs_with_every_device_route_poisoned(tmp_path: Path, no_device: None) -> None:
    path = _record(tmp_path, rows=40)
    with open_recording(path) as catalog:
        segment_id = catalog.segments()[0].id
        controller = ReplayController(catalog, segment_id)
        assert controller.status().total == 40

        controller.play()
        emitted: list[int] = []
        for _ in range(200):  # 200 ticks of 50 ms — far past the end of the timeline
            emitted.extend(item.time_ms for item in controller.advance(50))
            if controller.finished():
                break
        assert controller.finished()
        assert len(emitted) == 40

        controller.seek(0)
        assert controller.status().emitted == 0
        first = controller.step()
        assert first is not None and first.index == 0


def test_replay_reads_exactly_the_committed_rows(tmp_path: Path, no_device: None) -> None:
    path = _record(tmp_path, rows=25)
    with open_recording(path) as catalog:
        segment_id = catalog.segments()[0].id
        controller = ReplayController(catalog, segment_id)
        timeline = controller.timeline()
        assert [item.row.sequence for item in timeline] == list(range(25))
        assert all(item.kind == "value" for item in timeline)
        assert all(item.row.node_id == "ns=2;s=Tag" for item in timeline)
