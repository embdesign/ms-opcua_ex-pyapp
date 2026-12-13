"""Measure the recording storage path under the Phase 4 design volume.

    uv run python scripts/benchmark_recording.py
    uv run python scripts/benchmark_recording.py --duration 30 --keep

This is the **operator-run** benchmark. ``tests/unit/test_recording_throughput.py``
guards the storage tier in CI (conservation always, a sustained-writer-rate
floor); this script measures the full **paced-arrival** scenario — rows arriving
at the design rate while the writers run — on the machine that will actually
record.

The design volume is 4 streams x 200 nodes x 100 samples/s (80 000 rows/s
across four stores). Each store gets one producer thread that offers one row
per node every 10 ms, exactly as four monitored sessions would; the store's
own writer thread commits in the background.

Read the numbers honestly:

* The producers and writers share this process and the GIL, exactly as the
  real client's notification callbacks and writers do — so this is a fair
  lower bound for the storage path, not a device measurement. The demo server
  produces values at 1 Hz; nothing here came from a device.
* ``offered`` counts rows ``submit()`` accepted. ``committed + dropped`` must
  equal ``offered`` for every store — that invariant, not the rate, is the
  product claim. A drop is counted and persisted as gap evidence.
* ``late`` counts pacing cycles a producer started after its deadline: the
  harness itself falling behind, which lowers the offered rate without any
  fault in the store.
* No claim of losslessness, power-loss survival, encryption or historian
  semantics is made here or anywhere else.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import threading
import time
from pathlib import Path

from opcua_workbench.models.common import iso_utc, utc_now
from opcua_workbench.recording import RecordingStore, ValueSampleRow


class _Producer(threading.Thread):
    """Offer one row per node every 1/rate seconds, on absolute deadlines."""

    def __init__(self, store: RecordingStore, nodes: int, rate_hz: int, duration_s: float) -> None:
        super().__init__(name=f"bench-producer-{store.path}", daemon=True)
        self._store = store
        self._nodes = nodes
        self._interval = 1.0 / rate_hz
        self._duration = duration_s
        self.offered = 0
        self.refused = 0
        self.late_cycles = 0

    def run(self) -> None:
        deadline = time.perf_counter() + self._duration
        next_cycle = time.perf_counter()
        sequence = 0
        while True:
            now = time.perf_counter()
            if now >= deadline:
                return
            if now > next_cycle + self._interval:  # the harness itself fell behind
                self.late_cycles += 1
            received = iso_utc(utc_now()) or ""
            for node in range(self._nodes):
                sequence += 1
                row = ValueSampleRow(
                    segment_id=0,
                    sequence=sequence,
                    node_id=f"ns=2;s=Bench{self._nodes}x{self._interval:.0f}.Tag{node}",
                    status="Good",
                    value_text=str(sequence),
                    value_json=str(sequence),
                    received_utc=received,
                )
                if self._store.submit(row):
                    self.offered += 1
                else:
                    self.refused += 1
            next_cycle += self._interval
            delay = next_cycle - time.perf_counter()
            if delay > 0:
                time.sleep(delay)


def _benchmark(args: argparse.Namespace) -> int:
    target = args.streams * args.nodes * args.rate_hz
    out_dir = Path(args.output_dir) if args.output_dir else Path(tempfile.mkdtemp(prefix="opcua-wb-bench-"))
    out_dir.mkdir(parents=True, exist_ok=True)

    bounds: dict[str, int] = {}
    if args.batch_size:
        bounds["batch_size"] = args.batch_size
    if args.queue_capacity:
        bounds["queue_capacity"] = args.queue_capacity
    stores = [
        RecordingStore(
            str(out_dir / f"bench-{index}.db"),
            session_name=f"bench-{index}",
            endpoint_url="opc.tcp://benchmark.invalid:4840 (synthetic, no device)",
            **bounds,
        )
        for index in range(args.streams)
    ]
    for index, store in enumerate(stores):
        store.start(name=f"benchmark-{index}", config={"benchmark": True, "target_rows_per_second": target})

    producers = [_Producer(store, args.nodes, args.rate_hz, args.duration) for store in stores]
    print(
        f"target: {args.streams} stores x {args.nodes} nodes x {args.rate_hz} Hz "
        f"= {target} rows/s; duration {args.duration}s; "
        f"batch {args.batch_size or 'default'}; queue {args.queue_capacity or 'default'}\n"
        f"files: {out_dir}"
    )
    started = time.perf_counter()
    for producer in producers:
        producer.start()
    for producer in producers:
        producer.join()
    offered_window = time.perf_counter() - started

    # Stop every store, then wait for each writer to drain what it accepted.
    for store in stores:
        store.request_stop("operator")
    drain_deadline = time.perf_counter() + args.drain_timeout
    while any(store.queue_depth() > 0 and store.is_active() for store in stores):
        if time.perf_counter() > drain_deadline:
            print("warning: drain timed out; close() will count the stranded rows as gaps")
            break
        time.sleep(0.005)
    drained_window = time.perf_counter() - started

    failures = 0
    total_offered = 0
    total_committed = 0
    total_dropped = 0
    for index, store in enumerate(stores):
        store.close(timeout=60.0, reason="operator")
        status = store.status()
        total_offered += producers[index].offered
        total_committed += status.samples_written
        total_dropped += status.dropped_total
        conserved = status.samples_written + status.dropped_total == producers[index].offered
        if not conserved:
            failures += 1
        print(
            f"store {index}: offered={producers[index].offered} refused={producers[index].refused} "
            f"committed={status.samples_written} dropped={status.dropped_total} gaps={status.gap_count} "
            f"late_cycles={producers[index].late_cycles} state={status.state} "
            f"reason={status.close_reason or '-'} size={status.size_bytes} bytes "
            f"{'OK' if conserved else 'CONSERVATION BROKEN'}"
        )
        if status.problems:
            for problem in status.problems:
                print(f"  problem: {problem}")
        if not args.keep:
            for suffix in ("", "-wal", "-shm"):
                (Path(store.path + suffix)).unlink(missing_ok=True)

    offered_rate = total_offered / offered_window if offered_window > 0 else 0.0
    committed_rate = total_committed / drained_window if drained_window > 0 else 0.0
    print(
        f"\ntotals: offered={total_offered} ({offered_rate:.0f}/s over {offered_window:.1f}s) "
        f"committed={total_committed} dropped={total_dropped} "
        f"committed_rate={committed_rate:.0f}/s over {drained_window:.1f}s "
        f"({committed_rate / target:.0%} of target)"
    )
    print(
        "honesty: synthetic rows, no device; producers share the GIL with the writers as the "
        "real client does; conservation is the claim, the rate is a measurement of this host. "
        "No lossless, power-loss, encryption or historian claim."
    )
    if failures:
        print(f"FAIL: {failures} store(s) broke committed + dropped == offered")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--streams", type=int, default=4, help="concurrent stores (default 4)")
    parser.add_argument("--nodes", type=int, default=200, help="nodes per store (default 200)")
    parser.add_argument("--rate-hz", type=int, default=100, help="samples per node per second (default 100)")
    parser.add_argument("--duration", type=float, default=10.0, help="seconds to offer at the paced rate")
    parser.add_argument("--batch-size", type=int, default=0, help="writer batch size (0 = app default)")
    parser.add_argument("--queue-capacity", type=int, default=0, help="writer queue capacity (0 = app default)")
    parser.add_argument("--drain-timeout", type=float, default=120.0, help="seconds to wait for the writers")
    parser.add_argument("--output-dir", default="", help="where to write the .db files (default: temp dir)")
    parser.add_argument("--keep", action="store_true", help="keep the recording files after the run")
    args = parser.parse_args(argv)
    return _benchmark(args)


if __name__ == "__main__":
    sys.exit(main())
