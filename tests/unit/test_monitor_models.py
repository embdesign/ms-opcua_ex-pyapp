"""Monitor configuration and sample facts."""

from __future__ import annotations

from opcua_workbench import defaults
from opcua_workbench.models import MonitorConfig, MonitoredItem, MonitorSample


def test_config_is_clamped_to_the_declared_bounds() -> None:
    config = MonitorConfig(
        publishing_interval_ms=1,
        sampling_interval_ms=10_000_000,
        queue_size=0,
        keep_rows=1,
    ).normalised()
    assert config.publishing_interval_ms == defaults.MIN_PUBLISHING_INTERVAL_MS
    assert config.sampling_interval_ms == defaults.MAX_SAMPLING_INTERVAL_MS
    assert config.queue_size == 1
    assert config.keep_rows == defaults.MIN_MONITOR_KEEP_ROWS


def test_describe_names_every_effective_setting() -> None:
    text = MonitorConfig(publishing_interval_ms=200, sampling_interval_ms=100).normalised().describe()
    assert "publishing 200 ms" in text
    assert "sampling 100 ms" in text
    assert "keep 2000 row(s)" in text


def test_a_refused_item_names_its_status() -> None:
    assert MonitoredItem("ns=2;s=X", False, "BadNodeIdUnknown").label() == (
        "ns=2;s=X: refused (BadNodeIdUnknown)"
    )
    assert MonitoredItem("ns=2;s=X", True).label() == "ns=2;s=X: monitored"


def test_sample_line_names_value_and_status() -> None:
    sample = MonitorSample("ns=2;s=Temperature", "21.5", "Good")
    assert sample.line() == "ns=2;s=Temperature = 21.5 (Good)"
