"""v0.7.72 (part A): when a scheduled update check is due, its shared state, the server loop.

The goal: the update check runs whenever it is due (on a schedule), not only when
clicked. Everything here runs on a fake clock and a fake checker (no network).
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from beatneat.application.update_check import UpdateCheckResult
from beatneat.application.update_schedule import (
    BUSY_RETRY,
    IDLE_RECHECK,
    MINIMUM_GAP,
    STATE_FILE_NAME,
    ChannelRecord,
    UpdateCheckPlan,
    UpdateCheckScheduler,
    UpdateCheckState,
    UpdateCheckStateStore,
    failure_kind,
    newer_than_running,
    plan_next_check,
    retry_delay,
    saved_update_settings,
    update_status_document,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.providers.http import ProviderHttpError

T0 = datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
_PAGE = "https://github.com/DanTheRealMan/beatneat/releases/tag/"


def _prerelease(version: str = "0.7.72", current: str = "0.7.71") -> UpdateCheckResult:
    return UpdateCheckResult(
        status="prerelease_available",
        current_version=current,
        latest_version=version,
        release_url=f"{_PAGE}v{version}",
        summary=f"A newer pre-release v{version} is available.",
        prerelease=True,
        channel="prerelease",
    )


def _current(current: str = "0.7.71") -> UpdateCheckResult:
    return UpdateCheckResult(
        status="current",
        current_version=current,
        latest_version=current,
        summary="This installation is current.",
        channel="prerelease",
    )


def _state(**records: ChannelRecord) -> UpdateCheckState:
    return UpdateCheckState(channels=records)


# --- backoff and the plan ----------------------------------------------------------------------


def test_the_retry_backoff_doubles_from_15_minutes_and_is_bounded_at_6_hours() -> None:
    minutes = [retry_delay(failures).total_seconds() / 60 for failures in range(0, 9)]
    assert minutes == [0, 15, 30, 60, 120, 240, 360, 360, 360]
    assert retry_delay(10_000) == timedelta(hours=6)


def test_on_request_never_schedules() -> None:
    plan = plan_next_check("on_request", "prerelease", _state(), started_at=T0, now=T0)
    assert plan == UpdateCheckPlan(None, "on_request")


def test_daily_checks_at_start_when_never_checked_or_older_than_24_hours() -> None:
    never = plan_next_check("daily", "prerelease", _state(), started_at=T0, now=T0)
    assert never == UpdateCheckPlan(T0, "never_checked")

    old = _state(prerelease=ChannelRecord(attempted_at=T0, checked_at=T0, result=_current()))
    later = T0 + timedelta(hours=25)
    due = plan_next_check("daily", "prerelease", old, started_at=later, now=later)
    assert due.due_at is not None and due.due_at <= later
    assert due.reason == "interval"

    recent = T0 + timedelta(hours=2)
    not_due = plan_next_check("daily", "prerelease", old, started_at=recent, now=recent)
    assert not_due == UpdateCheckPlan(T0 + timedelta(hours=24), "interval")


def test_weekly_waits_seven_days() -> None:
    checked = _state(prerelease=ChannelRecord(attempted_at=T0, checked_at=T0, result=_current()))
    six_days = T0 + timedelta(days=6)
    plan = plan_next_check("weekly", "prerelease", checked, started_at=six_days, now=six_days)
    assert plan == UpdateCheckPlan(T0 + timedelta(days=7), "interval")


def test_a_failure_retries_after_the_backoff_but_never_before_the_regular_due_time() -> None:
    # Due (the last check 30 hours ago), then two failures: retried 30 minutes after the last.
    failing = _state(
        prerelease=ChannelRecord(
            attempted_at=T0 + timedelta(hours=30),
            checked_at=T0,
            result=_current(),
            failures=2,
            failed_at=T0 + timedelta(hours=30),
            failure="GitHub update check failed with HTTP 503 [http]",
        )
    )
    now = T0 + timedelta(hours=30, minutes=1)
    plan = plan_next_check("daily", "prerelease", failing, started_at=T0, now=now)
    assert plan == UpdateCheckPlan(T0 + timedelta(hours=30, minutes=30), "retry_after_failure")

    # A manual check that failed an hour after a completed one does not bring the next one
    # forward: the regular due time binds.
    manual = _state(
        prerelease=ChannelRecord(
            attempted_at=T0 + timedelta(hours=1),
            checked_at=T0,
            result=_current(),
            failures=1,
            failed_at=T0 + timedelta(hours=1),
        )
    )
    plan = plan_next_check(
        "daily", "prerelease", manual, started_at=T0, now=T0 + timedelta(hours=1)
    )
    assert plan == UpdateCheckPlan(T0 + timedelta(hours=24), "interval")


def test_startup_checks_once_per_start_and_retries_a_failure_of_this_start() -> None:
    start = T0 + timedelta(days=3)
    before = _state(prerelease=ChannelRecord(attempted_at=T0, checked_at=T0, result=_current()))
    assert plan_next_check("startup", "prerelease", before, started_at=start, now=start) == (
        UpdateCheckPlan(start, "startup")
    )
    done = _state(
        prerelease=ChannelRecord(
            attempted_at=start + timedelta(seconds=5),
            checked_at=start + timedelta(seconds=5),
            result=_current(),
        )
    )
    later = start + timedelta(hours=30)
    assert plan_next_check("startup", "prerelease", done, started_at=start, now=later) == (
        UpdateCheckPlan(None, "startup_done")
    )
    failed = _state(
        prerelease=ChannelRecord(attempted_at=start, failures=1, failed_at=start, failure="network")
    )
    assert plan_next_check("startup", "prerelease", failed, started_at=start, now=start) == (
        UpdateCheckPlan(start + timedelta(minutes=15), "retry_after_failure")
    )
    # Without a scheduler in this process (a terminal reading the status): the next start.
    assert plan_next_check("startup", "prerelease", before, started_at=None, now=start) == (
        UpdateCheckPlan(None, "at_next_start")
    )


def test_each_release_channel_has_its_own_record() -> None:
    final_only = _state(final=ChannelRecord(attempted_at=T0, checked_at=T0, result=_current()))
    plan = plan_next_check("daily", "prerelease", final_only, started_at=T0, now=T0)
    assert plan.reason == "never_checked"


def test_a_time_recorded_in_the_future_counts_as_now() -> None:
    future = T0 + timedelta(days=30)
    clock_set_back = _state(
        prerelease=ChannelRecord(attempted_at=future, checked_at=future, result=_current())
    )
    plan = plan_next_check("daily", "prerelease", clock_set_back, started_at=T0, now=T0)
    assert plan == UpdateCheckPlan(T0 + timedelta(hours=24), "interval")


# --- the shared state file ----------------------------------------------------------------------


def test_a_missing_file_is_never_checked_and_the_first_write_creates_it(tmp_path: Path) -> None:
    path = tmp_path / "data" / STATE_FILE_NAME
    store = UpdateCheckStateStore(path)

    assert store.load().problem == "missing"
    assert store.load().record("prerelease") == ChannelRecord()

    store.record_success("prerelease", _prerelease(), at=T0, trigger="scheduled")

    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["format"] == "mp3-cleaner-update-check-state-v1"
    assert document["channels"]["prerelease"]["result"]["status"] == "prerelease_available"
    assert document["channels"]["prerelease"]["trigger"] == "scheduled"
    lock = path.with_suffix(".lock")
    assert lock.read_bytes() == b""
    assert set(path.parent.iterdir()) == {path, lock}
    # Another process (a new store) reads the same state.
    record = UpdateCheckStateStore(path).load().record("prerelease")
    assert record.checked_at == T0
    assert record.result == _prerelease()
    assert UpdateCheckStateStore(path).load().problem is None


@pytest.mark.parametrize(
    "content",
    [
        b"not json",
        b"\xff\xfe",
        b"[]",
        b'{"format": "something-else", "channels": {}}',
        b'{"format": "mp3-cleaner-update-check-state-v1", "channels": []}',
        b"",
    ],
)
def test_a_corrupt_file_counts_as_never_checked_and_is_replaced(
    tmp_path: Path, content: bytes
) -> None:
    path = tmp_path / STATE_FILE_NAME
    path.write_bytes(content)
    store = UpdateCheckStateStore(path)

    state = store.load()
    assert state.problem == "unreadable"
    assert plan_next_check("daily", "prerelease", state, started_at=T0, now=T0).reason == (
        "never_checked"
    )

    store.record_success("prerelease", _current(), at=T0, trigger="manual")
    assert UpdateCheckStateStore(path).load().problem is None


def test_an_oversized_file_is_not_read(tmp_path: Path) -> None:
    path = tmp_path / STATE_FILE_NAME
    path.write_bytes(b" " * 70_000)
    assert UpdateCheckStateStore(path).load().problem == "unreadable"


def _write_result(path: Path, result: dict[str, object]) -> None:
    store = UpdateCheckStateStore(path)
    store.record_success("prerelease", _prerelease(), at=T0, trigger="scheduled")
    document = json.loads(path.read_text(encoding="utf-8"))
    document["channels"]["prerelease"]["result"].update(result)
    path.write_text(json.dumps(document), encoding="utf-8")


@pytest.mark.parametrize(
    "tampered",
    [
        {"release_url": "https://example.invalid/mp3-cleaner/releases/tag/v0.7.72"},
        {"release_url": _PAGE + "v0.7.99"},
        {"release_url": None},
        {"installer_url": "https://example.invalid/setup.exe"},
        {
            "installer_url": "https://github.com/DanTheRealMan/beatneat/releases/download/"
            "v0.7.72/beatneat-0.7.72-setup.exe",
            "installer_sha256": "a" * 64,
            "attested": True,
        },
        {"status": "installed"},
        {"latest_version": "0.7.72-rc1"},
        {"summary": "x" * 2_000},
        {"channel": "beta"},
    ],
)
def test_a_stored_result_is_rechecked_and_dropped_when_it_was_tampered_with(
    tmp_path: Path, tampered: dict[str, object]
) -> None:
    path = tmp_path / STATE_FILE_NAME
    _write_result(path, tampered)

    state = UpdateCheckStateStore(path).load()

    assert state.problem == "unreadable"
    record = state.record("prerelease")
    assert record.result is None
    assert record.checked_at is None  # so the check is due again


def test_naive_or_malformed_times_are_not_trusted(tmp_path: Path) -> None:
    path = tmp_path / STATE_FILE_NAME
    _write_result(path, {})
    document = json.loads(path.read_text(encoding="utf-8"))
    document["channels"]["prerelease"]["attempted_at"] = "2026-10-18T09:00:00"
    document["channels"]["prerelease"]["failures"] = -1
    path.write_text(json.dumps(document), encoding="utf-8")

    state = UpdateCheckStateStore(path).load()

    assert state.problem == "unreadable"
    assert state.record("prerelease").attempted_at is None
    assert state.record("prerelease").failures == 0


def test_a_failure_keeps_the_last_result_and_a_success_resets_the_count(tmp_path: Path) -> None:
    store = UpdateCheckStateStore(tmp_path / STATE_FILE_NAME)
    store.record_success("prerelease", _prerelease(), at=T0, trigger="scheduled")
    store.record_failure("prerelease", "network", at=T0 + timedelta(days=1))
    state = store.record_failure("prerelease", "network", at=T0 + timedelta(days=1, minutes=15))

    record = state.record("prerelease")
    assert record.failures == 2
    assert record.result == _prerelease()
    assert record.checked_at == T0

    record = store.record_success(
        "prerelease", _current(), at=T0 + timedelta(days=2), trigger="manual"
    ).record("prerelease")
    assert (record.failures, record.failure, record.trigger) == (0, None, "manual")


def test_an_unwritable_state_never_makes_the_process_check_again_at_once(tmp_path: Path) -> None:
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    (blocked / STATE_FILE_NAME).mkdir()  # a folder where the file should be
    store = UpdateCheckStateStore(blocked / STATE_FILE_NAME)

    store.record_success("prerelease", _current(), at=T0, trigger="scheduled")

    assert store.last_write_error is not None
    plan = plan_next_check("daily", "prerelease", store.load(), started_at=T0, now=T0)
    assert plan == UpdateCheckPlan(T0 + timedelta(hours=24), "interval")


def test_the_newer_record_of_another_process_wins(tmp_path: Path) -> None:
    path = tmp_path / STATE_FILE_NAME
    desktop = UpdateCheckStateStore(path)
    server = UpdateCheckStateStore(path)
    desktop.record_success("prerelease", _current(), at=T0, trigger="scheduled")
    server.record_success(
        "prerelease", _prerelease(), at=T0 + timedelta(hours=1), trigger="scheduled"
    )

    assert desktop.load().record("prerelease").result == _prerelease()


# --- status, newer releases, saved settings ----------------------------------------------------


def test_a_result_is_news_only_while_it_names_a_newer_version_than_the_running_one() -> None:
    assert newer_than_running(_prerelease("0.7.72"), "0.7.71")
    assert not newer_than_running(_prerelease("0.7.72"), "0.7.72")  # upgraded since
    assert not newer_than_running(_current(), "0.7.71")
    assert not newer_than_running(None, "0.7.71")


def test_the_status_document_reports_the_last_result_and_the_next_check() -> None:
    store = UpdateCheckStateStore(None)
    store.record_success("prerelease", _prerelease(), at=T0, trigger="scheduled")
    status = update_status_document(
        schedule="daily",
        channel="prerelease",
        state=store.load(),
        now=T0 + timedelta(hours=1),
        scheduler=None,
        running_version="0.7.71",
    )

    assert status["schedule"] == "daily" and status["releases"] == "prerelease"
    assert status["last_check_at"] == T0.isoformat()
    assert status["last_check_trigger"] == "scheduled"
    assert status["update_available"] is False  # a pre-release offers no installer
    assert status["newer_release"] == {
        "version": "0.7.72",
        "prerelease": True,
        "release_url": _PAGE + "v0.7.72",
        "installer_offered": False,
    }
    assert status["next_check_at"] == (T0 + timedelta(hours=24)).isoformat()
    assert status["next_check_reason"] == "interval"
    assert status["scheduler"]["running"] is False
    assert status["last_failure"] is None
    assert "not Network privacy" in status["network"]

    after_upgrade = update_status_document(
        schedule="daily",
        channel="prerelease",
        state=store.load(),
        now=T0,
        scheduler=None,
        running_version="0.7.72",
    )
    assert after_upgrade["newer_release"] is None


def test_the_saved_settings_are_read_without_a_writer(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    assert saved_update_settings(database) == ("daily", "prerelease")
    engine = create_database(database)
    with create_session_factory(engine)() as session:
        UserSettingsRepository(session).save(
            UserSettings(update_check_schedule="weekly", update_check_releases="final")
        )
        session.commit()
    engine.dispose()
    assert saved_update_settings(database) == ("weekly", "final")
    garbage = tmp_path / "garbage.sqlite3"
    garbage.write_bytes(b"not a database" * 100)
    assert saved_update_settings(garbage) == ("daily", "prerelease")


def test_a_failure_is_described_without_its_message() -> None:
    error = ProviderHttpError(
        "token=secret https://example.invalid", status=503, retryable=True, failure_kind="http"
    )
    assert failure_kind(error) == "GitHub update check failed with HTTP 503 [http]"
    assert "secret" not in failure_kind(RuntimeError("secret"))


# --- the API server's scheduler ------------------------------------------------------------------


class Clock:
    def __init__(self, at: datetime = T0) -> None:
        self.at = at
        self.ticks = 1_000.0

    def now(self) -> datetime:
        return self.at

    def monotonic(self) -> float:
        return self.ticks

    def advance(self, delta: timedelta) -> None:
        self.at += delta
        self.ticks += delta.total_seconds()


class FakeChecker:
    def __init__(self, outcomes: list[UpdateCheckResult | Exception]) -> None:
        self.outcomes = outcomes
        self.calls: list[str] = []

    def factory(self, channel: str) -> FakeChecker:
        self.calls.append(channel)
        return self

    def check(self, *, is_cancelled: Callable[[], bool] | None = None) -> UpdateCheckResult:
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _scheduler(
    store: UpdateCheckStateStore,
    checker: FakeChecker,
    clock: Clock,
    *,
    schedule: str = "daily",
    paused: Callable[[], bool] = lambda: False,
    reports: list[str] | None = None,
) -> UpdateCheckScheduler:
    scheduler = UpdateCheckScheduler(
        store=store,
        read_settings=lambda: (schedule, "prerelease"),
        checker_factory=checker.factory,  # type: ignore[arg-type]
        paused=paused,
        now=clock.now,
        monotonic=clock.monotonic,
        report=None if reports is None else reports.append,
    )
    scheduler.started_at = clock.now()
    return scheduler


def test_the_scheduler_checks_when_due_and_then_waits_for_the_interval(tmp_path: Path) -> None:
    store = UpdateCheckStateStore(tmp_path / STATE_FILE_NAME)
    # Newer than the running version whatever this tree's version is: the scheduler reports only
    # a release newer than the running one, and a release bump must not make the fake current.
    newer = _prerelease("99.0.0")
    checker = FakeChecker([newer])
    clock = Clock()
    reports: list[str] = []
    scheduler = _scheduler(store, checker, clock, reports=reports)

    assert scheduler.step() == 0.0
    assert checker.calls == ["prerelease"]
    record = store.load().record("prerelease")
    assert record.trigger == "scheduled" and record.result == newer
    assert reports and "pre-release v99.0.0" in reports[0]

    # Nothing due for 24 hours: the scheduler wakes at least every 15 minutes to re-read the
    # settings, and checks nothing.
    assert scheduler.step() == IDLE_RECHECK.total_seconds()
    clock.advance(timedelta(hours=23, minutes=55))
    assert scheduler.step() == pytest.approx(300.0)
    assert checker.calls == ["prerelease"]
    clock.advance(timedelta(minutes=5))
    assert scheduler.step() == 0.0
    assert checker.calls == ["prerelease", "prerelease"]


def test_a_recent_check_by_another_process_is_not_repeated(tmp_path: Path) -> None:
    path = tmp_path / STATE_FILE_NAME
    UpdateCheckStateStore(path).record_success(
        "prerelease", _current(), at=T0 - timedelta(hours=3), trigger="manual"
    )
    checker = FakeChecker([_current()])
    scheduler = _scheduler(UpdateCheckStateStore(path), checker, Clock())

    assert scheduler.step() == IDLE_RECHECK.total_seconds()
    assert checker.calls == []


def test_a_failed_scheduled_check_retries_with_backoff_never_in_a_tight_loop(
    tmp_path: Path,
) -> None:
    store = UpdateCheckStateStore(tmp_path / STATE_FILE_NAME)
    checker = FakeChecker([ProviderHttpError("down", status=None, retryable=True)])
    clock = Clock()
    reports: list[str] = []
    scheduler = _scheduler(store, checker, clock, reports=reports)

    assert scheduler.step() == 0.0
    assert store.load().record("prerelease").failures == 1
    assert "retrying in 15 minutes" in reports[0]
    for _ in range(5):
        assert scheduler.step() > 0
    assert len(checker.calls) == 1
    clock.advance(timedelta(minutes=15))
    scheduler.step()
    assert len(checker.calls) == 2
    assert store.load().record("prerelease").failures == 2
    clock.advance(timedelta(minutes=15))
    scheduler.step()
    assert len(checker.calls) == 2  # now 30 minutes
    clock.advance(timedelta(minutes=15))
    scheduler.step()
    assert len(checker.calls) == 3


def test_two_scheduled_checks_are_never_closer_than_the_minimum_gap() -> None:
    class Forgetful(UpdateCheckStateStore):
        """A state that never remembers (the worst case): the plan stays due."""

        def load(self) -> UpdateCheckState:
            return UpdateCheckState()

    checker = FakeChecker([_current()])
    clock = Clock()
    scheduler = _scheduler(Forgetful(None), checker, clock)

    assert scheduler.step() == 0.0
    assert scheduler.step() == pytest.approx(MINIMUM_GAP.total_seconds())
    assert len(checker.calls) == 1
    clock.advance(MINIMUM_GAP)
    scheduler.step()
    assert len(checker.calls) == 2


def test_on_request_and_a_draining_server_check_nothing(tmp_path: Path) -> None:
    store = UpdateCheckStateStore(tmp_path / STATE_FILE_NAME)
    checker = FakeChecker([_current()])
    clock = Clock()

    on_request = _scheduler(store, checker, clock, schedule="on_request")
    assert on_request.step() == IDLE_RECHECK.total_seconds()
    draining = _scheduler(store, checker, clock, paused=lambda: True)
    assert draining.step() == BUSY_RETRY.total_seconds()
    assert checker.calls == []


def test_unreadable_settings_are_retried_later() -> None:
    def broken() -> tuple[str, str]:
        raise RuntimeError("database locked")

    scheduler = UpdateCheckScheduler(
        store=UpdateCheckStateStore(None),
        read_settings=broken,
        checker_factory=FakeChecker([_current()]).factory,  # type: ignore[arg-type]
    )
    assert scheduler.step() == BUSY_RETRY.total_seconds()


def test_the_thread_runs_a_due_check_and_stops_promptly(tmp_path: Path) -> None:
    store = UpdateCheckStateStore(tmp_path / STATE_FILE_NAME)
    recorded = threading.Event()
    newer = _prerelease("99.0.0")
    checker = FakeChecker([newer])
    clock = Clock()
    scheduler = UpdateCheckScheduler(
        store=store,
        read_settings=lambda: ("daily", "prerelease"),
        checker_factory=checker.factory,  # type: ignore[arg-type]
        now=clock.now,
        monotonic=clock.monotonic,
        report=lambda _message: recorded.set(),
    )
    scheduler.start()
    try:
        # The scheduler reports the new release after it records the check.
        assert recorded.wait(15)
        assert scheduler.running
        assert scheduler.status()["running"] is True
    finally:
        assert scheduler.stop(timeout=10)
    assert not scheduler.running
    assert checker.calls == ["prerelease"]
    record = store.load().record("prerelease")
    assert record.trigger == "scheduled" and record.result == newer


def test_stopping_cancels_a_running_check_without_recording_a_failure(tmp_path: Path) -> None:
    store = UpdateCheckStateStore(tmp_path / STATE_FILE_NAME)
    entered = threading.Event()

    class Blocking:
        def check(self, *, is_cancelled: Callable[[], bool] | None = None) -> UpdateCheckResult:
            entered.set()
            assert is_cancelled is not None
            while not is_cancelled():
                time.sleep(0.01)
            raise ProviderHttpError("cancelled", status=None, retryable=False)

    scheduler = UpdateCheckScheduler(
        store=store,
        read_settings=lambda: ("startup", "prerelease"),
        checker_factory=lambda _channel: Blocking(),
    )
    scheduler.start()
    assert entered.wait(5)
    assert scheduler.stop(timeout=5)
    assert store.load().record("prerelease") == ChannelRecord()
