"""0.8.4 (part C): library statistics snapshots: the metrics of a hand-checked library, the
changes counted from the journals between two snapshots, the retention's thinning, the monitor's
daily, after-scan and debounced after-apply snapshots, and the writer-lease gating."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text
from tests.unit.application.library_statistics_support import (
    add_event,
    add_scan_job,
    seed_fixture,
    unchecked_journals,
)

from beatneat.application.library_statistics import (
    BITRATE_BANDS,
    CHANGE_KINDS,
    LENGTH_BANDS,
    LibraryStatisticsMonitor,
    LibraryStatisticsService,
    compute_metrics,
    retention_plan,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.library_statistics_repository import (
    LibraryStatisticsRepository,
    NewSnapshot,
)
from beatneat.db.writer_lease import WriterLease, WriterLeaseUnavailableError

NOW = datetime(2026, 11, 8, 18, 0, tzinfo=UTC)
CENTRAL = timezone(timedelta(hours=-6))


class Clock:
    """A settable wall clock and monotonic clock for the service and the monitor."""

    def __init__(self, now: datetime = NOW) -> None:
        self.now = now
        self.monotonic = 1_000.0

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)
        self.monotonic += seconds


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    created = create_database(tmp_path / "inventory.sqlite3")
    try:
        yield created
    finally:
        created.dispose()


def _service(engine: Engine, clock: Clock, retention: str = "standard") -> LibraryStatisticsService:
    return LibraryStatisticsService(
        create_session_factory(engine),
        retention=lambda: retention,
        clock=lambda: clock.now,
        zone=CENTRAL,
    )


def _monitor(
    service: LibraryStatisticsService,
    clock: Clock,
    *,
    can_write: Any = lambda: True,
    busy: Any = lambda: False,
    reports: list[str] | None = None,
) -> LibraryStatisticsMonitor:
    return LibraryStatisticsMonitor(
        service,
        can_write=can_write,
        busy=busy,
        clock=lambda: clock.monotonic,
        debounce_seconds=300.0,
        report=(reports if reports is not None else []).append,
    )


def _count(engine: Engine) -> int:
    with engine.connect() as connection:
        return int(
            connection.execute(
                text("SELECT COUNT(*) FROM library_statistics_snapshots")
            ).scalar_one()
        )


# ---- metrics --------------------------------------------------------------------------------
def test_the_metrics_of_a_hand_checked_library(engine: Engine, tmp_path: Path) -> None:
    seed_fixture(engine, tmp_path)
    with create_session_factory(engine)() as session:
        computed = compute_metrics(session, now=NOW)
    metrics = computed.metrics

    # Six tracks: the hidden file, the gone one and the one outside the root are left out.
    assert (computed.track_count, computed.album_count, computed.artist_count) == (6, 2, 3)
    assert computed.total_bytes == 108_000_000 == metrics["total_bytes"]
    assert computed.total_duration_seconds == 4_269.0
    assert metrics["tracks_without_duration"] == 1
    assert metrics["average_duration_seconds"] == 853.8
    assert metrics["album_artists"] == 2 and metrics["roots"] == 1
    assert metrics["formats"]["counts"] == {"flac": 3, "mp3": 2, "m4a": 1}
    assert metrics["formats"]["bytes"] == {"flac": 93_000_000, "mp3": 10_000_000, "m4a": 5_000_000}
    assert list(metrics["bitrate_bands"]) == list(BITRATE_BANDS)
    assert metrics["bitrate_bands"] == {
        "under_128": 1,
        "128_to_191": 1,
        "192_to_255": 0,
        "256_to_319": 0,
        "320_to_499": 1,
        "500_and_over": 2,
        "unknown": 1,
    }
    assert list(metrics["lengths"]) == list(LENGTH_BANDS)
    assert {band: count for band, count in metrics["lengths"].items() if count} == {
        "under_1_min": 1,
        "3_to_4_min": 1,
        "5_to_7_min": 1,
        "10_to_20_min": 1,
        "20_min_and_over": 1,
        "unknown": 1,
    }
    assert metrics["identification"] == {
        "fingerprinted": 4,
        "identified": 1,
        "unidentified": 5,
        "fingerprint_states": {"not_started": 2, "ready": 4},
        "identification_states": {"identified": 1, "not_started": 4, "unresolved": 1},
    }
    # The keep-current and the superseded cover decisions are not reviewed covers.
    assert metrics["covers"] == {
        "embedded": 1,
        "reviewed": 1,
        "with_cover": 2,
        "without_cover": 4,
        "unread": 0,
    }
    # "Rock" and "rock" are one genre; Hits (Pop, Rock, Pop) is a Pop album.
    assert metrics["genres"] == {
        "tracks": {"Rock": 3, "Pop": 2},
        "tracks_other": 0,
        "tracks_none": 1,
        "tracks_unread": 0,
        "albums": {"Pop": 1, "Rock": 1},
        "albums_other": 0,
        "albums_none": 0,
        "distinct": 2,
    }
    # The year comes from the date when the year tag is empty (1988-05-01).
    assert metrics["years"] == {
        "tracks": {"1975": 2, "1988": 1, "1991": 1, "2001": 1},
        "artists": {"1975": 1, "1988": 1, "1991": 1, "2001": 1},
        "unknown_tracks": 1,
    }
    assert metrics["decades"]["tracks"] == {"1970": 2, "1980": 1, "1990": 1, "2000": 1}
    assert metrics["decades"]["artists"] == {"1970": 1, "1980": 1, "1990": 1, "2000": 1}
    assert metrics["decades"]["albums"] == {"1970": 1, "1980": 1, "1990": 1, "2000": 1}
    assert metrics["proposals"]["review_states"] == {"approved": 1, "not_ready": 4, "required": 1}
    assert sum(metrics["proposals"]["pipeline"].values()) == 6
    # Two copies share one stored fingerprint; the anchor rows are no audio identity.
    assert metrics["duplicates"] == {"basis": "same_fingerprint", "groups": 1, "extra_copies": 1}
    assert metrics["integrity"] == {"attention": 1, "not_checked": 4, "pass": 1}
    assert metrics["tag_status"] == {"no_tags": 1, "ok": 5}
    # Every breakdown reconciles with the track count.
    for group in ("bitrate_bands", "lengths", "integrity", "tag_status"):
        assert sum(metrics[group].values()) == 6, group
    assert sum(metrics["formats"]["counts"].values()) == 6


def test_an_empty_library_and_one_without_saved_roots(engine: Engine, tmp_path: Path) -> None:
    with create_session_factory(engine)() as session:
        empty = compute_metrics(session, now=NOW)
    assert (empty.track_count, empty.album_count, empty.artist_count) == (0, 0, 0)
    assert empty.metrics["average_duration_seconds"] is None
    assert set(empty.metrics["bitrate_bands"].values()) == {0}

    seed_fixture(engine, tmp_path)
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM scan_roots"))
    with create_session_factory(engine)() as session:
        unscoped = compute_metrics(session, now=NOW)
    # Without a saved root every available, visible row counts (the one outside too).
    assert unscoped.track_count == 7 and unscoped.metrics["roots"] == 0


# ---- snapshots and changes -------------------------------------------------------------------
def test_snapshots_record_changes_between_their_journal_marks(
    engine: Engine, tmp_path: Path
) -> None:
    seed_fixture(engine, tmp_path)
    unchecked_journals(engine)
    clock = Clock()
    service = _service(engine, clock)

    first = service.take("daily")
    payload = first.row.payload or {}
    assert first.row.trigger == "daily" and first.row.local_date == "2026-11-08"
    assert first.row.utc_offset_minutes == -360
    assert payload["changes"] is None and payload["previous_id"] is None
    assert payload["totals"] == dict.fromkeys(CHANGE_KINDS, 0)
    assert payload["schema_version"] == 1 and first.row.schema_version == 1

    # One tag write in place, one moved file, one with an embedded cover; an aborted Apply.
    add_event(engine, "file_transaction_events", "file_apply", "INTENT_RECORDED", "a" * 32)
    add_event(engine, "file_transaction_events", "file_apply", "COMMITTED", "a" * 32)
    add_event(engine, "file_transaction_events", "file_apply", "TARGET_PROMOTED", "b" * 32)
    add_event(engine, "file_transaction_events", "file_apply", "COMMITTED", "b" * 32)
    cover_manifest = json.dumps({"manifest_document": json.dumps({"artwork": {"sha256": "x"}})})
    add_event(
        engine,
        "file_transaction_events",
        "file_apply",
        "RECOVERED_COMMITTED",
        "c" * 32,
        payload=cover_manifest,
    )
    add_event(engine, "file_transaction_events", "file_apply", "ABORTED", "d" * 32)
    add_event(engine, "file_transaction_events", "file_undo", "COMMITTED", "e" * 32)
    # A cover write and its Undo; a filename-only rename of two files, one rolled back.
    add_event(engine, "artwork_transaction_events", "artwork_apply", "COMMITTED", "f" * 32)
    add_event(engine, "artwork_transaction_events", "artwork_undo", "COMMITTED", "1" * 32)
    for _member in range(2):
        add_event(engine, "filename_rename_events", "filename_apply", "MEMBER_COMMITTED", "2" * 32)
    add_event(engine, "filename_rename_events", "filename_apply", "COMMITTED", "2" * 32)
    add_event(engine, "filename_rename_events", "filename_apply", "MEMBER_COMMITTED", "3" * 32)
    add_event(engine, "filename_rename_events", "filename_apply", "ROLLED_BACK", "3" * 32)
    # Two removals (a duplicate and a Library removal), one restore, a failed removal.
    add_event(engine, "duplicate_recovery_events", "duplicate_remove", "COMPLETED", "4" * 32)
    add_event(engine, "duplicate_recovery_events", "library_delete", "COMPLETED", "5" * 32)
    add_event(engine, "duplicate_recovery_events", "duplicate_restore", "COMPLETED", "6" * 32)
    add_event(engine, "duplicate_recovery_events", "duplicate_remove", "FAILED", "7" * 32)

    clock.advance(3_600)
    second = service.take("after_apply")
    changes = (second.row.payload or {})["changes"]
    assert changes["since_snapshot_id"] == first.row.id
    assert {kind: changes[kind] for kind in CHANGE_KINDS} == {
        "tags": 3,
        "moves_renames": 3,
        "covers": 2,
        "removals": 2,
        "restores": 1,
        "undos": 2,
    }
    assert (second.row.payload or {})["totals"] == {kind: changes[kind] for kind in CHANGE_KINDS}

    # Nothing new: no changes, the totals carried.
    clock.advance(60)
    third = service.take("manual")
    assert {kind: (third.row.payload or {})["changes"][kind] for kind in CHANGE_KINDS} == (
        dict.fromkeys(CHANGE_KINDS, 0)
    )
    assert (third.row.payload or {})["totals"]["tags"] == 3

    # A database restored from an older backup moves a journal back: no interval, totals kept.
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM duplicate_recovery_events"))
    clock.advance(60)
    fourth = service.take("manual")
    assert (fourth.row.payload or {})["changes"] is None
    assert (fourth.row.payload or {})["marks_reset"] is True
    assert (fourth.row.payload or {})["totals"]["removals"] == 2


# ---- retention --------------------------------------------------------------------------------
def _rows(days: int, per_day: int) -> list[tuple[int, datetime, str]]:
    rows = []
    for day in range(days):
        for slot in range(per_day):
            moment = NOW - timedelta(days=day, hours=slot * 3)
            rows.append((len(rows) + 1, moment, moment.astimezone(CENTRAL).date().isoformat()))
    return rows


def test_retention_keeps_everything_then_one_a_day_then_one_a_week() -> None:
    rows = _rows(days=1_000, per_day=3)
    by_id = {row_id: (moment, day) for row_id, moment, day in rows}
    doomed = set(retention_plan(rows, "standard", now=NOW))
    kept = [(row_id, *by_id[row_id]) for row_id in by_id if row_id not in doomed]

    recent = [item for item in kept if item[1] >= NOW - timedelta(days=90)]
    assert len(recent) == len([row for row in rows if row[1] >= NOW - timedelta(days=90)])
    daily = [
        item for item in kept if NOW - timedelta(days=730) <= item[1] < NOW - timedelta(days=90)
    ]
    days = [item[2] for item in daily]
    assert len(days) == len(set(days))
    # The kept one of a day is its last.
    for _row_id, moment, day in daily:
        assert moment == max(m for _i, m, d in rows if d == day and m < NOW - timedelta(days=90))
    weekly = [item for item in kept if item[1] < NOW - timedelta(days=730)]
    weeks = [datetime.fromisoformat(item[2]).isocalendar()[:2] for item in weekly]
    assert len(weeks) == len(set(weeks))
    assert 35 <= len(weekly) <= 42  # 270 days of weeks

    compact = set(retention_plan(rows, "compact", now=NOW))
    # Compact keeps one a week from a year on: more go (the boundary days may differ).
    assert len(compact) > len(doomed)
    assert retention_plan(rows, "keep_all", now=NOW) == []
    with pytest.raises(ValueError, match="Unknown"):
        retention_plan(rows, "forever", now=NOW)


def test_each_snapshot_thins_the_older_ones(engine: Engine) -> None:
    """Three snapshots a day for 200 days (written directly), then one taken now: the 90 recent
    days keep all three, the 110 days before keep their last one each."""

    with create_session_factory(engine)() as session:
        repository = LibraryStatisticsRepository(session)
        for day in range(1, 201):
            for slot in range(3):
                moment = NOW - timedelta(days=day, hours=slot * 4)
                repository.insert(
                    NewSnapshot(
                        taken_at=moment,
                        local_date=moment.astimezone(CENTRAL).date().isoformat(),
                        utc_offset_minutes=-360,
                        trigger="manual",
                        schema_version=1,
                        track_count=day,
                        album_count=0,
                        artist_count=0,
                        total_bytes=0,
                        total_duration_seconds=0.0,
                        compute_milliseconds=1,
                        payload={"metrics": {}, "changes": None, "totals": {}, "marks": {}},
                    )
                )
        session.commit()
    assert _count(engine) == 600
    clock = Clock()
    taken = _service(engine, clock).take("daily")
    assert taken.thinned > 0
    with create_session_factory(engine)() as session:
        rows = LibraryStatisticsRepository(session).retention_rows()
    cutoff = NOW - timedelta(days=90)
    recent = [row for row in rows if row[1] >= cutoff]
    older = [row for row in rows if row[1] < cutoff]
    expected = sum(
        1
        for day in range(1, 201)
        for slot in range(3)
        if NOW - timedelta(days=day, hours=slot * 4) >= cutoff
    )
    assert len(recent) == expected + 1  # and today's snapshot
    assert len({day for _id, _moment, day in older}) == len(older)
    assert _count(engine) == 600 + 1 - taken.thinned
    assert _service(engine, clock, retention="keep_all").thin() == 0
    assert _service(engine, clock, retention="compact").thin() > 0


# ---- the monitor ------------------------------------------------------------------------------
def test_the_first_look_of_each_day_takes_the_daily_snapshot(engine: Engine) -> None:
    clock = Clock()
    service = _service(engine, clock)
    monitor = _monitor(service, clock)

    assert monitor.step() == "daily"
    assert monitor.step() is None
    clock.advance(3 * 3_600)  # the same local day (Central time)
    assert monitor.step() is None
    clock.advance(9 * 3_600)  # past local midnight
    assert monitor.step() == "daily"
    assert _count(engine) == 2


def test_a_completed_scan_takes_a_snapshot(engine: Engine) -> None:
    clock = Clock()
    service = _service(engine, clock)
    monitor = _monitor(service, clock)
    assert monitor.step() == "daily"

    add_scan_job(engine, "2026-11-08 19:00:00.000000", status="cancelled")
    assert monitor.step() is None
    add_scan_job(engine, "2026-11-08 19:30:00.000000")
    assert monitor.step() == "after_scan"
    assert monitor.step() is None


def test_a_burst_of_applies_yields_one_snapshot_once_quiet(engine: Engine) -> None:
    unchecked_journals(engine)
    clock = Clock()
    service = _service(engine, clock)
    busy = {"writes": False}
    monitor = _monitor(service, clock, busy=lambda: busy["writes"])
    assert monitor.step() == "daily"

    # Ten applies, one every 90 s: each look sees the journal move and waits again.
    for index in range(10):
        add_event(engine, "file_transaction_events", "file_apply", "COMMITTED", f"{index:032x}")
        clock.advance(90)
        assert monitor.step() is None
    clock.advance(200)
    assert monitor.step() is None  # quiet for 200 s only
    assert 0.5 <= monitor._next_wait() <= 100.05  # the rest of the quiet time
    busy["writes"] = True
    clock.advance(200)
    assert monitor.step() is None  # quiet long enough, but a write runs
    assert monitor._next_wait() == monitor.poll_seconds  # no fast polling while it runs
    busy["writes"] = False
    assert monitor.step() == "after_apply"
    assert monitor.step() is None
    assert _count(engine) == 2
    with create_session_factory(engine)() as session:
        latest = LibraryStatisticsRepository(session).latest(payload=True)
    assert latest is not None and (latest.payload or {})["changes"]["tags"] == 10


def test_no_snapshot_without_the_writer_and_failures_are_reported(engine: Engine) -> None:
    clock = Clock()
    service = _service(engine, clock)
    writer = {"ready": False}
    reports: list[str] = []
    monitor = _monitor(service, clock, can_write=lambda: writer["ready"], reports=reports)
    assert monitor.step() is None
    assert _count(engine) == 0

    writer["ready"] = True

    def refused(_trigger: str, **_options: Any) -> Any:
        raise WriterLeaseUnavailableError("writer_lease_unavailable: another process writes")

    original = service.take
    service.take = refused  # type: ignore[method-assign]
    assert monitor.step() is None
    assert monitor.step() is None
    assert len(reports) == 1 and "writer_lease_unavailable" in reports[0]
    assert monitor.document()["last_error"] is not None
    service.take = original  # type: ignore[method-assign]
    assert monitor.step() == "daily"
    assert monitor.document()["last_error"] is None


def test_a_process_without_the_lease_writes_no_snapshot(engine: Engine) -> None:
    """A guarded process (a second server, a desktop) that does not hold the lease: its monitor
    takes nothing, and a snapshot write it attempts anyway is refused by the lease's guard."""

    holder = WriterLease(engine, kind="automation API server", heartbeat_seconds=3_600)
    assert holder.start()
    second = create_database(Path(str(engine.url.database)))
    lease = WriterLease(second, kind="desktop app", acquire_in_background=False)
    try:
        assert not lease.start()
        clock = Clock()
        service = _service(second, clock)
        monitor = _monitor(service, clock, can_write=lambda: lease.held)
        assert monitor.step() is None
        with pytest.raises(WriterLeaseUnavailableError):
            service.take("manual")
        assert _count(engine) == 0
    finally:
        lease.stop()
        second.dispose()
        holder.stop()


def test_the_monitor_thread_starts_and_stops(engine: Engine) -> None:
    clock = Clock()
    service = _service(engine, clock)
    monitor = LibraryStatisticsMonitor(
        service, can_write=lambda: True, poll_seconds=0.05, start_delay_seconds=0.0
    )
    monitor.start()
    try:
        deadline = datetime.now(UTC) + timedelta(seconds=10)
        while monitor.snapshots_taken == 0 and datetime.now(UTC) < deadline:
            monitor.notify()
            time.sleep(0.05)
        assert monitor.snapshots_taken == 1 and monitor.running
    finally:
        monitor.stop()
    assert not monitor.running
    assert monitor.document()["last_trigger"] == "daily"


def test_the_desktop_takes_snapshots_only_while_it_writes(engine: Engine) -> None:
    from types import SimpleNamespace

    from beatneat.ui.app import start_library_statistics

    factory = create_session_factory(engine)
    writer = SimpleNamespace(state="read_only")
    assert start_library_statistics(factory, writer, safe_mode=True) is None
    monitor = start_library_statistics(factory, writer, safe_mode=False)
    assert monitor is not None
    try:
        assert monitor.running and monitor.start_delay_seconds > 0
        assert monitor.step() is None  # a read-only window takes none
        assert _count(engine) == 0
        writer.state = "ready"
        assert monitor.step() == "daily"
        assert _count(engine) == 1
    finally:
        monitor.stop()
    assert not monitor.running
