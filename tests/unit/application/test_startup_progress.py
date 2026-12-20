"""Startup progress comes from completed work, with no fabricated work totals."""

from pathlib import Path

import pytest

from beatneat.application.startup_progress import (
    StartupEvent,
    StartupStep,
    observe_startup,
    startup_step,
)
from beatneat.application.startup_timings import StartupTimings
from beatneat.db.engine import create_database


def test_steps_report_counted_work_skips_and_a_failure_without_the_exception_text() -> None:
    events: list[StartupEvent] = []
    with observe_startup(events.append):
        with startup_step(StartupStep.MIGRATIONS) as migration:
            migration.count(0, 2)
            migration.count(1, 2)
            migration.count(2, 2)
        with startup_step(StartupStep.COMPACTION) as compaction:
            compaction.skip()
        with (
            pytest.raises(ValueError, match="sensitive details"),
            startup_step(StartupStep.SETTINGS),
        ):
            raise ValueError("sensitive details")
    assert [event.state for event in events] == [
        "working",
        "working",
        "working",
        "working",
        "done",
        "working",
        "skipped",
        "working",
        "failed",
    ]
    assert [event.percent for event in events[:5]] == [None, 0, 50, 100, 100]
    assert events[2].remaining_seconds is not None
    assert events[1].remaining_seconds is None
    assert events[-1].remaining_seconds is None
    assert "sensitive details" not in repr(events)


def test_reporter_failure_cannot_interrupt_startup_work() -> None:
    def unavailable(_event: StartupEvent) -> None:
        raise RuntimeError("receiver closed")

    with observe_startup(unavailable), startup_step(StartupStep.DATABASE) as step:
        step.count(0, 3)
        step.count(3, 3)


def test_startup_history_uses_a_similar_database_size_and_only_successful_steps(
    tmp_path: Path,
) -> None:
    database = tmp_path / "synthetic.sqlite3"
    database.write_bytes(b" " * 100)
    timings = StartupTimings.load(database, tmp_path)
    assert timings.usual_seconds(StartupStep.COMPACTION) is None
    timings.save(
        [
            StartupEvent(StartupStep.COMPACTION, "done", 62.0),
            StartupEvent(StartupStep.INTEGRITY, "failed", 91.0),
        ]
    )
    database.write_bytes(b" " * 110)
    timings = StartupTimings.load(database, tmp_path)
    assert timings.usual_seconds(StartupStep.COMPACTION) == 62.0
    assert timings.usual_seconds(StartupStep.INTEGRITY) is None
    database.write_bytes(b" " * 200)
    timings = StartupTimings.load(database, tmp_path)
    assert timings.usual_seconds(StartupStep.COMPACTION) is None


@pytest.mark.real_migrations
def test_fresh_migrations_are_counted_and_a_current_database_skips_them(tmp_path: Path) -> None:
    database = tmp_path / "synthetic.sqlite3"
    events: list[StartupEvent] = []
    with observe_startup(events.append):
        create_database(database).dispose()
    migrations = [event for event in events if event.step == StartupStep.MIGRATIONS]
    counted = [event for event in migrations if event.state == "working" and event.total]
    assert counted and counted[-1].total and counted[-1].total > 1
    assert [event.completed for event in counted] == list(range(counted[-1].total + 1))
    assert migrations[-1].state == "done"
    assert any(event.step == StartupStep.INTEGRITY and event.state == "done" for event in events)

    events.clear()
    with observe_startup(events.append):
        create_database(database).dispose()
    assert [(event.step, event.state) for event in events if event.state != "working"] == [
        (StartupStep.DATABASE, "done"),
        (StartupStep.MIGRATIONS, "skipped"),
        (StartupStep.INTEGRITY, "skipped"),
    ]


def test_deeply_nested_timing_cache_cannot_interrupt_startup(tmp_path: Path) -> None:
    path = tmp_path / "startup-timings.json"
    path.write_bytes(b"[" * 6000 + b"]" * 6000)
    assert StartupTimings.load(tmp_path / "library.sqlite3", tmp_path).prior == {}
