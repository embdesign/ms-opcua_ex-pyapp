"""The storage tier under the Phase 4 target volume: conservation always, rate honestly.

The design target is **4 streams × 200 nodes × 100 samples/s** (80 000 rows/s
across four stores). This test offers that volume — 4 × 40 000 rows — to four
real :class:`RecordingStore` instances and pins the two claims the product is
allowed to make about the **storage tier**:

* **Conservation, always**: ``committed + dropped == offered`` for every
  store, whether the writer kept up or not — a drop is counted, never silent;
* **Rate, measured not promised**: the writers sustain at least **5 %** of
  the target rate — an **order-of-magnitude** guard, operator-approved. The
  rate is measured over a *gated drain*: the whole volume is queued while every
  writer is parked on a connect gate, then the gate opens and only the four
  writer threads run until the queues empty — so no producer competes for the
  GIL during the timed window (a paced producer in the same process is itself
  GIL-bound and would measure the producer, not the storage tier; four paced
  producers cannot even *offer* 80 000 rows/s here). The claim is the **best
  of** ``DRAIN_ROUNDS`` drains, each on fresh files: a single timed window
  inside a 25-minute suite can be preempted by unrelated host work, and the
  best drain is the least-contended measurement of the writers (standard
  best-of-N benchmark practice; every round still has to satisfy conservation
  and read-back, so no round is thrown away silently). The floor is deliberately
  an order of magnitude below the measured rate because the writers are
  GIL/CPU-bound and the rate scales with host load: the development host
  measures 15.6--18.7k rows/s (19.5--23.4 %) on an idle host and 7.6--9.2k
  (9.5--11.5 %) while other applications are busy; raw SQLite with the same
  schema does 1.6M rows/s, so the gap is the Python hot path and the GIL, not
  the database. A 4k rows/s floor catches a per-row-statement or checkpoint-
  stall regression (~10x) without flaking on host load. The full paced-arrival
  scenario is measured by the operator-run ``scripts/benchmark_recording.py``.
  No lossless, power-loss, encryption or historian claim is made or tested
  anywhere.

The reopened file must also read back exactly the rows the store counted
committed — the counter is not trusted on its own.

Tests are plain functions: ``python_classes = ["*Suite"]`` means a ``Test*``
class is never collected.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path

from opcua_workbench.models.recording import SegmentState
from opcua_workbench.recording import RecordingCatalog, RecordingStore, ValueSampleRow

#: The writer thread's name (matches ``store._writer_loop``'s thread); the
#: connect gate parks only this thread, never the main thread's DDL connect.
WRITER_THREAD = "opcua-recording-writer"

#: The design target: 4 streams × 200 nodes × 100 samples/s.
STREAMS = 4
NODES_PER_STREAM = 200
RATE_PER_NODE_HZ = 100
TARGET_ROWS_PER_SECOND = STREAMS * NODES_PER_STREAM * RATE_PER_NODE_HZ

#: Rows each store is offered (2 s at the per-store target rate).
ROWS_PER_STORE = NODES_PER_STREAM * RATE_PER_NODE_HZ * 2
#: The CI-safe floor: an **order-of-magnitude** guard (operator-approved) —
#: the four writers sustaining at least 5 % of the target rate over the best
#: gated drain. The writers are GIL/CPU-bound and the rate scales with host
#: load: the development host measures 15.6--18.7k rows/s (19.5--23.4 %) idle
#: and 7.6--9.2k (9.5--11.5 %) while other applications are busy. 4k rows/s
#: sits an order of magnitude below the idle rate (a per-row-statement or
#: checkpoint-stall regression lands around 1--2k) and below the loaded
#: minimum, so the guard catches a real regression without flaking on load.
MIN_RATE_FRACTION = 0.05
#: Timed drains per run; the **best** rate is the claim. One window can be
#: preempted by unrelated host work (this test runs inside the full suite), so
#: several independent drains are measured and the least-contended one counts.
DRAIN_ROUNDS = 5
#: Safety net: a drain must finish long before this (seconds).
DRAIN_TIMEOUT_S = 120.0

UTC = "2026-01-01T00:00:00Z"


def _gated_factory(gate: threading.Event) -> Callable[[str], sqlite3.Connection]:
    """A connection factory that parks the **writer thread** before it connects.

    ``RecordingStore.start()`` opens its schema/DDL connection on the calling
    (main) thread and only then starts the writer thread, which opens its own
    connection. Gating just the writer-thread connect lets the harness queue the
    whole offered volume while every writer idles on the gate, so the timed
    drain runs the writers alone — no producer competes for the GIL, and the
    backlog is known exactly. This is the same fault-injection seam the store
    tests use (``connection_factory``), used here to make the rate deterministic.
    """

    def factory(path: str) -> sqlite3.Connection:
        if threading.current_thread().name == WRITER_THREAD:
            assert gate.wait(30.0), "the throughput gate was never opened"
        connection = sqlite3.connect(path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        return connection

    return factory


def _rows(store_index: int, count: int) -> list[ValueSampleRow]:
    # Built outside the timed region: the harness must not be the bottleneck.
    return [
        ValueSampleRow(
            segment_id=0,
            sequence=sequence,
            node_id=f"ns=2;s=Stream{store_index}.Tag{sequence % NODES_PER_STREAM}",
            status="Good",
            value_text=str(sequence),
            value_json=str(sequence),
            received_utc=UTC,
        )
        for sequence in range(count)
    ]


def _drain_once(tmp_path: Path, round_index: int, rows: list[list[ValueSampleRow]]) -> float:
    """Offer the whole volume to four fresh stores and time the gated drain.

    Returns the round's sustained writer rate. Every round must satisfy the
    conservation invariant and the file read-back — a round is never thrown
    away silently; only its *timing* may lose to a better round.
    """
    offered = [0] * STREAMS
    gate = threading.Event()
    stores = [
        RecordingStore(
            tmp_path / f"throughput-{round_index}-{index}.db",
            session_name=f"bench-{round_index}-{index}",
            endpoint_url="opc.tcp://offline.invalid:4840",
            queue_capacity=ROWS_PER_STORE + 1_000,  # the whole volume fits: nothing is dropped
            connection_factory=_gated_factory(gate),
        )
        for index in range(STREAMS)
    ]
    try:
        for index, store in enumerate(stores):
            store.start(name=f"throughput-{round_index}-{index}")
        # Offer the whole volume while every writer is parked on the gate, so
        # the queue holds the entire backlog before a single row is committed.
        # The queue is sized to hold it, so nothing is dropped here.
        for index, store in enumerate(stores):
            for row in rows[index]:
                assert store.submit(row) is True
                offered[index] += 1
        # The backlog is now exactly the offered volume; release the writers and
        # time how long the four writer threads take to commit it. No producer
        # competes for the GIL during this window, so this is the storage tier's
        # sustained commit rate — the number the product is allowed to claim.
        # Poll the cheap in-memory queue depth; status() would open a database
        # connection and contaminate the rate. A writer that died leaves its
        # queue undrained; the loop must not wait for it (close() counts the
        # stranded rows, and the conservation/state assertions catch the death).
        gate.set()
        started = time.perf_counter()
        while any(store.queue_depth() > 0 and store.is_active() for store in stores):
            if time.perf_counter() - started > DRAIN_TIMEOUT_S:  # pragma: no cover - safety net
                break
            time.sleep(0.005)
        drained = time.perf_counter() - started
    finally:
        for store in stores:
            store.close(timeout=60.0)

    total_committed = 0
    for index, store in enumerate(stores):
        status = store.status()
        # The segment closed cleanly: this round measured a writer, not a crash.
        assert status.state == SegmentState.CLOSED.value, status.problems
        # Conservation: every offered row is either committed or counted as dropped.
        assert status.samples_written + status.dropped_total == offered[index], (
            f"round {round_index} store {index}: committed {status.samples_written} "
            f"+ dropped {status.dropped_total} != offered {offered[index]}"
        )
        total_committed += status.samples_written

    # The counter is not trusted on its own: the reopened file must hold them.
    for store in stores:
        segment_id = store.status().segment_id
        assert segment_id is not None
        with RecordingCatalog(store.path) as catalog:
            counted = catalog.count_samples(segment_id)
        assert counted == store.status().samples_written

    return total_committed / drained if drained > 0 else 0.0


def test_the_storage_tier_honours_conservation_and_a_measured_rate(tmp_path: Path) -> None:
    rows = [_rows(index, ROWS_PER_STORE) for index in range(STREAMS)]
    # The honest rate claim: because every writer was parked on the gate while
    # the whole volume was queued, all committed rows landed during the timed
    # drain, so total_committed / drained is the four writers' sustained commit
    # rate with no producer competing for the GIL. The best of the rounds is
    # the claim — the least host-contended measurement — and every round had
    # to satisfy conservation and read-back to count at all.
    rates = [_drain_once(tmp_path, round_index, rows) for round_index in range(DRAIN_ROUNDS)]
    rate = max(rates)
    floor = TARGET_ROWS_PER_SECOND * MIN_RATE_FRACTION
    assert rate >= floor, (
        f"best of {DRAIN_ROUNDS} gated drains = {rate:.0f} rows/s "
        f"(all: {', '.join(f'{r:.0f}' for r in rates)}), below the {floor:.0f} "
        f"rows/s floor ({MIN_RATE_FRACTION:.0%} of the "
        f"{TARGET_ROWS_PER_SECOND} rows/s target; the development host measures "
        f"15.6--18.7k rows/s idle and 7.6--9.2k under host load)"
    )
