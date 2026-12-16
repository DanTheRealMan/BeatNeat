"""0.8.64: Read all plays again on its own.

* ``plex_plays_read_all_again``: only when the owner chooses it, every week or every month (the
  default). The writer checks in the nightly window (02:00 to 06:30 local time). A temporary
  failure can try again the next night. A refusal of the first history listing waits until the
  next configured period.
* A week or a month counts by calendar date from the night of the last full re-read that
  replaced the plays (a month from the 31st ends on the next month's last day); a night the
  computer missed runs on the next one.
* The two-listing rule is unchanged: the plays are replaced only when both full lists were
  complete and alike; otherwise they are kept and the reason is recorded.
* Every full re-read, automatic or chosen, records when it ended and its result in the plays
  cache; the status reports it with the schedule and the next night.

Fake Plex server and synthetic names only.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.plex_plays_support import FakePlex, FakeTrack, lock_cache
from tests.unit.application.test_v0864_plex_plays_confirmed import _two_plays
from tests.unit.application.test_v0864_plex_plays_library import PLEX_ROOT, _read

from beatneat.application.plex_integration import PlexPathMapper
from beatneat.application.plex_plays import (
    KEPT_CHANGED,
    KEPT_REFUSED,
    NIGHT_ENDS,
    NIGHT_STARTS,
    PlexPlaysKeeper,
    PlexPlaysSetup,
    next_read_all_again,
    night_of,
    read_all_again_due,
    read_all_again_due_on,
)
from beatneat.db import sqlite_library
from beatneat.db.plex_plays import STORE_NAME, PlexPlaysStore, PlexReadAllAgain

ZONE = timezone(timedelta(hours=-6))


def at(year: int, month: int, day: int, hour: int = 3, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=ZONE)


def _record(
    replaced: datetime | None = None, *, tried: str | None = None, result: str = "replaced"
) -> PlexReadAllAgain:
    stamp = None if replaced is None else replaced.astimezone(UTC).isoformat(timespec="seconds")
    return PlexReadAllAgain(
        "config-1",
        replaced_at=stamp,
        finished_at=stamp,
        result=result if replaced is not None else "",
        message="",
        dropped=0,
        automatic=False,
        tried_on=tried,
    )


def _setup(plex: FakePlex, tmp_path: Path) -> PlexPlaysSetup:
    return PlexPlaysSetup(
        "config-1", "7", plex.client(), PlexPathMapper(str(tmp_path / "Music"), PLEX_ROOT)
    )


# ---- when it is due ------------------------------------------------------------------------------
def test_the_night_window_runs_from_two_to_half_past_six_local() -> None:
    assert (NIGHT_STARTS.hour, NIGHT_STARTS.minute, NIGHT_ENDS.hour, NIGHT_ENDS.minute) == (
        2,
        0,
        6,
        30,
    )
    assert night_of(at(2027, 1, 4, 1, 59)) is None
    assert night_of(at(2027, 1, 4, 2, 0)) == date(2027, 1, 4)
    assert night_of(at(2027, 1, 4, 6, 29)) == date(2027, 1, 4)
    assert night_of(at(2027, 1, 4, 6, 30)) is None
    assert night_of(at(2027, 1, 4, 23, 0)) is None
    # The window is local: 09:00 UTC is 03:00 here.
    assert night_of(datetime(2027, 1, 4, 9, tzinfo=UTC).astimezone(ZONE)) == date(2027, 1, 4)


def test_the_due_night_counts_weeks_and_months_by_calendar_date() -> None:
    # A week: the same weekday a week on, across the year's end too.
    assert read_all_again_due_on("weekly", at(2027, 1, 3), ZONE) == date(2027, 1, 10)
    assert read_all_again_due_on("weekly", at(2026, 12, 29), ZONE) == date(2027, 1, 5)
    # A month: the same day next month; the 31st becomes the next month's last day.
    assert read_all_again_due_on("monthly", at(2027, 1, 31), ZONE) == date(2027, 2, 28)
    assert read_all_again_due_on("monthly", at(2028, 1, 31), ZONE) == date(2028, 2, 29)
    assert read_all_again_due_on("monthly", at(2027, 3, 31), ZONE) == date(2027, 4, 30)
    assert read_all_again_due_on("monthly", at(2026, 12, 15), ZONE) == date(2027, 1, 15)
    # A re-read chosen in the evening counts for its own local date (stored in UTC).
    evening = datetime(2027, 1, 4, 4, 30, tzinfo=UTC)  # 22:30 on the 3rd here
    assert read_all_again_due_on("weekly", evening, ZONE) == date(2027, 1, 10)
    # Never replaced: due at once; only when chosen: never.
    assert read_all_again_due_on("monthly", None, ZONE) == date.min
    assert read_all_again_due_on("manual", at(2027, 1, 3), ZONE) is None
    assert read_all_again_due_on("manual", None, ZONE) is None
    for finished, expected in (
        ("2026-12-12T05:59:00+00:00", date(2027, 1, 11)),
        ("2026-12-12T06:01:00+00:00", date(2027, 1, 12)),
    ):
        refused = replace(_record(), finished_at=finished, result="kept", reason="refused")
        night = at(expected.year, expected.month, expected.day)
        assert next_read_all_again("monthly", refused, at(2027, 1, 10)) == expected
        assert not read_all_again_due("monthly", refused, night - timedelta(days=1))
        assert read_all_again_due("monthly", refused, night)


def test_it_is_due_only_in_the_window_once_a_night_and_a_missed_night_runs_next() -> None:
    weekly = _record(at(2027, 1, 3))
    assert not read_all_again_due("weekly", weekly, at(2027, 1, 9, 3))  # six days on
    assert not read_all_again_due("weekly", weekly, at(2027, 1, 10, 1))  # before the window
    assert read_all_again_due("weekly", weekly, at(2027, 1, 10, 2))  # the due night
    assert not read_all_again_due("weekly", weekly, at(2027, 1, 10, 7))  # the window ended
    # The computer was off on the 10th: the next night it runs.
    assert read_all_again_due("weekly", weekly, at(2027, 1, 12, 4))
    # Tried tonight (it could not run): not again tonight, again the next night.
    tried = replace(weekly, tried_on="2027-01-10")
    assert not read_all_again_due("weekly", tried, at(2027, 1, 10, 5))
    assert read_all_again_due("weekly", tried, at(2027, 1, 11, 2))
    # A month across the month's end, and a missed last day.
    monthly = _record(at(2027, 1, 31))
    assert not read_all_again_due("monthly", monthly, at(2027, 2, 27, 3))
    assert read_all_again_due("monthly", monthly, at(2027, 2, 28, 3))
    assert read_all_again_due("monthly", monthly, at(2027, 3, 1, 3))
    # Kept or failed since: the last replaced night still counts, so it stays due.
    kept = replace(monthly, result="kept", tried_on="2027-02-28")
    assert not read_all_again_due("monthly", kept, at(2027, 2, 28, 5))
    assert read_all_again_due("monthly", kept, at(2027, 3, 1, 3))
    # Never: the first night; only when chosen: never.
    assert read_all_again_due("monthly", None, at(2027, 1, 1, 3))
    assert read_all_again_due("weekly", _record(None), at(2027, 1, 1, 3))
    assert not read_all_again_due("manual", None, at(2027, 1, 1, 3))
    assert not read_all_again_due("manual", monthly, at(2027, 6, 1, 3))


def test_the_next_night_it_runs() -> None:
    weekly = _record(at(2027, 1, 3))
    assert next_read_all_again("weekly", weekly, at(2027, 1, 5, 12)) == date(2027, 1, 10)
    # Due already: tonight while the window is ahead or open, else the next night.
    assert next_read_all_again("monthly", None, at(2027, 1, 10, 1)) == date(2027, 1, 10)
    assert next_read_all_again("monthly", None, at(2027, 1, 10, 4)) == date(2027, 1, 10)
    assert next_read_all_again("monthly", None, at(2027, 1, 10, 12)) == date(2027, 1, 11)
    # Tried tonight: the next night.
    tried = _record(None, tried="2027-01-10")
    assert next_read_all_again("monthly", tried, at(2027, 1, 10, 4)) == date(2027, 1, 11)
    assert next_read_all_again("manual", weekly, at(2027, 1, 5, 12)) is None


# ---- what the cache records ----------------------------------------------------------------------
def test_released_cache_accepts_the_new_full_read_pause(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    before = PlexPlaysStore(cache)
    before.record_read_all_again("config-1", result="kept")
    with closing(sqlite_library.connect(before.path)) as db:
        db.execute("ALTER TABLE read_all_again DROP COLUMN paused")
    store = PlexPlaysStore(cache)
    released = store.read_all_again("config-1")
    assert released is not None and not released.paused
    with closing(sqlite_library.connect(before.path)) as db:
        assert "paused" not in {row[1] for row in db.execute("PRAGMA table_info(read_all_again)")}
    assert not store.pause_read_all_again("config-1", "tester", None)
    assert store.claim("tester", 60)
    assert store.pause_read_all_again("config-1", "tester", None)
    paused = store.read_all_again("config-1")
    assert paused is not None and paused.paused and paused.result == "kept"


def test_the_cache_records_each_full_reread_and_the_night_it_was_tried(tmp_path: Path) -> None:
    store = PlexPlaysStore(tmp_path / "cache")
    assert store.read_all_again("config-1") is None
    store.mark_read_all_again_tried("config-1", date(2027, 1, 10))
    store.record_read_all_again(
        "config-1", result="kept", message=KEPT_CHANGED, automatic=True, now=1_800_000_000
    )
    kept = store.read_all_again("config-1")
    assert kept is not None and kept.result == "kept" and kept.message == KEPT_CHANGED
    assert kept.automatic and kept.tried_on == "2027-01-10" and kept.replaced_at is None
    assert kept.finished_at == "2027-01-15T08:00:00+00:00"
    store.record_read_all_again("config-1", result="replaced", dropped=2, now=1_800_003_600)
    replaced = store.read_all_again("config-1")
    assert replaced is not None and replaced.result == "replaced" and replaced.dropped == 2
    assert replaced.replaced_at == replaced.finished_at == "2027-01-15T09:00:00+00:00"
    assert not replaced.automatic and replaced.tried_on == "2027-01-10"
    assert replaced.replaced == datetime(2027, 1, 15, 9, tzinfo=UTC)
    store.record_read_all_again(
        "config-1", result="failed", message="No answer.", now=1_800_007_200
    )
    failed = store.read_all_again("config-1")
    assert failed is not None and failed.result == "failed" and failed.message == "No answer."
    assert failed.replaced_at == "2027-01-15T09:00:00+00:00" and failed.dropped == 0
    assert store.read_all_again("config-2") is None


def test_a_cache_from_before_keeps_reading_and_gains_the_record(tmp_path: Path) -> None:
    plex = _two_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    with closing(sqlite3.connect(tmp_path / "cache" / STORE_NAME)) as db, db:
        db.execute("DROP TABLE read_all_again")
    older = PlexPlaysStore(tmp_path / "cache")
    assert older.read_all_again("config-1") is None
    assert older.published("config-1") is not None
    older.record_read_all_again("config-1", result="kept", message=KEPT_CHANGED)
    found = older.read_all_again("config-1")
    assert found is not None and found.result == "kept"


def test_each_full_reread_records_its_result_and_a_plain_read_none(tmp_path: Path) -> None:
    plex = _two_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    assert store.read_all_again("config-1") is None
    # Two lists that differ: kept, with the reason; nothing replaced yet.
    plex.changing = frozenset({2})
    assert _read(plex, tmp_path, store, again=True)["status"] == "kept"
    kept = store.read_all_again("config-1")
    assert kept is not None and (kept.result, kept.message) == ("kept", KEPT_CHANGED)
    assert kept.replaced_at is None and not kept.automatic
    # Two lists alike: replaced, with the plays dropped (the schedule's own is automatic).
    plex.changing, plex.hidden = frozenset(), frozenset({2})
    result = _read(plex, tmp_path, store, again=True, automatic=True)
    assert result["status"] == "read" and result["dropped_plays"] == 1
    replaced = store.read_all_again("config-1")
    assert replaced is not None and replaced.result == "replaced" and replaced.dropped == 1
    assert replaced.automatic and replaced.replaced_at is not None
    # The history refused: kept, and the last replaced time stays.
    plex.refuse_history = 403
    assert _read(plex, tmp_path, store, again=True)["status"] == "kept"
    refused = store.read_all_again("config-1")
    assert refused is not None and refused.message == KEPT_REFUSED
    assert refused.replaced_at == replaced.replaced_at
    plex.refuse_history = None
    # Stopped, and failed (the server gave no identity): recorded too.
    assert _read(plex, tmp_path, store, again=True, is_cancelled=lambda: True)["status"] == (
        "stopped"
    )
    stopped = store.read_all_again("config-1")
    assert stopped is not None and stopped.result == "stopped"
    plex.machine = ""
    failed_read = _read(plex, tmp_path, store, again=True)
    assert failed_read["status"] == "failed"
    failed = store.read_all_again("config-1")
    assert failed is not None and failed.result == "failed"
    assert failed.message == failed_read["message"]
    assert failed.replaced_at == replaced.replaced_at
    # Another process reading: nothing ran, nothing recorded.
    PlexPlaysStore(tmp_path / "cache").claim("another", 600)
    assert _read(plex, tmp_path, store, again=True)["status"] == "busy"
    assert store.read_all_again("config-1") == failed


# ---- the schedule --------------------------------------------------------------------------------
def _tick(keeper: PlexPlaysKeeper, plex: FakePlex, tmp_path: Path, **keywords: Any) -> None:
    keywords.setdefault("read_all_again", lambda: "monthly")
    keywords.setdefault("writer", lambda: True)
    keywords.setdefault("paused", lambda: False)
    paused = keywords.pop("paused")
    keeper._tick(lambda: _setup(plex, tmp_path), lambda: "config-1", paused, **keywords)
    assert keeper.wait(60)


def test_the_writer_reads_all_again_in_the_window_once_a_night(tmp_path: Path) -> None:
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    store = keeper.store
    assert _read(plex, tmp_path, store)["status"] == "read"  # the daily read is fresh
    plex.hidden = frozenset({2})
    requests = len(plex.requests)
    # Tonight: the cache stamps the re-read with the real clock, so the nights are real ones.
    today = datetime.now(ZONE).date()
    night = datetime.combine(today, time(3), ZONE)
    # Not the writer, outside the window, paused or only when chosen: nothing.
    _tick(keeper, plex, tmp_path, writer=lambda: False, now=night)
    _tick(keeper, plex, tmp_path, now=night.replace(hour=12))
    _tick(keeper, plex, tmp_path, paused=lambda: True, now=night)
    _tick(keeper, plex, tmp_path, read_all_again=lambda: "manual", now=night)
    assert len(plex.requests) == requests and store.read_all_again("config-1") is None
    # The writer, in the window, never re-read: it reads all again (two full lists).
    _tick(keeper, plex, tmp_path, now=night)
    record = store.read_all_again("config-1")
    assert record is not None and record.result == "replaced" and record.automatic
    assert record.dropped == 1 and record.tried_on == today.isoformat()
    status = keeper.status("config-1")
    assert status["last_attempt"]["again"] and status["plays_dropped"] == 1
    # Replaced: not due again tonight, nor the next night (a month from tonight).
    requests = len(plex.requests)
    _tick(keeper, plex, tmp_path, now=night.replace(hour=4))
    _tick(keeper, plex, tmp_path, now=night + timedelta(days=1))
    assert len(plex.requests) == requests
    following = keeper.status("config-1", now=night)["read_all_again"]["next_night"]
    assert following == read_all_again_due_on("monthly", record.replaced, ZONE).isoformat()


def test_one_that_could_not_run_tries_again_the_next_night_not_in_a_loop(tmp_path: Path) -> None:
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    store = keeper.store
    assert _read(plex, tmp_path, store)["status"] == "read"
    plex.changing = frozenset({2})  # The second history listing differs this night.
    _tick(keeper, plex, tmp_path, now=at(2027, 1, 10, 3))
    record = store.read_all_again("config-1")
    assert record is not None and (record.result, record.message) == ("kept", KEPT_CHANGED)
    assert record.tried_on == "2027-01-10"
    requests = len(plex.requests)
    for hour in (4, 5, 6):
        _tick(keeper, plex, tmp_path, now=at(2027, 1, 10, hour))
    assert len(plex.requests) == requests
    # A restarted program (a new keeper) does not try again tonight either.
    _tick(PlexPlaysKeeper(tmp_path / "cache"), plex, tmp_path, now=at(2027, 1, 10, 5))
    assert len(plex.requests) == requests
    # The next night it tries again, and replaces the plays once both lists agree.
    plex.changing = frozenset()
    _tick(keeper, plex, tmp_path, now=at(2027, 1, 11, 2, 30))
    record = store.read_all_again("config-1")
    assert record is not None and record.result == "replaced" and record.tried_on == "2027-01-11"


def test_plex_unreachable_counts_as_tonights_try(tmp_path: Path) -> None:
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"
    opened: list[int] = []

    def unreachable() -> PlexPlaysSetup:
        opened.append(1)
        raise OSError("Plex did not answer.")

    for hour in (3, 4):
        keeper._tick(
            unreachable,
            lambda: "config-1",
            lambda: False,
            read_all_again=lambda: "weekly",
            writer=lambda: True,
            now=at(2027, 1, 10, hour),
        )
    assert opened == [1]
    record = keeper.store.read_all_again("config-1")
    assert record is not None and record.result == "failed" and record.automatic
    assert record.message == "Plex did not answer." and record.tried_on == "2027-01-10"


def test_another_read_running_leaves_the_night_untried(tmp_path: Path) -> None:
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"
    other = PlexPlaysStore(tmp_path / "cache")
    assert other.claim("another", 600)
    _tick(keeper, plex, tmp_path, now=at(2027, 1, 10, 3))
    assert keeper.store.read_all_again("config-1") is None
    other.release("another")
    # The next check (an hour later) reads all again.
    _tick(keeper, plex, tmp_path, now=at(2027, 1, 10, 4))
    record = keeper.store.read_all_again("config-1")
    assert record is not None and record.result == "replaced" and record.tried_on == "2027-01-10"


def test_the_status_reports_the_schedule_the_last_full_reread_and_the_next_night(
    tmp_path: Path,
) -> None:
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    noon = at(2027, 1, 10, 12)
    before = keeper.status("config-1", schedule="monthly", now=noon)["read_all_again"]
    assert before == {
        "schedule": "monthly",
        "last": None,
        "replaced_at": None,
        "next_night": "2027-01-11",
        # Review T1011f: the record could be read.
        "record_unreadable": False,
        "paused": False,
    }
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"
    plex.changing = frozenset({2})
    assert _read(plex, tmp_path, keeper.store, again=True)["status"] == "kept"
    document = keeper.status("config-1", schedule="weekly", now=noon)["read_all_again"]
    last = document["last"]
    assert last["result"] == "kept" and last["message"] == KEPT_CHANGED
    assert last["dropped"] == 0 and not last["automatic"] and last["finished_at"]
    assert last["ago"] == "just now"
    assert document["replaced_at"] is None and document["next_night"] == "2027-01-11"
    manual = keeper.status("config-1", schedule="manual", now=noon)["read_all_again"]
    assert manual["schedule"] == "manual" and manual["next_night"] is None
    # Without a schedule given (a caller that does not know the setting): the default.
    assert keeper.status("config-1")["read_all_again"]["schedule"] == "monthly"
    assert "read_all_again" not in keeper.status(None)


def test_a_track_list_is_still_read_with_the_full_reread(tmp_path: Path) -> None:
    # The automatic one is a whole read: the track list too (the daily read's work as well).
    plex = FakePlex(tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"], plays=3)])
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    # 0.8.64: the cache exists before the night, as it does once Plex plays were read. Built
    # by the night's first two writes at once (the read's claim and the night marked tried,
    # each a series of commits flushed to disk), the claim once waited out the cache's 10 s
    # lock timeout under the matrix's disk load (0864k: 17 s), and the read ended before Plex
    # was asked. Releasing no claim writes nothing else.
    keeper.store.release("nobody")
    _tick(keeper, plex, tmp_path, now=at(2027, 1, 10, 3))
    assert plex.paths("/library/sections/") and plex.paths("/history/all"), keeper._last
    record = keeper.store.read_all_again("config-1")
    assert record is not None and record.result == "replaced"
    published = keeper.store.published("config-1")
    assert published is not None and published.tracks == 1


def test_an_unreadable_cache_is_tried_again_at_the_next_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The cache can't be read (locked by another program past the timeout; review T1011g: a
    # damaged file is set aside instead): it is not taken as never re-read, so no full re-read
    # starts. Review T1011f: the daily read is still tried, once a check, and fails at its
    # claim before Plex is asked (its failure is recorded); the status still answers.
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"
    requests = len(plex.requests)
    lock_cache(keeper.store, monkeypatch)
    with pytest.raises(sqlite3.Error):
        keeper.store.read_all_again("config-1")
    opened: list[int] = []

    def opener() -> PlexPlaysSetup:
        opened.append(1)
        return _setup(plex, tmp_path)

    for hour in (3, 4):
        keeper._tick(
            opener,
            lambda: "config-1",
            lambda: False,
            read_all_again=lambda: "monthly",
            writer=lambda: True,
            now=at(2027, 1, 10, hour),
        )
    assert keeper.wait(60) and opened == [1, 1] and len(plex.requests) == requests
    status = keeper.status("config-1", schedule="monthly")
    assert status["last_attempt"]["status"] == "failed" and not status["last_attempt"]["again"]
    again = status["read_all_again"]
    assert again["schedule"] == "monthly" and again["last"] is None
    assert again["record_unreadable"] is True
