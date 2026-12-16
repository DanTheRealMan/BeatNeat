"""0.8.64 (review T1011f, and the played-in review's M2 and M3 on this branch).

* **An unreadable plays cache is neither a first read nor an empty result.** The store's
  Library facet, one track's facts and the status summary raise ``PlexPlaysUnreadable`` when
  the cache can't be read; a missing cache is still "no read". A track's details say Plex's
  plays couldn't be read, the Library's Plex filter raises instead of matching nothing, and the
  status says the cache can't be read (``cache_unreadable``, no ``due``) and that the record of
  Read all plays again can't be read.
* **Read plays from Plex now always ends with an outcome.** A claim the cache can't take is a
  failed read with a plain message; a worker that fails unexpectedly still leaves its outcome,
  and a Read all plays again records it too.
* **A Read all plays again that can never finish on this server** (Plex's answer doesn't show
  its whole history, an entry without its id, or a refused history) waits for the next week or
  month of the setting; a busy server or a failure tries again the next night.
* **An unreadable cache no longer skips the daily read silently**: the hourly check tries it,
  and its failure is recorded (once a check, never a loop, never a full re-read).
* **The daily read records whether Plex's history pages named their total** (``totalSize``).
* **Cancel** stops a running Read all plays again between pages: nothing is published, the
  plays already read stay, and the outcome is recorded as cancelled.

A fake Plex server, synthetic names and synthetic non-SQLite bytes only.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
from tests.unit.application.plex_plays_support import FakeHistory, FakePlex, FakeTrack
from tests.unit.application.plex_plays_support import lock_cache as _locked
from tests.unit.application.test_v0864_plex_plays_confirmed import _two_plays
from tests.unit.application.test_v0864_plex_plays_library import DAY, NOW, PLEX_ROOT, _read
from tests.unit.application.test_v0864_plex_plays_read_all_again import ZONE, at
from tests.unit.db.test_library_plex_facet import _count, _key, _library, _publish, _record

from beatneat.application import plex_plays
from beatneat.application.plex_integration import PlexPathMapper
from beatneat.application.plex_plays import (
    CACHE_SET_ASIDE,
    CACHE_UNREADABLE,
    KEPT_CHANGED,
    KEPT_REASONS,
    KEPT_UNPROVEN,
    READ_ALL_AGAIN_CANCELLED,
    PlexPlaysKeeper,
    PlexPlaysSetup,
    next_read_all_again,
    read_all_again_due,
)
from beatneat.db.plex_plays import (
    PlexPlaysItem,
    PlexPlaysStore,
    PlexPlaysUnreadable,
    PlexReadAllAgain,
)
from beatneat.domain.library import LibraryBrowse, LibraryPlexSource
from beatneat.ui.library_track_evidence import TrackEvidenceRequest, read_track_evidence

CORRUPT = b"synthetic non-SQLite bytes"
SECONDS = 60
HISTORY = "/status/sessions/history/all"


@contextmanager
def _unreadable(store: PlexPlaysStore) -> Iterator[None]:
    """The cache file replaced by bytes that are not a database, then put back."""

    original = store.path.read_bytes()
    store.path.write_bytes(CORRUPT)
    try:
        yield
    finally:
        store.path.write_bytes(original)


def _setup(plex: FakePlex, tmp_path: Path) -> PlexPlaysSetup:
    return PlexPlaysSetup(
        "config-1", "7", plex.client(), PlexPathMapper(str(tmp_path / "Music"), PLEX_ROOT)
    )


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


# ---- M2: an unreadable cache is not "no read" ----------------------------------------------------
def test_the_store_says_the_cache_is_unreadable_not_empty(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    store = PlexPlaysStore(cache)
    # No cache file yet: no read (as before).
    assert store.library_document("known", "played") == (None, "[]")
    assert store.track("known", "k") is None and store.summary("known") is None
    _publish(cache, [PlexPlaysItem("1", 0, "k", 3)], [])
    assert store.summary("known") is not None and store.track("known", "k") is not None
    with _unreadable(store):
        lookups = (
            lambda: store.library_document("known", "played"),
            lambda: store.library_paths("known", "matched"),
            lambda: store.track("known", "k"),
            lambda: store.summary("known"),
        )
        for lookup in lookups:
            with pytest.raises(PlexPlaysUnreadable, match="not a database"):
                lookup()
    # The cache read again: as it was.
    facts = store.track("known", "k")
    assert facts is not None and facts.matched


# Codex T1016f probe (adapted: a local constant, the store's own cache path).
def test_library_reports_unreadable_plex_track_details(tmp_path: Path) -> None:
    factory, (track,) = _library(tmp_path, ("Example.mp3",))
    cache = tmp_path / "cache"
    request = TrackEvidenceRequest(
        _record(factory, track), 0, 30, LibraryPlexSource(cache, "known")
    )
    missing = read_track_evidence(factory, request).plex
    _publish(cache, [PlexPlaysItem("1", 0, _key(track), 3)], [])
    store = PlexPlaysStore(cache)
    healthy = read_track_evidence(factory, request).plex
    assert ("Plex match", "In Plex") in {(label, value) for label, value, _ in healthy}
    original = store.path.read_bytes()
    store.path.write_bytes(CORRUPT)
    try:
        unreadable = read_track_evidence(factory, request).plex
    finally:
        store.path.write_bytes(original)
    assert read_track_evidence(factory, request).plex == healthy
    assert unreadable != missing, unreadable
    # In words: Plex's plays couldn't be read (not "Not read from Plex yet").
    assert [(label, value) for label, value, _tip in unreadable] == [
        ("Plex", "Plex's plays couldn't be read just now")
    ]
    assert [value for _label, value, _tip in missing] == ["Not read from Plex yet"]


# Codex T1016f probe, one expectation changed on purpose: the repository's count raises
# ``PlexPlaysUnreadable`` to its caller (the Library list shows the problem; an automation call
# is refused with it), since an integer count has no value that says "unknown".
def test_library_plex_facet_does_not_report_a_false_empty_match(tmp_path: Path) -> None:
    factory, (track,) = _library(tmp_path, ("Example.mp3",))
    cache = tmp_path / "cache"
    browse = LibraryBrowse(plex="matched", plex_source=LibraryPlexSource(cache, "known"))
    empty = _count(factory, browse)
    _publish(cache, [PlexPlaysItem("1", 0, _key(track), 3)], [])
    store = PlexPlaysStore(cache)
    assert empty == 0 and _count(factory, browse) == 1
    original = store.path.read_bytes()
    store.path.write_bytes(CORRUPT)
    try:
        with pytest.raises(PlexPlaysUnreadable):
            _count(factory, browse)
    finally:
        store.path.write_bytes(original)
    assert _count(factory, browse) == 1


def test_the_status_says_the_cache_cannot_be_read(tmp_path: Path) -> None:
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    noon = at(2027, 1, 10, 12)
    never = keeper.status("config-1", schedule="monthly", now=noon)
    assert never["cache_unreadable"] is False and never["due"] is True
    assert never["read_all_again"]["record_unreadable"] is False
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"
    healthy = keeper.status("config-1", schedule="monthly", now=noon)
    assert healthy["cache_unreadable"] is False and healthy["tracks"] == 1
    with _unreadable(keeper.store):
        unreadable = keeper.status("config-1", schedule="monthly", now=noon)
    # Neither a first read (due, never read) nor an empty one: the cache can't be read.
    assert unreadable["cache_unreadable"] is True
    assert unreadable["due"] is None and unreadable["read_at"] is None
    assert "tracks" not in unreadable
    again = unreadable["read_all_again"]
    assert again["record_unreadable"] is True
    # No next night from a record that can't be read (it would say "tonight").
    assert again["last"] is None and again["next_night"] is None
    assert again["schedule"] == "monthly"
    assert (
        keeper.status("config-1", schedule="monthly", now=noon)["read_key"] == (healthy["read_key"])
    )


# ---- M3: Read plays from Plex now always ends with an outcome -----------------------------------
def test_a_claim_the_cache_cannot_take_is_a_failed_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex = _two_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    _locked(store, monkeypatch)
    for again in (False, True):
        result = _read(plex, tmp_path, store, again=again)
        assert result == {"status": "failed", "message": CACHE_UNREADABLE}
    assert plex.requests == []  # Plex is never asked


def test_a_failed_claim_of_read_all_plays_again_is_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex = _two_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"

    def locked(*_args: Any, **_kwargs: Any) -> bool:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, "claim", locked)
    result = _read(plex, tmp_path, store, again=True)
    assert result == {"status": "failed", "message": CACHE_UNREADABLE}
    record = store.read_all_again("config-1")
    assert record is not None and (record.result, record.message) == ("failed", CACHE_UNREADABLE)


def test_the_worker_always_leaves_its_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    errors: list[BaseException | None] = []
    monkeypatch.setattr(threading, "excepthook", lambda args: errors.append(args.exc_value))

    def broken(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("Synthetic   failure\nin the read")

    monkeypatch.setattr(plex_plays, "read_plex_plays", broken)
    started = keeper.read_now(lambda: _setup(_two_plays(), tmp_path), again=True)
    assert started["status"] == "started" and keeper.wait(SECONDS)
    last = keeper.status("config-1")["last_attempt"]
    assert not errors, errors
    assert last["status"] == "failed" and last["message"] == "Synthetic failure in the read"
    assert last["again"] is True and last["finished_at"]
    # A Read all plays again records its outcome too.
    record = keeper.store.read_all_again("config-1")
    assert record is not None and record.result == "failed" and not record.automatic


def test_a_manual_read_from_an_unreadable_cache_ends_failed(tmp_path: Path) -> None:
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    keeper.store.path.parent.mkdir(parents=True)
    keeper.store.path.write_bytes(CORRUPT)
    started = keeper.read_now(lambda: _setup(_two_plays(), tmp_path))
    assert started["status"] == "started" and keeper.wait(SECONDS)
    last = keeper.status("config-1")["last_attempt"]
    # Review T1011g: a damaged cache is set aside (the next read builds a new one).
    assert last["status"] == "failed" and last["message"] == CACHE_SET_ASIDE


# ---- the hourly check with an unreadable cache ---------------------------------------------------
def test_an_unreadable_cache_has_its_daily_read_tried_and_its_failure_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"
    requests = len(plex.requests)
    _locked(keeper.store, monkeypatch)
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
        assert keeper.wait(SECONDS)
    # One daily read a check (never a full re-read, never a loop); Plex never asked.
    assert opened == [1, 1] and len(plex.requests) == requests
    last = keeper.status("config-1", schedule="monthly")["last_attempt"]
    assert last["status"] == "failed" and last["message"] == CACHE_UNREADABLE
    assert last["again"] is False


def test_a_published_read_that_cannot_be_named_still_has_its_daily_read_tried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # With the played-in branch's ``published`` (it raises ``PlexPlaysUnreadable``): the same.
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"

    def unnamed(_configuration: str) -> Any:
        raise PlexPlaysUnreadable("synthetic publication query unavailable")

    monkeypatch.setattr(keeper.store, "published", unnamed)
    calls: list[tuple[bool, bool]] = []

    def read_now(_opener: Any, *, scheduled: bool = False, again: bool = False, **_: Any) -> Any:
        calls.append((scheduled, again))
        return {"status": "running"}

    monkeypatch.setattr(keeper, "read_now", read_now)
    keeper._tick(
        lambda: _setup(plex, tmp_path),
        lambda: "config-1",
        lambda: False,
        read_all_again=lambda: "manual",
        writer=lambda: True,
        now=at(2027, 1, 10, 12),
    )
    assert calls == [(True, False)]


# ---- L2: a Read all plays again that can never finish here --------------------------------------
def _kept(reason: str, finished: datetime, *, result: str = "kept") -> PlexReadAllAgain:
    # Review T1011g: the record's code decides (``reason``), never its words.
    return PlexReadAllAgain(
        "config-1",
        replaced_at=_stamp(at(2026, 11, 1, 4)),
        finished_at=_stamp(finished),
        result=result,
        message=KEPT_REASONS.get(reason, reason),
        automatic=True,
        tried_on=finished.date().isoformat(),
        reason=reason if result == "kept" else "",
    )


@pytest.mark.parametrize("reason", ["no_total", "unreadable_entry", "refused"])
def test_one_that_cannot_finish_here_waits_for_the_next_period(reason: str) -> None:
    last = _kept(reason, at(2027, 1, 10, 3, 20))
    # Monthly: not the next night, nor any night before a month from the try.
    assert not read_all_again_due("monthly", last, at(2027, 1, 11, 3))
    assert not read_all_again_due("monthly", last, at(2027, 2, 9, 3))
    assert read_all_again_due("monthly", last, at(2027, 2, 10, 3))
    assert next_read_all_again("monthly", last, at(2027, 1, 10, 12)) == date(2027, 2, 10)
    # Weekly: a week from the try.
    assert not read_all_again_due("weekly", last, at(2027, 1, 16, 3))
    assert read_all_again_due("weekly", last, at(2027, 1, 17, 3))
    assert next_read_all_again("weekly", last, at(2027, 1, 10, 12)) == date(2027, 1, 17)
    # Only when chosen: never.
    assert next_read_all_again("manual", last, at(2027, 1, 10, 12)) is None


@pytest.mark.parametrize(
    ("reason", "result"),
    [
        ("changed", "kept"),
        ("busy", "kept"),
        ("page_mismatch", "kept"),
        ("refused_again", "kept"),
        ("Plex did not answer.", "failed"),
    ],
)
def test_a_busy_server_or_a_failure_tries_again_the_next_night(reason: str, result: str) -> None:
    last = _kept(reason, at(2027, 1, 10, 3, 20), result=result)
    assert read_all_again_due("monthly", last, at(2027, 1, 11, 3))
    assert next_read_all_again("monthly", last, at(2027, 1, 10, 12)) == date(2027, 1, 11)


class _NoTotals(FakePlex):
    """History pages without their ``totalSize`` (a server that leaves it out)."""

    def __call__(self, method: str, url: str, headers: Any, *rest: Any) -> bytes:
        answer = super().__call__(method, url, headers, *rest)
        if urlparse(url).path != HISTORY:
            return answer
        body = json.loads(answer)
        body["MediaContainer"].pop("totalSize", None)
        return json.dumps(body).encode()


def _no_totals() -> _NoTotals:
    return _NoTotals(
        tracks=[FakeTrack(str(i), [f"{PLEX_ROOT}/{i}.mp3"]) for i in range(1, 4)],
        history=[FakeHistory(i, 1, str(i), NOW - i * DAY) for i in range(1, 4)],
    )


def test_the_schedule_waits_a_period_after_a_server_without_totals(tmp_path: Path) -> None:
    plex = _no_totals()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"
    # The cache stamps the re-read with the real clock, so the nights are real ones.
    tonight = datetime.combine(datetime.now(ZONE).date(), time(3), ZONE)

    def tick(moment: datetime) -> None:
        keeper._tick(
            lambda: _setup(plex, tmp_path),
            lambda: "config-1",
            lambda: False,
            read_all_again=lambda: "monthly",
            writer=lambda: True,
            now=moment,
        )
        assert keeper.wait(SECONDS)

    tick(tonight)
    record = keeper.store.read_all_again("config-1")
    assert record is not None and (record.result, record.message) == ("kept", KEPT_UNPROVEN)
    requests = len(plex.requests)
    for days in (1, 2, 7):
        tick(tonight + timedelta(days=days))
    # Not each night: nothing more was asked of Plex (the daily read is fresh).
    assert len(plex.requests) == requests
    document = keeper.status("config-1", schedule="monthly", now=tonight)["read_all_again"]
    assert document["last"]["cannot_finish"] is True
    assert date.fromisoformat(document["next_night"]) > tonight.date() + timedelta(days=27)


def test_the_status_says_which_results_can_finish(tmp_path: Path) -> None:
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"
    plex.changing = frozenset({2})
    assert _read(plex, tmp_path, keeper.store, again=True)["status"] == "kept"
    last = keeper.status("config-1")["read_all_again"]["last"]
    assert last["message"] == KEPT_CHANGED and last["cannot_finish"] is False


# ---- whether the history named its total ---------------------------------------------------------
def test_the_daily_read_records_whether_the_history_named_its_total(tmp_path: Path) -> None:
    named = FakePlex(
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/1.mp3"])],
        history=[FakeHistory(1, 1, "1", NOW - DAY)],
    )
    store = PlexPlaysStore(tmp_path / "named")
    result = _read(named, tmp_path, store)
    assert result["status"] == "read" and result["history_total_named"] is True
    read = store.published("config-1")
    assert read is not None and read.history_total_named is True

    store = PlexPlaysStore(tmp_path / "unnamed")
    result = _read(_no_totals(), tmp_path, store)
    assert result["status"] == "read" and result["history_total_named"] is False
    read = store.published("config-1")
    assert read is not None and read.history_total_named is False

    refused = FakePlex(tracks=[FakeTrack("1", [f"{PLEX_ROOT}/1.mp3"])], refuse_history=403)
    store = PlexPlaysStore(tmp_path / "refused")
    result = _read(refused, tmp_path, store)
    assert result["status"] == "read" and result["history_total_named"] is None
    read = store.published("config-1")
    assert read is not None and read.history_total_named is None


def test_the_status_reports_whether_the_history_named_its_total(tmp_path: Path) -> None:
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    assert keeper.status("config-1")["history_total_named"] is None
    assert _read(_no_totals(), tmp_path, keeper.store)["status"] == "read"
    assert keeper.status("config-1")["history_total_named"] is False
    # Nothing but the flag is kept of the answer (no body, no token).
    with closing(sqlite3.connect(keeper.store.path)) as db:
        columns = {str(row[1]) for row in db.execute("PRAGMA table_info(reads)")}
    assert "history_total_named" in columns


def test_a_cache_from_before_reads_the_flag_as_unknown(tmp_path: Path) -> None:
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(_two_plays(), tmp_path, store)["status"] == "read"
    with closing(sqlite3.connect(store.path)) as db, db:
        db.execute("ALTER TABLE reads DROP COLUMN history_total_named")
    read = PlexPlaysStore(tmp_path / "cache").published("config-1")
    assert read is not None and read.history_total_named is None


# ---- Cancel -------------------------------------------------------------------------------------
@dataclass
class _Held(FakePlex):
    """Holds the first history page it is asked for while ``hold`` is set, until released."""

    hold: bool = False
    entered: threading.Event = field(default_factory=threading.Event)
    release: threading.Event = field(default_factory=threading.Event)

    def __call__(self, method: str, url: str, headers: Any, *rest: Any) -> bytes:
        if self.hold and urlparse(url).path == HISTORY and not self.entered.is_set():
            self.entered.set()
            assert self.release.wait(SECONDS)
        return super().__call__(method, url, headers, *rest)


def _held() -> _Held:
    return _Held(
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"], plays=2)],
        history=[FakeHistory(1, 1, "1", NOW - DAY), FakeHistory(2, 2, "1", NOW - 2 * DAY)],
    )


def _staged(store: PlexPlaysStore) -> tuple[int, int]:
    with closing(sqlite3.connect(store.path)) as db:
        history = db.execute("SELECT COUNT(*) FROM history WHERE staged IS NOT NULL").fetchone()
        reads = db.execute("SELECT COUNT(*) FROM reads WHERE published_at IS NULL").fetchone()
    return int(history[0]), int(reads[0])


def test_cancel_stops_a_full_reread_and_keeps_the_plays(tmp_path: Path) -> None:
    plex = _held()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    store = keeper.store
    assert _read(plex, tmp_path, store)["status"] == "read"
    before = store.published("config-1")
    assert before is not None
    # Nothing runs: nothing to cancel.
    idle = keeper.cancel_read_all_again()
    assert idle["status"] == "not_running" and idle["message"]
    plex.hold = True
    started = keeper.read_now(lambda: _setup(plex, tmp_path), again=True)
    assert started["status"] == "started" and plex.entered.wait(SECONDS)
    asked = keeper.cancel_read_all_again()
    assert asked["status"] == "cancelling" and "page" in asked["message"]
    requests = len(plex.requests)
    plex.release.set()
    assert keeper.wait(SECONDS)
    last = keeper.status("config-1")["last_attempt"]
    assert last["status"] == "cancelled" and last["message"] == READ_ALL_AGAIN_CANCELLED
    # It stopped after that page: no second list was asked for, nothing published or staged.
    assert len(plex.requests) == requests + 1
    after = store.published("config-1")
    assert after is not None and after.key == before.key
    assert _staged(store) == (0, 0)
    record = store.read_all_again("config-1")
    assert record is not None and record.result == "cancelled" and not record.automatic
    assert record.message == READ_ALL_AGAIN_CANCELLED and record.replaced_at is None


@pytest.mark.parametrize("action", ["continue", "cancel"])
def test_a_paused_full_reread_survives_restart_and_the_nightly_window(
    tmp_path: Path, action: str
) -> None:
    plex = _held()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    config = "config-1"
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"
    before = keeper.store.published(config)
    assert before is not None
    plex.hold = True

    def opener() -> PlexPlaysSetup:
        return _setup(plex, tmp_path)

    try:
        assert keeper.read_now(opener, again=True)["status"] == "started"
        assert plex.entered.wait(SECONDS)
        assert keeper.pause_read_all_again()["status"] == "pausing"
    finally:
        plex.release.set()
        assert keeper.wait(SECONDS)
    assert _staged(keeper.store) == (0, 0)
    assert keeper.store.published(config) == before

    reopened = PlexPlaysKeeper(tmp_path / "cache")
    status = reopened.status(config, schedule="weekly")
    assert status["read_all_again"]["paused"]
    assert status["read_all_again"]["next_night"] is None
    requests = len(plex.requests)
    reopened._tick(
        opener,
        lambda: config,
        lambda: False,
        read_all_again=lambda: "weekly",
        writer=lambda: True,
        now=datetime(2027, 1, 4, 3, tzinfo=UTC),
    )
    assert len(plex.requests) == requests
    assert reopened.read_now(opener, again=True)["status"] == "paused"
    assert len(plex.requests) == requests
    if action == "continue":
        assert reopened.continue_read_all_again(opener)["status"] == "started"
        assert reopened.wait(SECONDS)
        assert reopened.status(config)["last_attempt"]["status"] == "read"
        published = reopened.store.published(config)
        assert published is not None and published.key != before.key
        assert len(plex.requests) > requests
    else:
        assert reopened.cancel_read_all_again(config)["status"] == "cancelled"
        assert reopened.store.published(config) == before
        cancelled = reopened.store.read_all_again(config)
        assert cancelled is not None and cancelled.result == "cancelled"
    assert not reopened.status(config)["read_all_again"]["paused"]


@pytest.mark.parametrize("cancel", [False, True])
def test_pause_wins_if_a_full_read_has_not_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancel: bool
) -> None:
    plex = _held()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    store = keeper.store
    assert _read(plex, tmp_path, store)["status"] == "read"
    before = store.published("config-1")
    entered, release = threading.Event(), threading.Event()
    publish = store.publish

    def held_publish(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        assert release.wait(SECONDS)
        return publish(*args, **kwargs)

    monkeypatch.setattr(store, "publish", held_publish)
    assert keeper.read_now(lambda: _setup(plex, tmp_path), again=True)["status"] == "started"
    try:
        assert entered.wait(SECONDS)
        assert keeper.pause_read_all_again()["status"] == "pausing"
        if cancel:
            assert keeper.cancel_read_all_again()["status"] == "cancelling"
    finally:
        release.set()
        assert keeper.wait(SECONDS)
    assert store.published("config-1") == before
    status = keeper.status("config-1")
    assert status["last_attempt"]["status"] == ("cancelled" if cancel else "paused")
    assert status["read_all_again"]["paused"] is (not cancel)
    assert _staged(store) == (0, 0)


def test_cancel_leaves_a_daily_read_alone(tmp_path: Path) -> None:
    plex = _held()
    plex.hold = True
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    assert keeper.read_now(lambda: _setup(plex, tmp_path))["status"] == "started"
    assert plex.entered.wait(SECONDS)
    assert keeper.cancel_read_all_again()["status"] == "not_running"
    plex.release.set()
    assert keeper.wait(SECONDS)
    assert keeper.status("config-1")["last_attempt"]["status"] == "read"


def test_a_stop_on_closing_stays_a_stop(tmp_path: Path) -> None:
    plex = _held()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"
    plex.hold = True
    assert keeper.read_now(lambda: _setup(plex, tmp_path), again=True)["status"] == "started"
    assert plex.entered.wait(SECONDS)
    threading.Timer(0.2, plex.release.set).start()
    assert keeper.stop(timeout=SECONDS)
    assert keeper.status("config-1")["last_attempt"]["status"] == "stopped"
    record = keeper.store.read_all_again("config-1")
    assert record is not None and record.result == "stopped"
