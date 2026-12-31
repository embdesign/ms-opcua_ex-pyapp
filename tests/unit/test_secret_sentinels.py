"""Secret sentinels never reach a file or a log line this application writes.

A sentinel is a value that exists only as a credential: the password a command
reads, the private-key password, the fields a server might send under a
credential-shaped name. Each surface the application writes is swept for the
bytes — the recording database and its WAL, the exports, the log bus, the saved
log file — so "redaction" is checked rather than asserted.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

from opcua_workbench import cli
from opcua_workbench.config import ConnectionSettings
from opcua_workbench.logging_setup import REDACTOR, LogBus, register_secret
from opcua_workbench.models import EventRecord, MonitorSample
from opcua_workbench.recording import RecordingSession, export_csv, export_json, row_counts

SENTINEL = "s3cr3t-sentinel-9f2a"


def _files_holding(directory: Path, needle: str = SENTINEL) -> list[str]:
    """Every file under ``directory`` whose bytes contain the sentinel."""
    found = []
    for path in sorted(directory.rglob("*")):
        if path.is_file() and needle.encode("utf-8") in path.read_bytes():
            found.append(f"{path.name}")
    return found


def test_the_password_a_headless_command_reads_is_registered_for_redaction(monkeypatch) -> None:
    monkeypatch.setenv(cli.PASSWORD_ENV, SENTINEL)
    assert cli.read_secret(None, cli.PASSWORD_ENV, "Password: ") == SENTINEL
    # The value is known to the eager redactor from the moment it is read, so a
    # log line that merely mentions it loses it.
    assert SENTINEL not in REDACTOR.redact(f"opening a session with {SENTINEL}")


def test_a_log_entry_never_holds_a_registered_password() -> None:
    register_secret(SENTINEL)
    bus = LogBus()
    logger = logging.getLogger("opcua_workbench.test.sentinel")
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    logger.addHandler(bus)
    try:
        logger.info("connecting with %s", SENTINEL)
        logger.warning("password=%s", SENTINEL)
    finally:
        logger.removeHandler(bus)
    entries = bus.snapshot()
    assert len(entries) == 2
    assert all(SENTINEL not in entry.message for entry in entries)
    assert "connecting with" in entries[0].message
    assert REDACTOR.redact(f"x {SENTINEL} y") == "x ***REDACTED*** y"


def test_connection_settings_never_print_their_secrets() -> None:
    settings = ConnectionSettings(
        endpoint_url="opc.tcp://127.0.0.1:4840",
        auth_mode="username",
        username="demo",
        password=SENTINEL,
        client_private_key_path="client-key.pem",
        private_key_password=SENTINEL,
    )
    assert SENTINEL not in repr(settings)
    assert SENTINEL not in str(settings)
    assert "demo" in repr(settings), "the user name is not a secret"
    # A settings object is never serialised: only a profile document is, and it
    # refuses secret fields by construction.
    assert not hasattr(settings, "to_dict")


def test_a_credential_shaped_field_never_reaches_the_recording_its_wal_or_its_exports(
    tmp_path,
) -> None:
    path = tmp_path / "session.db"
    session = RecordingSession(path, "s1")
    session.start()
    try:
        assert session.tap.note_event(
            EventRecord(
                event_type="Alarm",
                source_name="Line1",
                source_node="ns=2;s=Line1",
                message="pump stopped",
                fields=(
                    ("Message", "pump stopped"),
                    ("password", SENTINEL),
                    ("userPassword", SENTINEL),
                    ("privateKeyPassword", SENTINEL),
                    ("secret", SENTINEL),
                    ("access_token", SENTINEL),
                    ("private_key", SENTINEL),
                ),
            )
        )
        assert session.tap.note_value(
            MonitorSample(node_id="ns=2;s=Temperature", value_text="21.5")
        )
    finally:
        session.stop()

    assert row_counts(path)["events"] == 1
    connection = sqlite3.connect(path)
    try:
        stored = connection.execute("SELECT fields FROM events").fetchone()[0]
    finally:
        connection.close()
    assert "pump stopped" in stored, "the message a server sent is kept"
    assert SENTINEL not in stored
    assert _files_holding(tmp_path) == [], "the database or its WAL held the sentinel"

    export_json(path, tmp_path / "export.json")
    export_csv(path, tmp_path / "export.csv")
    assert _files_holding(tmp_path) == [], "an export held the sentinel"
    document = json.loads((tmp_path / "export.json").read_text(encoding="utf-8"))
    assert document["coverage"]["value_rows"] == 1


def test_an_error_while_building_the_settings_never_echoes_the_password(monkeypatch) -> None:
    monkeypatch.setenv(cli.PASSWORD_ENV, SENTINEL)
    parser = cli.argparse.ArgumentParser(prog="opcua-wb-test")
    cli.add_connection_arguments(parser)
    args = parser.parse_args(
        [
            "--endpoint",
            "opc.tcp://127.0.0.1:4840",
            "--policy",
            "Basic999",
            "--user",
            "demo",
        ]
    )
    try:
        cli.settings_from_args(args)
    except cli.CliError as exc:
        assert SENTINEL not in str(exc)
        assert "Known policies" in str(exc)
    else:  # pragma: no cover - the policy name is refused by design
        raise AssertionError("an unknown policy name was accepted")
