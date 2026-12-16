"""0.8.64: the whole-library Plex plays read, its cache, its matching and its freshness.

The Genre explorer's Owned and played counted no Plex plays:
they came from the Duplicates snapshot, which only a duplicate comparison fills. These tests use
a fake Plex server (``plex_plays_support.FakePlex``) and synthetic names only.
"""

from __future__ import annotations

import os
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.plex_plays_support import (
    FakeHistory,
    FakePlex,
    FakeTrack,
    name_token_account,
)

from beatneat.application.plex_integration import (
    PlexIntegrationError,
    PlexPathMapper,
)
from beatneat.application.plex_plays import (
    EVERYONE,
    PlexPlaysKeeper,
    PlexPlaysSetup,
    age_text,
    due,
    library_key_of,
    path_key_of,
    plays_by_path,
    read_plex_plays,
    whose_note,
)
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.plex_plays import PlexPlaysRead, PlexPlaysStore

PLEX_ROOT = "/share/Music"
# Mid-year times (UTC noon), so the local year is the same everywhere.
Y2019 = int(datetime(2019, 6, 15, 12, tzinfo=UTC).timestamp())
Y2021 = int(datetime(2021, 6, 15, 12, tzinfo=UTC).timestamp())
Y2022 = int(datetime(2022, 6, 15, 12, tzinfo=UTC).timestamp())


def _root(tmp_path: Path) -> Path:
    return tmp_path / "Music"


def _mapper(tmp_path: Path) -> PlexPathMapper:
    return PlexPathMapper(str(_root(tmp_path)), PLEX_ROOT)


def _key(tmp_path: Path, name: str) -> str:
    return library_key_of(normalize_path(_root(tmp_path) / name))


def _setup(plex: FakePlex, tmp_path: Path, configuration: str = "config-1") -> PlexPlaysSetup:
    return PlexPlaysSetup(configuration, "7", plex.client(), _mapper(tmp_path))


def _read(plex: FakePlex, tmp_path: Path, store: PlexPlaysStore, **keywords: Any) -> dict[str, Any]:
    return read_plex_plays(
        _setup(plex, tmp_path), store, owner="test", pause=0, sleep=lambda _s: None, **keywords
    )


def _library(tmp_path: Path) -> FakePlex:
    return FakePlex(
        tracks=[
            FakeTrack("101", [f"{PLEX_ROOT}/A/one.mp3"], plays=5, last=Y2022),
            # Two parts: the item counts once, on its first file.
            FakeTrack("102", [f"{PLEX_ROOT}/B/two-a.mp3", f"{PLEX_ROOT}/B/two-b.mp3"], plays=4),
            # Outside the mapping: never kept.
            FakeTrack("103", ["/elsewhere/three.mp3"], plays=9),
            FakeTrack("104", [f"{PLEX_ROOT}/C/four.mp3"]),
        ],
        history=[
            FakeHistory(1, 1, "101", Y2019),
            FakeHistory(2, 1, "101", Y2021),
            FakeHistory(3, 2, "101", Y2021),
            FakeHistory(4, 2, "104", Y2022),
            FakeHistory(5, 2, "104", Y2022, kind="episode"),
            FakeHistory(6, 3, "gone", Y2021),
        ],
    )


# ---- the client --------------------------------------------------------------------------------
def test_the_track_plays_are_paged_with_only_their_fields_and_end_at_a_short_page() -> None:
    plex = FakePlex(
        tracks=[FakeTrack(str(key), [f"/m/{key}.mp3"], plays=key % 3) for key in range(5)]
    )
    pages = list(plex.client().iter_track_plays("7", page_size=2))
    assert [len(page) for page in pages] == [2, 2, 1]
    flat = [item for page in pages for item in page]
    assert [item.view_count for item in flat] == [0, 1, 2, 0, 1]
    assert flat[0].file_paths == ("/m/0.mp3",)
    starts = [headers["X-Plex-Container-Start"] for _m, _p, _q, headers in plex.requests]
    assert starts == ["0", "2", "4"]
    query = plex.requests[0][2]
    assert query["includeFields"] == ["ratingKey,type,viewCount,lastViewedAt,userRating,file"]
    assert query["includeElements"] == ["Media,Part"] and query["type"] == ["10"]
    assert all(method == "GET" for method, *_rest in plex.requests)


def test_a_repeated_page_fails_closed_and_a_stop_ends_between_pages() -> None:
    class Repeating(FakePlex):
        def __call__(self, method: str, url: str, headers: Any, *rest: Any) -> bytes:
            return super().__call__(method, url, {**headers, "X-Plex-Container-Start": "0"}, *rest)

    plex = Repeating(tracks=[FakeTrack(str(key), [f"/m/{key}.mp3"]) for key in range(4)])
    with pytest.raises(PlexIntegrationError, match="repeated"):
        list(plex.client().iter_track_plays("7", page_size=2))
    stopping = FakePlex(tracks=[FakeTrack(str(key), [f"/m/{key}.mp3"]) for key in range(6)])
    pages = stopping.client().iter_track_plays("7", page_size=2, is_cancelled=lambda: True)
    assert list(pages) == [] and stopping.requests == []
    with pytest.raises(ValueError, match="between 1 and"):
        list(stopping.client().iter_track_plays("7", page_size=0))


def test_the_history_is_newest_first_for_the_library_and_after_a_time() -> None:
    plex = _library(Path("."))
    pages = list(plex.client().iter_play_history("7", page_size=2))
    flat = [play for page in pages for play in page]
    # The episode is not a track; every other entry comes once, newest first.
    assert [play.history_id for play in flat] == ["4", "2", "3", "6", "1"]
    assert {play.account_id for play in flat} == {1, 2, 3}
    query = plex.requests[0][2]
    assert query["sort"] == ["viewedAt:desc"] and query["librarySectionID"] == ["7"]
    later = list(plex.client().iter_play_history("7", after=Y2021))
    assert [play.history_id for page in later for play in page] == ["4"]
    assert plex.requests[-1][2]["viewedAt>"] == [str(Y2021)]
    with pytest.raises(ValueError, match="after a Unix time"):
        list(plex.client().iter_play_history("7", after=-1))


def test_the_accounts_are_named_and_the_empty_system_account_is_left_out() -> None:
    accounts = FakePlex().client().list_accounts()
    assert [(item.account_id, item.name) for item in accounts] == [
        (1, "Listener A"),
        (2, "Listener B"),
    ]


# ---- the read ----------------------------------------------------------------------------------
def test_a_read_maps_each_file_and_publishes_once(tmp_path: Path) -> None:
    plex = _library(tmp_path)
    store = PlexPlaysStore(tmp_path / "cache")
    result = _read(plex, tmp_path, store)
    assert result["status"] == "read"
    assert result["tracks"] == 4 and result["outside_mapping"] == 1
    assert result["new_plays"] == 5 and result["accounts"] == 2
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and snapshot.read.history_read
    keys = {(item.rating_key, item.part): item.path_key for item in snapshot.items}
    assert keys[("101", 0)] == _key(tmp_path, "A/one.mp3")
    assert keys[("102", 1)] == _key(tmp_path, "B/two-b.mp3")
    assert ("103", 0) not in keys
    assert snapshot.accounts == {1: "Listener A", 2: "Listener B"}
    assert snapshot.history_plays == {1: 2, 2: 2, 3: 1}
    # Nothing was sent to Plex but reads.
    assert {method for method, *_rest in plex.requests} == {"GET"}
    assert store.holder() is None


def test_a_later_read_adds_only_newer_plays_and_replaces_the_counts(tmp_path: Path) -> None:
    plex = _library(tmp_path)
    store = PlexPlaysStore(tmp_path / "cache")
    first = _read(plex, tmp_path, store)
    plex.tracks[0].plays = 6
    plex.history.append(FakeHistory(7, 1, "101", Y2022 + 60))
    second = _read(plex, tmp_path, store)
    assert second["new_plays"] == 1
    history_query = [query for _m, path, query, _h in plex.requests if "history" in path][-1]
    assert history_query["viewedAt>"] == [str(Y2022 - 1)]
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and snapshot.history_plays[1] == 3
    assert {item.view_count for item in snapshot.items if item.rating_key == "101"} == {6}
    assert snapshot.read.published_at >= str(first["read_at"])
    # Only the newest read is kept.
    assert store.published("config-1") == snapshot.read


def test_a_large_library_is_written_ten_pages_at_a_time(tmp_path: Path) -> None:
    plex = FakePlex(
        tracks=[
            FakeTrack(str(key), [f"{PLEX_ROOT}/x/{key}.mp3"], plays=1) for key in range(10_500)
        ],
        history=[FakeHistory(key, 1, str(key), Y2021 + key) for key in range(10_200)],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    renewals: list[str] = []
    renew = store.renew

    def counted(owner: str, seconds: float, **keywords: Any) -> bool:
        renewals.append(owner)
        return renew(owner, seconds, **keywords)

    store.renew = counted  # type: ignore[method-assign]
    stages: list[str] = []
    stage = store.stage_items

    def staged(read: Any, items: Any) -> None:
        stages.append("items")
        stage(read, items)

    store.stage_items = staged  # type: ignore[method-assign]
    result = _read(plex, tmp_path, store)
    assert result["status"] == "read" and result["tracks"] == 10_500
    assert result["new_plays"] == 10_200
    # 11 pages of tracks: one write of ten pages, then the last; 11 pages of history likewise.
    assert stages == ["items", "items"] and len(renewals) == 4
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and len(snapshot.items) == 10_500
    assert sum(snapshot.history_plays.values()) == 10_200


def test_a_stopped_or_failed_read_publishes_nothing_and_releases_the_claim(tmp_path: Path) -> None:
    plex = _library(tmp_path)
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store, is_cancelled=lambda: True)["status"] == "stopped"
    assert store.published("config-1") is None and store.holder() is None
    plex.machine = "unknown"
    failed = _read(plex, tmp_path, store)
    assert failed["status"] == "failed" and "Verify" in failed["message"]
    assert store.published("config-1") is None and store.holder() is None


def test_a_server_that_keeps_its_history_to_itself_still_gives_your_counts(tmp_path: Path) -> None:
    plex = _library(tmp_path)
    plex.refuse_history = 403
    store = PlexPlaysStore(tmp_path / "cache")
    result = _read(plex, tmp_path, store)
    assert result["status"] == "read" and not result["history_read"]
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and not snapshot.history
    assert "only your own plays" in snapshot.read.history_note
    assert "only your own plays" in whose_note(EVERYONE, snapshot)


def test_only_one_process_reads_at_a_time(tmp_path: Path) -> None:
    plex = _library(tmp_path)
    store = PlexPlaysStore(tmp_path / "cache")
    assert store.claim("other-process", 600)
    assert _read(plex, tmp_path, store)["status"] == "busy"
    assert plex.requests == []
    # An expired claim no longer holds.
    assert store.claim("other-process", -1)
    assert _read(plex, tmp_path, store)["status"] == "read"
    assert store.holder() is None


def test_a_new_server_starts_its_history_again(tmp_path: Path) -> None:
    plex = _library(tmp_path)
    store = PlexPlaysStore(tmp_path / "cache")
    _read(plex, tmp_path, store)
    plex.machine = "machine-2"
    plex.history = [FakeHistory(1, 2, "104", Y2019)]
    _read(plex, tmp_path, store)
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and snapshot.history_plays == {2: 1}
    history_query = [query for _m, path, query, _h in plex.requests if "history" in path][-1]
    assert "viewedAt>" not in history_query


# ---- matching ----------------------------------------------------------------------------------
def _snapshot(tmp_path: Path) -> Any:
    store = PlexPlaysStore(tmp_path / "cache")
    _read(_library(tmp_path), tmp_path, store)
    # The token's account is Listener A (its two tracks are too few for the plays to say).
    name_token_account(tmp_path / "cache", 1)
    snapshot = store.snapshot("config-1")
    assert snapshot is not None
    return snapshot


def test_everyone_counts_your_larger_count_and_the_others_history(tmp_path: Path) -> None:
    snapshot = _snapshot(tmp_path)
    one, two_a, two_b, four = (
        _key(tmp_path, name) for name in ("A/one.mp3", "B/two-a.mp3", "B/two-b.mp3", "C/four.mp3")
    )
    found = plays_by_path(snapshot, EVERYONE)
    # Yours: max(5 counted, 2 in history) = 5, plus Listener B's 1 play.
    assert found.by_path[one].total == 6
    assert dict(found.by_path[one].years) == {2019: 1, 2021: 2}
    assert found.by_path[one].undated == 3
    # 0.8.64 (review T1011c): the two-part item counts once, on its first file, whichever of
    # its files the Library has (the Played filter and track details count it there too).
    assert found.by_path[two_a].total == 4 and two_b not in found.by_path
    assert found.by_path[four].total == 1 and dict(found.by_path[four].years) == {2022: 1}
    assert "everyone in your Plex Home" in found.note
    assert "before Plex started keeping history" in found.note


def test_one_account_counts_only_its_plays(tmp_path: Path) -> None:
    snapshot = _snapshot(tmp_path)
    one, four = _key(tmp_path, "A/one.mp3"), _key(tmp_path, "C/four.mp3")
    other = plays_by_path(snapshot, "listener b", lambda paths: set())
    assert {path: plays.total for path, plays in other.by_path.items()} == {one: 1, four: 1}
    assert other.note == "Plex plays for listener b."
    yours = plays_by_path(snapshot, "Listener A", lambda paths: set())
    assert yours.by_path[one].total == 5 and four not in yours.by_path
    missing = plays_by_path(snapshot, "Nobody", lambda paths: set())
    assert not missing.found and not missing.by_path


def test_a_play_of_an_item_plex_dropped_counts_for_its_old_path(tmp_path: Path) -> None:
    store = PlexPlaysStore(tmp_path / "cache")
    plex = _library(tmp_path)
    _read(plex, tmp_path, store)
    # Plex gives the same file a new item: the old item's plays stay with the file.
    plex.tracks[0] = FakeTrack("201", [f"{PLEX_ROOT}/A/one.mp3"], plays=0)
    _read(plex, tmp_path, store)
    snapshot = store.snapshot("config-1")
    assert snapshot is not None
    found = plays_by_path(snapshot, "Listener B", lambda paths: set())
    assert found.by_path[_key(tmp_path, "A/one.mp3")].total == 1


def test_a_file_outside_the_mapping_has_no_path_key(tmp_path: Path) -> None:
    mapper = _mapper(tmp_path)
    assert path_key_of(mapper, "/elsewhere/three.mp3") is None
    assert path_key_of(mapper, "/share/CACHEDEV1_DATA/Music/A/one.mp3") == _key(
        tmp_path, "A/one.mp3"
    )
    if os.name == "nt":  # letter case folds on Windows only
        assert path_key_of(mapper, f"{PLEX_ROOT}/A/ONE.mp3") == _key(tmp_path, "A/one.mp3")


# ---- freshness ---------------------------------------------------------------------------------
def test_a_read_is_due_after_a_day() -> None:
    now = datetime(2026, 12, 4, 12, tzinfo=UTC)
    read = PlexPlaysRead("k", "c", "s", "7", "x", (now - timedelta(hours=23)).isoformat())
    assert not due(read, now=now)
    old = PlexPlaysRead("k", "c", "s", "7", "x", (now - timedelta(hours=25)).isoformat())
    assert due(old, now=now) and due(None, now=now)
    assert age_text(None) == "never" and age_text(30) == "just now"
    assert age_text(3 * 3600) == "3 h ago" and age_text(5 * 86400) == "5 days ago"


def test_the_keeper_reads_once_when_due_and_reports_its_status(tmp_path: Path) -> None:
    plex = _library(tmp_path)
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    assert keeper.status("config-1")["read_at"] is None
    started = keeper.read_now(lambda: _setup(plex, tmp_path))
    assert started["status"] == "started"
    assert keeper.wait(60)
    status = keeper.status("config-1")
    assert status["read_at"] is not None and not status["due"]
    assert status["tracks"] == 4 and status["outside_mapping"] == 1
    assert status["your_play_count"] == 9 and status["history_plays"] == 5
    # No account's latest play falls on a last played time: whose plays they are is unknown.
    assert not status["your_account_found"]
    assert [
        (item["name"], item["yours"], item["history_plays"]) for item in status["accounts"]
    ] == [
        ("Listener A", False, 2),
        ("Listener B", False, 2),
    ]
    requests = len(plex.requests)
    keeper._tick(lambda: _setup(plex, tmp_path), lambda: "config-1", lambda: False)
    assert len(plex.requests) == requests  # fresh: nothing read
    keeper._tick(lambda: _setup(plex, tmp_path), lambda: None, lambda: False)
    assert len(plex.requests) == requests  # Plex not set up
    keeper._tick(lambda: _setup(plex, tmp_path), lambda: "config-2", lambda: True)
    assert len(plex.requests) == requests  # paused (a draining server)


def test_the_keeper_refuses_while_another_process_reads(tmp_path: Path) -> None:
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    keeper.store.claim("another", 600)
    plex = _library(tmp_path)
    assert keeper.read_now(lambda: _setup(plex, tmp_path))["status"] == "busy"
    assert keeper.status("config-1")["reading_elsewhere"]

    def unconfigured() -> PlexPlaysSetup:
        raise ValueError("Enable Plex integration in Settings before synchronizing.")

    keeper.store.release("another")
    assert keeper.read_now(unconfigured)["status"] == "not_configured"


def test_the_schedule_reads_after_its_first_delay_and_stops(tmp_path: Path) -> None:
    plex = _library(tmp_path)
    keeper = PlexPlaysKeeper(tmp_path / "cache")
    done = threading.Event()

    def setup() -> PlexPlaysSetup:
        done.set()
        return _setup(plex, tmp_path)

    assert keeper.start_schedule(setup, lambda: "config-1", first_delay=0.01, check_every=60)
    assert not keeper.start_schedule(setup, lambda: "config-1")
    assert done.wait(60)
    assert keeper.wait(60)
    assert keeper.stop(timeout=60)
    assert keeper.store.published("config-1") is not None
