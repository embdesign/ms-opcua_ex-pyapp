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


def test_the_no_write_surface_statement_matches_the_build() -> None:
    text = operator_text.NO_WRITE_SURFACE_YET.lower()
    assert "no page, dialog or command" in text
    assert "read-only" in text
    # The write path exists, so the text must not claim the code has none.
    assert "no write, method-call" not in text
