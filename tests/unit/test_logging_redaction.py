"""Redaction is eager and the log bus is bounded."""

from __future__ import annotations

import logging

from opcua_workbench.logging_setup import LogBus, SecretRedactor, register_secret, setup_logging

SENTINEL = "sup3r-sentinel-value"


def test_registered_secret_is_replaced() -> None:
    redactor = SecretRedactor()
    redactor.register(SENTINEL)
    assert SENTINEL not in redactor.redact(f"connecting with {SENTINEL}")


def test_password_shaped_text_is_replaced_without_registration() -> None:
    redactor = SecretRedactor()
    assert "hunter2" not in redactor.redact("password=hunter2")
    assert "token: abc123" not in redactor.redact("token: abc123")


def test_short_values_are_not_registered() -> None:
    redactor = SecretRedactor()
    redactor.register("abc")
    assert redactor.redact("abc") == "abc"


def test_log_bus_redacts_and_bounds(monkeypatch) -> None:
    bus = LogBus(capacity=3)
    logger = logging.getLogger("opcua_workbench.test.bus")
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    logger.addHandler(bus)
    register_secret(SENTINEL)
    try:
        for index in range(5):
            logger.info("line %s with %s", index, SENTINEL)
    finally:
        logger.removeHandler(bus)

    entries = bus.snapshot()
    assert len(entries) == 3
    assert all(SENTINEL not in entry.message for entry in entries)
    assert entries[-1].message.startswith("line 4")


def test_setup_logging_installs_the_bus_once() -> None:
    bus = setup_logging("INFO")
    bus_again = setup_logging("INFO")
    assert bus is bus_again
    handlers = [handler for handler in logging.getLogger().handlers if isinstance(handler, LogBus)]
    assert handlers == [bus]


def test_the_redaction_filter_can_be_attached_to_a_foreign_handler() -> None:
    """The CLI's stderr handler asks for the same redactor instead of building one."""
    import io

    from opcua_workbench.logging_setup import redaction_filter

    register_secret(SENTINEL)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(redaction_filter())
    logger = logging.getLogger("opcua_workbench.test.foreign")
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    try:
        logger.info("opening with %s", SENTINEL)
    finally:
        logger.removeHandler(handler)
    text = stream.getvalue()
    assert "opening with" in text
    assert SENTINEL not in text
