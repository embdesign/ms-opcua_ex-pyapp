"""Safety text says what is true and names the phase it is missing."""

from __future__ import annotations

from opcua_workbench import operator_text


def test_unknown_outcome_is_never_called_a_failure() -> None:
    text = operator_text.outcome_unknown_text("the write")
    assert "unknown" in text
    assert "failed" not in text


def test_the_guarded_surface_note_names_the_headless_commands() -> None:
    note = operator_text.GUARDED_SURFACE_NOTE
    for command in ("opcua-wb-write", "opcua-wb-nodes", "opcua-wb-file", "opcua-wb-sequence"):
        assert command in note
    assert "not built" not in note
    assert "Phase" not in note


def test_equipment_warning_states_irreversibility() -> None:
    assert "cannot be undone" in operator_text.EQUIPMENT_WARNING


def test_the_guarded_surface_note_matches_the_build() -> None:
    text = operator_text.GUARDED_SURFACE_NOTE
    assert "Allow guarded" in text
    assert "never retried" in text
    # The page exists, so the note must not claim that no surface can write.
    assert "no page, dialog or command" not in text.lower()


def test_the_guarded_guard_names_the_setting_and_says_nothing_was_sent() -> None:
    disabled = operator_text.guarded_operations_disabled_text()
    assert operator_text.GUARDED_SETTING_NAME in disabled
    assert "send nothing" in disabled
    skipped = operator_text.guarded_operation_skipped_text("the write")
    assert "Nothing reached the server" in skipped


def test_the_write_and_call_confirmations_state_what_cannot_be_undone() -> None:
    write = operator_text.write_value_confirmation("ns=2;s=A", "1.0", "2.0")
    assert "ns=2;s=A" in write and "2.0" in write
    assert "cannot undo it" in write and "evidence, not proof" in write
    call = operator_text.method_call_confirmation("ns=2;s=O", "ns=2;s=M", "1.5")
    assert "ns=2;s=M" in call and "1.5" in call
    assert "cannot undo or recall it" in call
    assert "no arguments" in operator_text.method_call_confirmation("o", "m", "")


def test_the_metadata_confirmation_names_the_attribute_its_value_and_no_undo() -> None:
    text = operator_text.metadata_write_confirmation(
        "ns=2;s=Line1", "Description", "old", "new"
    )
    assert "Description" in text and "ns=2;s=Line1" in text
    assert "'old'" in text and "'new'" in text
    assert "cannot undo it" in text
    assert "evidence, not proof" in text
    assert "empty" in operator_text.metadata_write_confirmation(
        "ns=2;s=Line1", "Description", "", "new"
    )


def test_the_sequence_texts_name_the_guard_the_gate_and_no_rollback() -> None:
    disabled = operator_text.sequence_guarded_disabled_text()
    assert operator_text.GUARDED_SETTING_NAME in disabled
    assert "send nothing" in disabled
    run = operator_text.sequence_run_confirmation("demo", 3, True)
    assert "demo" in run and "3 step(s)" in run
    assert "gate is taken first and released afterwards" in run
    assert "cannot be undone" in run
    assert "nothing is rolled back" in run
    assert "gate" not in operator_text.sequence_run_confirmation("demo", 1, False)
    cancelled = operator_text.sequence_cancelled_text()
    assert "attempted to release the gate" in cancelled
    assert "did not roll back" in cancelled


def test_the_node_management_texts_name_the_guard_the_children_and_no_rollback() -> None:
    disabled = operator_text.node_management_disabled_text()
    assert operator_text.GUARDED_SETTING_NAME in disabled
    assert "send nothing" in disabled
    added = operator_text.node_add_confirmation("Variable", "2:NewValve", "ns=2;s=Line1", "")
    assert "Variable" in added and "2:NewValve" in added and "ns=2;s=Line1" in added
    assert "server assigns" in added
    assert "cannot undo it" in added
    assert "ns=2;s=NewValve" in operator_text.node_add_confirmation(
        "Object", "NewValve", "ns=2;s=Line1", "ns=2;s=NewValve"
    )
    with_children = operator_text.node_delete_confirmation("ns=2;s=Line1", 2)
    assert "2 child node(s)" in with_children
    assert "not deleted" in with_children
    assert "cannot be undone" in with_children
    assert "no child nodes" in operator_text.node_delete_confirmation("ns=2;s=Line1", 0)
    assert "Node management page" in operator_text.GUARDED_SURFACE_NOTE


def test_the_restore_confirmation_names_the_previous_value_and_says_nothing_is_automatic() -> None:
    text = operator_text.restore_confirmation(
        "ns=2;s=Setpoint", "10.0", "12.5", "2026-12-31T10:00:00Z"
    )
    assert "ns=2;s=Setpoint" in text and "'10.0'" in text and "12.5" in text
    assert "read at 2026-12-31T10:00:00Z" in text
    assert "Nothing is restored automatically" in text
    assert "cannot be undone" in text
    assert "evidence, not proof" in text
    unread = operator_text.restore_confirmation("n", "1", "", "")
    assert "did not read" in unread
    assert "read before the write" in unread
    assert "restore" in operator_text.GUARDED_SURFACE_NOTE


def test_the_device_file_confirmation_names_the_target_the_size_and_no_undo() -> None:
    text = operator_text.file_write_confirmation("ns=2;s=DeviceFile", 13, "a" * 64, 13)
    assert "ns=2;s=DeviceFile" in text
    assert "13 byte(s)" in text
    assert "EraseExisting" in text
    assert "cannot be undone" in text
    assert "reads at most 13 byte(s) back" in text
    assert "evidence, not proof" in text
    without_back = operator_text.file_write_confirmation("ns=2;s=DeviceFile", 13, "a" * 64, 0)
    assert "cannot be read back" in without_back
    assert "read at most" not in without_back
    assert "device file" in operator_text.guarded_operations_disabled_text()
    assert "device file" in operator_text.GUARDED_SURFACE_NOTE


def test_the_certificate_approval_text_says_one_certificate_is_one_decision() -> None:
    text = operator_text.certificate_approval_text("opc.tcp://host:4840", "ab" * 32)
    assert "opc.tcp://host:4840" in text
    assert "ab" * 32 in text
    assert "trust store" in text
    assert "asked about again" in text
    assert "even for the same endpoint" in text
    unknown = operator_text.certificate_approval_text("opc.tcp://host:4840", "")
    assert "not advertised" in unknown


def test_the_unreadable_certificate_text_refuses_to_trust_what_it_cannot_show() -> None:
    text = operator_text.certificate_unreadable_text("cd" * 32)
    assert "cd" * 32 in text
    assert "could not read" in text
    assert "nothing is trusted" in text.lower()


def test_a_missing_server_certificate_is_reported_as_no_connection() -> None:
    text = operator_text.certificate_not_advertised_text("opc.tcp://host:4840")
    assert "opc.tcp://host:4840" in text
    assert "no server certificate" in text
    assert "Nothing was connected" in text
