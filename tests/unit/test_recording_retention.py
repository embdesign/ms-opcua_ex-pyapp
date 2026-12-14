"""Retention: off by default, a plan before any file goes, and named authority."""

from __future__ import annotations

import pytest

from opcua_workbench.recording import (
    REASON_AGE,
    REASON_DISABLED,
    REASON_PROTECTED,
    REASON_SIZE,
    RecordingFile,
    RetentionPolicy,
    apply_retention,
    plan_retention,
    scan_recordings,
)

_DAY = 86_400 * 1_000_000_000
_HOUR = 3_600 * 1_000_000_000
_MIB = 1_048_576


def _file(name: str, age_h: float, size_mib: float, tmp_path) -> RecordingFile:
    return RecordingFile(
        path=tmp_path / name,
        size_bytes=int(size_mib * _MIB),
        modified_ns=_DAY * 100 - int(age_h * _HOUR),
    )


def test_retention_is_off_by_default_and_keeps_everything(tmp_path) -> None:
    files = [_file("a.db", 1, 10, tmp_path), _file("b.db", 900, 10, tmp_path)]
    plan = plan_retention(files, RetentionPolicy(), now_ns=_DAY * 100)
    assert plan.deletions == ()
    assert len(plan.kept) == 2
    assert {decision.reason for decision in plan.decisions} == {REASON_DISABLED}
    assert "Retention is off" in plan.describe()


def test_an_enabled_policy_without_limits_still_deletes_nothing(tmp_path) -> None:
    files = [_file("a.db", 900, 100, tmp_path)]
    plan = plan_retention(files, RetentionPolicy(enabled=True), now_ns=_DAY * 100)
    assert plan.deletions == ()
    assert "no age or size limit is set" in plan.policy.describe()


def test_the_age_limit_names_the_files_it_would_remove(tmp_path) -> None:
    files = [
        _file("old.db", 24 * 40, 1, tmp_path),
        _file("older.db", 24 * 90, 1, tmp_path),
        _file("new.db", 2, 1, tmp_path),
    ]
    plan = plan_retention(
        files, RetentionPolicy(enabled=True, max_age_days=30), now_ns=_DAY * 100
    )
    removed = {decision.file.path.name: decision.reason for decision in plan.deletions}
    assert removed == {"old.db": REASON_AGE, "older.db": REASON_AGE}
    assert [decision.file.path.name for decision in plan.kept] == ["new.db"]
    assert plan.freed_bytes == 2 * _MIB
    assert "2 file(s)" in plan.describe()


def test_the_size_limit_removes_oldest_first_until_under_the_limit(tmp_path) -> None:
    files = [
        _file("1.db", 30, 4, tmp_path),
        _file("2.db", 20, 4, tmp_path),
        _file("3.db", 10, 4, tmp_path),
    ]
    plan = plan_retention(
        files, RetentionPolicy(enabled=True, max_bytes=10 * _MIB), now_ns=_DAY * 100
    )
    # 12 MiB against a 10 MiB limit: removing the oldest 4 MiB file is enough, and the
    # plan stops there instead of clearing everything.
    assert [decision.file.path.name for decision in plan.deletions] == ["1.db"]
    assert {decision.reason for decision in plan.deletions} == {REASON_SIZE}
    kept_total = sum(decision.file.size_bytes for decision in plan.kept)
    assert kept_total <= 10 * _MIB

    tighter = plan_retention(
        files, RetentionPolicy(enabled=True, max_bytes=5 * _MIB), now_ns=_DAY * 100
    )
    assert [decision.file.path.name for decision in tighter.deletions] == ["1.db", "2.db"]
    assert sum(decision.file.size_bytes for decision in tighter.kept) <= 5 * _MIB


def test_a_recording_in_use_is_never_planned_for_removal(tmp_path) -> None:
    active = _file("active.db", 24 * 400, 20, tmp_path)
    other = _file("spare.db", 24 * 400, 20, tmp_path)
    plan = plan_retention(
        [active, other],
        RetentionPolicy(enabled=True, max_age_days=1),
        now_ns=_DAY * 100,
        protected=[active.path],
    )
    reasons = {decision.file.path.name: (decision.action, decision.reason) for decision in plan.decisions}
    assert reasons["active.db"] == ("keep", REASON_PROTECTED)
    assert reasons["spare.db"] == ("delete", REASON_AGE)


def test_deleting_needs_a_named_authority_and_only_touches_the_plan(tmp_path) -> None:
    doomed = tmp_path / "doomed.db"
    spared = tmp_path / "spared.db"
    doomed.write_bytes(b"x" * 32)
    spared.write_bytes(b"y" * 32)
    plan = plan_retention(
        [
            RecordingFile(doomed, doomed.stat().st_size, doomed.stat().st_mtime_ns),
            RecordingFile(spared, spared.stat().st_size, spared.stat().st_mtime_ns),
        ],
        RetentionPolicy(enabled=True, max_age_days=0.000001),
        now_ns=9_999_999_999_999_999_999,
    )
    assert {decision.file.path.name for decision in plan.deletions} == {"doomed.db", "spared.db"}

    with pytest.raises(ValueError) as excinfo:
        apply_retention(plan, authorized_by="  ")
    assert "authorised" in str(excinfo.value) or "authorised it" in str(excinfo.value)
    assert doomed.exists() and spared.exists()

    # A manual plan of one file removes exactly that file.
    single = plan_retention(
        [RecordingFile(doomed, doomed.stat().st_size, 0)],
        RetentionPolicy(enabled=True, max_age_days=0.000000001),
        now_ns=9_999_999_999_999_999_999,
    )
    result = apply_retention(single, authorized_by="operator dialog: Recordings page")
    assert result.deleted == (doomed,)
    assert not doomed.exists()
    assert spared.exists()


def test_a_file_that_vanished_between_plan_and_delete_is_reported(tmp_path) -> None:
    gone = tmp_path / "gone.db"
    gone.write_bytes(b"z")
    plan = plan_retention(
        [RecordingFile(gone, 1, 0)],
        RetentionPolicy(enabled=True, max_age_days=0.000000001),
        now_ns=9_999_999_999_999_999_999,
    )
    gone.unlink()
    result = apply_retention(plan, authorized_by="operator dialog: Recordings page")
    assert result.deleted == ()
    assert "already gone" in result.describe()


def test_scanning_a_directory_never_invents_a_file(tmp_path) -> None:
    assert scan_recordings(tmp_path / "missing") == ([], [])
    (tmp_path / "one.db").write_bytes(b"a" * 10)
    (tmp_path / "notes.txt").write_text("not a recording", encoding="utf-8")
    files, problems = scan_recordings(tmp_path)
    assert [item.path.name for item in files] == ["one.db"]
    assert files[0].size_bytes == 10
    assert problems == []
