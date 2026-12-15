"""Safety text says what is true and names the phase it is missing."""

from __future__ import annotations

from opcua_workbench import operator_text


def test_not_built_notice_names_the_activity_and_phase() -> None:
    text = operator_text.not_built_notice("Recordings", "Phase 4")
    assert "Recordings" in text
    assert "Phase 4" in text
    assert "no working controls" in text


def test_unknown_outcome_is_never_called_a_failure() -> None:
    text = operator_text.outcome_unknown_text("the write")
    assert "unknown" in text
    assert "failed" not in text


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
