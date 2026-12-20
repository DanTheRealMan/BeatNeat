"""0.8.64: the start-up steps a start will not need, known before the program loads (T1015c:
from small files only; the database is not opened before the restore and the compaction)."""

from __future__ import annotations

from pathlib import Path

import pytest

from beatneat.application.database_compaction import DatabaseCompactionService
from beatneat.application.database_maintenance import DatabaseMaintenanceService
from beatneat.application.startup_forecast import (
    COMPACTION_PLAN_NAME,
    RESTORE_PLAN_NAME,
    steps_not_needed,
)
from beatneat.application.startup_progress import (
    CANCELLED_DETAIL,
    COMPACTION_POSTPONED_DETAIL,
    RESTORE_POSTPONED_DETAIL,
    StartupStep,
    skipped_status,
)

ALL_SKIPPED = frozenset({StartupStep.UPDATE, StartupStep.RESTORE, StartupStep.COMPACTION})


def test_the_plan_files_are_the_ones_the_services_write(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    restore = DatabaseMaintenanceService(database, tmp_path).pending_plan_path
    compaction = DatabaseCompactionService(database, tmp_path).plan_path
    assert (restore.name, restore.parent) == (RESTORE_PLAN_NAME, tmp_path)
    assert (compaction.name, compaction.parent) == (COMPACTION_PLAN_NAME, tmp_path)


def test_an_ordinary_start_needs_none_of_the_waits(tmp_path: Path) -> None:
    assert steps_not_needed(tmp_path, update_reserved=False) == ALL_SKIPPED


@pytest.mark.parametrize(
    ("setup", "still_needed"),
    [
        ("reserved", {StartupStep.UPDATE}),
        ("restore", {StartupStep.RESTORE}),
        ("compaction", {StartupStep.COMPACTION}),
    ],
)
def test_a_step_that_may_run_is_left_to_run(
    tmp_path: Path, setup: str, still_needed: set[StartupStep]
) -> None:
    if setup == "restore":
        (tmp_path / RESTORE_PLAN_NAME).write_text("{}", encoding="utf-8")
    elif setup == "compaction":
        (tmp_path / COMPACTION_PLAN_NAME).write_text("{}", encoding="utf-8")
    skipped = steps_not_needed(tmp_path, update_reserved=setup == "reserved")
    assert skipped == ALL_SKIPPED - still_needed


@pytest.mark.parametrize("name", [RESTORE_PLAN_NAME, COMPACTION_PLAN_NAME])
def test_a_plan_that_cannot_be_looked_at_is_left_to_its_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    plan = tmp_path / name
    plan.write_text("{}", encoding="utf-8")
    real_stat = Path.stat

    def stat(path: Path, *arguments: object, **options: object) -> object:
        if path == plan:
            raise PermissionError("synthetic: the folder denies a look at this file")
        return real_stat(path, *arguments, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "stat", stat)
    skipped = steps_not_needed(tmp_path, update_reserved=False)
    step = StartupStep.RESTORE if name == RESTORE_PLAN_NAME else StartupStep.COMPACTION
    assert step not in skipped


def test_a_skipped_step_reads_as_not_needed_unless_stopped_or_postponed() -> None:
    assert skipped_status("No restore was scheduled.") == "Not needed"
    assert skipped_status("") == "Not needed"
    assert skipped_status(CANCELLED_DETAIL) == "Stopped"
    assert skipped_status(RESTORE_POSTPONED_DETAIL) == "Postponed"
    assert skipped_status(COMPACTION_POSTPONED_DETAIL) == "Postponed"
