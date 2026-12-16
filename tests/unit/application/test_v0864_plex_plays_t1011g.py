"""0.8.64 (review T1011g): the Plex plays follow-up's four Lows and its notes.

* **Export of a Plex filter says when Plex's plays can't be read.** Export pins the filter to
  the published read first (every page then lists the same read); a plays cache that can't be
  read refuses the export in words ("Plex's plays couldn't be read just now"), before any file
  is written, instead of reaching the crash hook. The Analytics album or artist count says it
  couldn't count (tested with the Library page, in ``tests/ui``).
* **Why a Read all plays again kept the plays is stored as a code** (``reason``), and only the
  codes it would meet again on this server wait a week or a month: no ``totalSize`` from Plex,
  an entry without its id, a refused history. A second list refused after the first was
  accepted has its own reason, and a page that didn't hold the plays it named (a size or rows
  mismatch) is its own reason too; both try again the next night. The words never decide.
* **A damaged plays cache is set aside, never deleted.** A read that finds "file is not a
  database" or "malformed" (never a lock or a busy file) renames the cache beside itself as
  ``plex-plays-v1.sqlite3.damaged-<UTC stamp>``; the next read builds a new one. The status says
  the cache was damaged and set aside (``cache_set_aside``) until a read is published again.
* **The one wording for an unreadable cache**: "Plex's plays couldn't be read just now."
* **The last failed read clears** once a status read finds the cache readable again.
* **plex.plays.cancel's catalog text** says the cancelled outcome is recorded in the cache.

A fake Plex server, synthetic names and synthetic non-SQLite bytes only.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
from tests.unit.application.plex_plays_support import FakeHistory, FakePlex, FakeTrack
from tests.unit.application.test_v0864_plex_plays_confirmed import _two_plays
from tests.unit.application.test_v0864_plex_plays_library import DAY, NOW, PLEX_ROOT, _read
from tests.unit.application.test_v0864_plex_plays_read_all_again import at
from tests.unit.application.test_v0864_plex_plays_t1011e import ONE, _plays, _Served
from tests.unit.db.test_library_plex_facet import _key, _library, _publish, _record

from beatneat.application.plex_integration import PlexPathMapper
from beatneat.application.plex_plays import (
    CACHE_SET_ASIDE,
    CACHE_UNREADABLE,
    KEPT_PAGE_MISMATCH,
    KEPT_REASONS,
    KEPT_REFUSED,
    KEPT_REFUSED_AGAIN,
    KEPT_UNPROVEN,
    PlexPlaysKeeper,
    PlexPlaysSetup,
    read_all_again_cannot_finish,
    read_all_again_due,
)
from beatneat.db.plex_plays import (
    STORE_NAME,
    PlexPlaysItem,
    PlexPlaysStore,
    PlexPlaysUnreadable,
    PlexReadAllAgain,
)
from beatneat.domain.library import InventoryFilter, LibraryBrowse, LibraryPlexSource

CORRUPT = b"synthetic bytes that are not a database" * 32
SECONDS = 60
HISTORY = "/status/sessions/history/all"
UNREAD = "Plex's plays couldn't be read just now"


def _setup(plex: FakePlex, tmp_path: Path) -> PlexPlaysSetup:
    return PlexPlaysSetup(
        "config-1", "7", plex.client(), PlexPathMapper(str(tmp_path / "Music"), PLEX_ROOT)
    )


def _parked(store: PlexPlaysStore) -> list[Path]:
    return sorted(store.path.parent.glob(f"{STORE_NAME}.damaged-*"))


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


# ---- G1: Export of a Plex filter from an unreadable cache ---------------------------------------
def _plex_filter(tmp_path: Path, *, unreadable: bool) -> tuple[Any, InventoryFilter, Path]:
    factory, paths = _library(tmp_path, ("one.mp3", "two.mp3"))
    cache = tmp_path / "cache"
    _publish(cache, [PlexPlaysItem("1", 0, _key(paths[0]), 3)], [])
    store = PlexPlaysStore(cache)
    if unreadable:
        store.path.write_bytes(CORRUPT)
    browse = LibraryBrowse(plex="played", plex_source=LibraryPlexSource(cache, "known"))
    return factory, InventoryFilter(browse=browse), store.path


def test_export_of_a_plex_filter_from_an_unreadable_cache_is_refused_in_words(
    tmp_path: Path,
) -> None:
    from beatneat.application.library_export import (
        LibraryExportError,
        LibraryExportPlexUnreadable,
        LibraryExportService,
    )

    factory, inventory_filter, cache_file = _plex_filter(tmp_path, unreadable=True)
    out = tmp_path / "exports"
    out.mkdir()
    with pytest.raises(LibraryExportPlexUnreadable, match=UNREAD) as raised:
        LibraryExportService(factory).export(
            target=out / "out.csv", export_format="csv", inventory_filter=inventory_filter
        )
    assert isinstance(raised.value, LibraryExportError)
    # Nothing written (no report, no temporary file), and an export never sets a cache aside.
    assert list(out.iterdir()) == []
    assert cache_file.read_bytes() == CORRUPT


def test_export_of_a_plex_filter_lists_the_published_read(tmp_path: Path) -> None:
    from beatneat.application.library_export import LibraryExportService

    factory, inventory_filter, _cache_file = _plex_filter(tmp_path, unreadable=False)
    result = LibraryExportService(factory).export(
        target=tmp_path / "out.m3u8", export_format="m3u8", inventory_filter=inventory_filter
    )
    assert result.record_count == 1
    assert "one.mp3" in (tmp_path / "out.m3u8").read_text(encoding="utf-8")


# ---- G2: why it kept the plays, as a stored code -------------------------------------------------
class _SecondListRefused(FakePlex):
    """The first full list of the history is accepted; the second is refused (HTTP 401), as
    when the token is replaced or Plex restarts between the two lists."""

    starts = 0

    def __call__(self, method: str, url: str, headers: Any, *rest: Any) -> bytes:
        if urlparse(url).path == HISTORY and headers.get("X-Plex-Container-Start") == "0":
            self.starts += 1
            if self.starts == 3:  # the first read lists once; the re-read's second list
                self.refuse_history = 401
        return super().__call__(method, url, headers, *rest)


def test_a_second_list_refused_after_the_first_was_accepted_has_its_own_reason(
    tmp_path: Path,
) -> None:
    plex = _SecondListRefused(
        admin=True,
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"], plays=2)],
        history=[FakeHistory(1, 1, "1", NOW - DAY), FakeHistory(2, 1, "1", NOW - 2 * DAY)],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    result = _read(plex, tmp_path, store, again=True)
    assert result["status"] == "kept", result
    assert result["reason"] == "refused_again" and result["message"] == KEPT_REFUSED_AGAIN
    assert KEPT_REFUSED_AGAIN != KEPT_REFUSED and "refused" in KEPT_REFUSED_AGAIN
    record = store.read_all_again("config-1")
    assert record is not None and record.reason == "refused_again"
    # Not "can't finish on this server": the next night tries again.
    assert not read_all_again_cannot_finish(record)
    tried = replace(record, finished_at=_stamp(at(2027, 1, 10, 3, 20)), tried_on="2027-01-10")
    assert read_all_again_due("monthly", tried, at(2027, 1, 11, 3))


def test_a_first_list_refused_stays_one_that_cannot_finish(tmp_path: Path) -> None:
    plex = _two_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    plex.refuse_history = 403
    result = _read(plex, tmp_path, store, again=True)
    assert (result["status"], result["reason"], result["message"]) == (
        "kept",
        "refused",
        KEPT_REFUSED,
    )
    record = store.read_all_again("config-1")
    assert record is not None and record.reason == "refused"
    assert read_all_again_cannot_finish(record)


def test_a_page_that_did_not_hold_its_plays_tries_again_the_next_night(tmp_path: Path) -> None:
    plex = _Served(tracks=[ONE], history=_plays(3))
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 3
    # A size that isn't the page's rows (Plex answering while busy, a proxy cutting it short).
    plex.envelope = {
        "offset": 0,
        "size": 3,
        "totalSize": 3,
        "Metadata": [plex._entry(plex.history[0])],
    }
    result = _read(plex, tmp_path, store, again=True)
    assert result["status"] == "kept", result
    assert result["reason"] == "page_mismatch" and result["message"] == KEPT_PAGE_MISMATCH
    record = store.read_all_again("config-1")
    assert record is not None and record.reason == "page_mismatch"
    assert not read_all_again_cannot_finish(record)


def test_only_a_missing_total_is_a_list_that_cannot_finish(tmp_path: Path) -> None:
    plex = _Served(tracks=[ONE], history=_plays(6))
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 6
    plex.cap = 2  # two rows a page and no total
    result = _read(plex, tmp_path, store, again=True)
    assert (result["status"], result["reason"], result["message"]) == (
        "kept",
        "no_total",
        KEPT_UNPROVEN,
    )
    record = store.read_all_again("config-1")
    assert record is not None and record.reason == "no_total"
    assert read_all_again_cannot_finish(record)


def test_the_schedule_reads_the_stored_code_never_the_words() -> None:
    def kept(reason: str, message: str = "Synthetic words.") -> PlexReadAllAgain:
        return PlexReadAllAgain(
            "config-1",
            finished_at=_stamp(at(2027, 1, 10, 3, 20)),
            result="kept",
            message=message,
            automatic=True,
            tried_on="2027-01-10",
            reason=reason,
        )

    assert set(KEPT_REASONS) == {
        "refused",
        "refused_again",
        "unreadable_entry",
        "changed",
        "no_total",
        "page_mismatch",
        "busy",
    }
    for code in ("no_total", "unreadable_entry", "refused"):
        assert read_all_again_cannot_finish(kept(code)), code
    for code in ("refused_again", "page_mismatch", "changed", "busy"):
        assert not read_all_again_cannot_finish(kept(code)), code
    # The words alone never decide (a record without its code tries again the next night).
    assert not read_all_again_cannot_finish(kept("", KEPT_UNPROVEN))
    # Only a kept result can't finish.
    failed = replace(kept("no_total"), result="failed")
    assert not read_all_again_cannot_finish(failed)


def test_the_status_names_the_reason_code(tmp_path: Path) -> None:
    plex = _Served(tracks=[ONE], history=_plays(4))
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"
    plex.cap = 2
    assert _read(plex, tmp_path, keeper.store, again=True)["status"] == "kept"
    last = keeper.status("config-1", schedule="monthly")["read_all_again"]["last"]
    assert last["reason"] == "no_total" and last["cannot_finish"] is True


def test_a_record_from_before_the_code_reads_without_one(tmp_path: Path) -> None:
    plex = _Served(tracks=[ONE], history=_plays(4))
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    plex.cap = 2
    assert _read(plex, tmp_path, store, again=True)["status"] == "kept"
    with closing(sqlite3.connect(store.path)) as db:
        db.execute("ALTER TABLE read_all_again DROP COLUMN reason")
        db.commit()
    record = PlexPlaysStore(tmp_path / "cache").read_all_again("config-1")
    assert record is not None and record.result == "kept" and record.reason == ""
    # The next write adds the column back.
    fresh = PlexPlaysStore(tmp_path / "cache")
    fresh.record_read_all_again("config-1", result="kept", message="x", reason="busy")
    again = fresh.read_all_again("config-1")
    assert again is not None and again.reason == "busy"


# ---- G4: a damaged cache is set aside ------------------------------------------------------------
def test_a_damaged_cache_is_set_aside_and_the_next_read_builds_a_new_one(tmp_path: Path) -> None:
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    store = keeper.store
    assert _read(plex, tmp_path, store)["status"] == "read"
    store.path.write_bytes(CORRUPT)
    requests = len(plex.requests)
    result = _read(plex, tmp_path, store)
    assert result["status"] == "failed" and result["message"] == CACHE_SET_ASIDE, result
    assert "damaged" in CACHE_SET_ASIDE and "set aside" in CACHE_SET_ASIDE
    assert len(plex.requests) == requests  # Plex is not asked
    (parked,) = _parked(store)
    # Beside itself, renamed with a UTC stamp, its bytes as they were: never deleted.
    assert parked.parent == store.path.parent and parked.read_bytes() == CORRUPT
    stamp = parked.name.removeprefix(f"{STORE_NAME}.damaged-")
    assert datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").year >= 2026
    assert not store.path.exists()
    status = keeper.status("config-1", schedule="monthly")
    assert status["cache_unreadable"] is False and status["read_at"] is None
    assert status["cache_set_aside"]["file"] == parked.name
    assert status["cache_set_aside"]["set_aside_at"]
    # The next read builds a new cache, and the status no longer says it was set aside.
    assert _read(plex, tmp_path, store)["status"] == "read"
    status = keeper.status("config-1", schedule="monthly")
    assert status["read_at"] and status["cache_set_aside"] is None
    assert _parked(store) == [parked] and parked.read_bytes() == CORRUPT


def test_words_of_damage_on_a_healthy_cache_move_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Review T1011h: the cache is read again before it is moved; this one reads fine, so it
    # stays (a really malformed cache is set aside: test_v0864_plex_plays_t1011h).
    plex = _two_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    original = store.path.read_bytes()

    def malformed(*_args: Any, **_kwargs: Any) -> bool:
        raise sqlite3.DatabaseError("database disk image is malformed")

    monkeypatch.setattr(store, "claim", malformed)
    result = _read(plex, tmp_path, store)
    assert result == {"status": "failed", "message": CACHE_UNREADABLE}
    assert _parked(store) == [] and store.path.read_bytes() == original


@pytest.mark.parametrize("words", ["database is locked", "database table is locked", "busy"])
def test_a_locked_cache_is_never_set_aside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, words: str
) -> None:
    plex = _two_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    original = store.path.read_bytes()

    def locked(*_args: Any, **_kwargs: Any) -> bool:
        raise sqlite3.OperationalError(words)

    monkeypatch.setattr(store, "claim", locked)
    assert _read(plex, tmp_path, store) == {"status": "failed", "message": CACHE_UNREADABLE}
    assert _parked(store) == [] and store.path.read_bytes() == original


def test_a_cache_that_cannot_be_moved_stays_and_says_it_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex = _two_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    store.path.parent.mkdir(parents=True)
    store.path.write_bytes(CORRUPT)

    def held(_self: Path, _target: Any) -> Path:
        raise PermissionError("synthetic: another program holds the file")

    monkeypatch.setattr(Path, "rename", held)
    assert _read(plex, tmp_path, store) == {"status": "failed", "message": CACHE_UNREADABLE}
    assert store.path.read_bytes() == CORRUPT and _parked(store) == []
    assert plex.requests == []


def test_a_reader_holding_the_cache_briefly_does_not_keep_it_from_being_set_aside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = PlexPlaysStore(tmp_path / "cache")
    store.path.parent.mkdir(parents=True)
    store.path.write_bytes(CORRUPT)
    rename = Path.rename
    refused: list[int] = []

    def busy_twice(self: Path, target: Any) -> Path:
        if len(refused) < 2:
            refused.append(1)
            raise PermissionError("synthetic: a status read has the file open")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", busy_twice)
    parked = store.set_aside()
    assert parked is not None and parked.read_bytes() == CORRUPT and refused == [1, 1]


def test_two_damaged_caches_in_one_second_keep_both(tmp_path: Path) -> None:
    store = PlexPlaysStore(tmp_path / "cache")
    store.path.parent.mkdir(parents=True)
    moment = datetime(2027, 1, 10, 9, 0, 0, tzinfo=UTC).timestamp()
    for number in (1, 2):
        store.path.write_bytes(CORRUPT + bytes([number]))
        assert store.set_aside(now=moment) is not None
    first, second = _parked(store)
    assert first.name == f"{STORE_NAME}.damaged-20270110T090000Z"
    assert second.name == f"{STORE_NAME}.damaged-20270110T090000Z-2"
    assert {first.read_bytes()[-1], second.read_bytes()[-1]} == {1, 2}


def test_a_damaged_cache_keeps_its_journal_with_it(tmp_path: Path) -> None:
    store = PlexPlaysStore(tmp_path / "cache")
    store.path.parent.mkdir(parents=True)
    store.path.write_bytes(CORRUPT)
    journal = store.path.with_name(f"{STORE_NAME}-journal")
    # Review T1011h: a journal SQLite doesn't take as hot (a hot one confirms nothing until a
    # read, which opens the cache to write, drops it).
    journal.write_bytes(b"\x00" * 512)
    parked = store.set_aside(now=datetime(2027, 1, 10, 9, tzinfo=UTC).timestamp())
    assert parked is not None and not journal.exists()
    assert parked.with_name(f"{parked.name}-journal").read_bytes() == b"\x00" * 512


def test_the_hourly_check_sets_a_damaged_cache_aside_then_reads_it_again(tmp_path: Path) -> None:
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"
    keeper.store.path.write_bytes(CORRUPT)
    requests = len(plex.requests)

    def tick(hour: int) -> None:
        keeper._tick(
            lambda: _setup(plex, tmp_path),
            lambda: "config-1",
            lambda: False,
            read_all_again=lambda: "monthly",
            writer=lambda: True,
            now=at(2027, 1, 10, hour),
        )
        assert keeper.wait(SECONDS)

    tick(12)
    assert len(plex.requests) == requests and len(_parked(keeper.store)) == 1
    status = keeper.status("config-1", schedule="monthly", now=at(2027, 1, 10, 12, 30))
    assert status["cache_set_aside"] is not None and status["due"] is True
    tick(13)
    assert len(plex.requests) > requests
    status = keeper.status("config-1", schedule="monthly", now=at(2027, 1, 10, 13, 30))
    assert status["read_at"] and status["tracks"] == 1 and status["cache_set_aside"] is None


def test_a_status_read_never_sets_a_cache_aside(tmp_path: Path) -> None:
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"
    keeper.store.path.write_bytes(CORRUPT)
    status = keeper.status("config-1", schedule="monthly")
    assert status["cache_unreadable"] is True and status["cache_set_aside"] is None
    assert keeper.store.path.read_bytes() == CORRUPT and _parked(keeper.store) == []


# ---- notes ---------------------------------------------------------------------------------------
def test_the_last_failed_read_clears_once_the_cache_reads_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    store = keeper.store
    assert _read(plex, tmp_path, store)["status"] == "read"
    summary = store.summary

    def locked(*_args: Any, **_kwargs: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    def unreadable(_configuration: str) -> Any:
        raise PlexPlaysUnreadable("database is locked")

    monkeypatch.setattr(store, "claim", locked)
    monkeypatch.setattr(store, "summary", unreadable)
    assert keeper.read_now(lambda: _setup(plex, tmp_path))["status"] == "started"
    assert keeper.wait(SECONDS)
    status = keeper.status("config-1")
    assert status["cache_unreadable"] is True
    assert status["last_attempt"]["message"] == CACHE_UNREADABLE
    # Readable again: the failure is no longer shown (it was the cache, not Plex).
    monkeypatch.setattr(store, "summary", summary)
    status = keeper.status("config-1")
    assert status["cache_unreadable"] is False and status["last_attempt"] is None
    assert keeper.status("config-1")["last_attempt"] is None


def test_a_failed_read_for_another_reason_stays(tmp_path: Path) -> None:
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"
    plex.machine = ""  # the server doesn't name itself
    assert keeper.read_now(lambda: _setup(plex, tmp_path))["status"] == "started"
    assert keeper.wait(SECONDS)
    last = keeper.status("config-1")["last_attempt"]
    assert last is not None and last["status"] == "failed"
    assert keeper.status("config-1")["last_attempt"] == last


def test_the_unreadable_cache_has_one_wording(tmp_path: Path) -> None:
    from beatneat.automation.plex_plays_operations import pin_plex_read
    from beatneat.ui.inventory_table_model import PLEX_FILTER_UNREADABLE
    from beatneat.ui.library_track_evidence import TrackEvidenceRequest, read_track_evidence

    assert PLEX_FILTER_UNREADABLE.startswith(UNREAD)
    factory, inventory_filter, _cache_file = _plex_filter(tmp_path, unreadable=True)
    with pytest.raises(ValueError, match=UNREAD):
        pin_plex_read(inventory_filter)
    request = TrackEvidenceRequest(
        _record(factory, tmp_path / "Music" / "one.mp3"),
        0,
        30,
        LibraryPlexSource(tmp_path / "cache", "known"),
    )
    fields = read_track_evidence(factory, request).plex
    assert [(label, value) for label, value, _tip in fields] == [("Plex", UNREAD)]


def test_the_cancel_catalog_text_says_it_records_the_outcome() -> None:
    from beatneat.automation.service import _CAPABILITIES

    entry = next(item for item in _CAPABILITIES if item.name == "plex.plays.cancel")
    assert "never changes a file" not in entry.summary
    assert "record" in entry.summary and "plays cache" in entry.summary
    status = next(item for item in _CAPABILITIES if item.name == "plex.plays.status")
    assert "`cache_set_aside`" in status.summary and "`reason`" in status.summary


def test_a_published_read_after_an_old_set_aside_shows_no_note(tmp_path: Path) -> None:
    plex = _two_plays()
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    keeper.store.path.parent.mkdir(parents=True)
    old = keeper.store.path.with_name(f"{STORE_NAME}.damaged-20200101T000000Z")
    old.write_bytes(CORRUPT)
    assert _read(plex, tmp_path, keeper.store)["status"] == "read"
    assert keeper.status("config-1")["cache_set_aside"] is None
    assert old.read_bytes() == CORRUPT
