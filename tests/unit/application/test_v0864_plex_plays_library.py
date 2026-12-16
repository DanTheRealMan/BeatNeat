"""0.8.64: the whole-library Plex read also gives ratings, finds the token's account and checks
the recent history again.

The Library's Plex filter and a track's details moved from the Duplicates snapshot to this read
(the same symptom as in the Genre explorer). These tests use a fake Plex server
(``plex_plays_support.FakePlex``) and synthetic names only.
"""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.plex_plays_support import FakeHistory, FakePlex, FakeTrack

from beatneat.application.plex_integration import PlexPathMapper
from beatneat.application.plex_plays import (
    EVERYONE,
    HISTORY_RECHECK,
    PlexPlaysSetup,
    library_key_of,
    plays_by_path,
    read_plex_plays,
    track_play_counts,
)
from beatneat.db import plex_plays as plays_cache
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.plex_plays import STORE_NAME, PlexPlaysStore

PLEX_ROOT = "/share/Music"
NOW = 1_800_000_000
DAY = 86_400


def _key(tmp_path: Path, name: str) -> str:
    return library_key_of(normalize_path(tmp_path / "Music" / name))


def _read(plex: FakePlex, tmp_path: Path, store: PlexPlaysStore, **keywords: Any) -> dict[str, Any]:
    setup = PlexPlaysSetup(
        "config-1", "7", plex.client(), PlexPathMapper(str(tmp_path / "Music"), PLEX_ROOT)
    )
    keywords.setdefault("clock", lambda: NOW)
    return read_plex_plays(setup, store, owner="test", pause=0, sleep=lambda _s: None, **keywords)


# ---- ratings -----------------------------------------------------------------------------------
def test_the_read_keeps_your_rating_of_each_track(tmp_path: Path) -> None:
    plex = FakePlex(
        tracks=[
            FakeTrack("1", [f"{PLEX_ROOT}/rated.mp3"], rating=8),
            FakeTrack("2", [f"{PLEX_ROOT}/half.mp3"], rating=7.25),
            FakeTrack("3", [f"{PLEX_ROOT}/unrated.mp3"]),
            FakeTrack("4", [f"{PLEX_ROOT}/zero.mp3"], rating=0),
        ]
    )
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    snapshot = store.snapshot("config-1")
    assert snapshot is not None
    ratings = {item.rating_key: item.user_rating for item in snapshot.items}
    assert ratings == {"1": 8.0, "2": 7.2, "3": None, "4": None}
    summary = store.summary("config-1")
    assert summary is not None and summary["tracks_rated"] == 2


@pytest.mark.parametrize(
    ("query", "index"),
    [
        ("_TRACK_ITEM", "items_by_path_key"),
        ("_TRACK_PLAYS", "history_by_rating_key"),
        ("_PATH_PLAYS", "history_by_path_key"),
    ],
)
def test_a_tracks_details_search_the_lookups(tmp_path: Path, query: str, index: str) -> None:
    # Without them SQLite chose a wider index and read a track's details in ~0.6 s at 150,000
    # tracks (a published read builds the lookups).
    plex = FakePlex(
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"], plays=1)],
        history=[FakeHistory(1, 2, "1", NOW - DAY)],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    _read(plex, tmp_path, store)
    read = store.published("config-1")
    assert read is not None
    scope = {
        "configuration": "config-1",
        "server": read.server_id,
        "read": read.key,
        "path": _key(tmp_path, "one.mp3"),
        "item": "1",
    }
    with closing(sqlite3.connect(store.path)) as db:
        plan = " ".join(
            str(row[-1])
            for row in db.execute("EXPLAIN QUERY PLAN " + getattr(plays_cache, query), scope)
        )
    assert f"INDEX {index}" in plan


# ---- the token's account -----------------------------------------------------------------------
def _home(token_account: int) -> FakePlex:
    """A library whose listing (play counts, last played times) is ``token_account``'s."""

    return FakePlex(
        tracks=[
            FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"], plays=4, last=NOW - 10 * DAY),
            FakeTrack("2", [f"{PLEX_ROOT}/two.mp3"], plays=2, last=NOW - 5 * DAY + 2),
            FakeTrack("3", [f"{PLEX_ROOT}/three.mp3"], plays=1, last=NOW - 4 * DAY),
        ],
        history=[
            FakeHistory(1, token_account, "1", NOW - 10 * DAY),
            FakeHistory(2, token_account, "2", NOW - 5 * DAY),
            FakeHistory(3, 1 if token_account != 1 else 2, "1", NOW - 3 * DAY),
            FakeHistory(4, token_account, "3", NOW - 4 * DAY),
        ],
    )


def test_the_tokens_account_is_found_from_the_plays(tmp_path: Path) -> None:
    store = PlexPlaysStore(tmp_path / "cache")
    result = _read(_home(2), tmp_path, store)
    assert result["status"] == "read" and result["token_account_found"]
    snapshot = store.snapshot("config-1")
    assert snapshot is not None
    assert snapshot.read.token_account == 2 and snapshot.read.token_account_found
    one = _key(tmp_path, "one.mp3")
    # Account 2's plays: max(4 counted, 1 in history); account 1's single play adds to it.
    found = plays_by_path(snapshot, EVERYONE, lambda paths: set())
    assert found.by_path[one].total == 5
    assert plays_by_path(snapshot, "Listener B", lambda paths: set()).by_path[one].total == 4
    assert plays_by_path(snapshot, "Listener A", lambda paths: set()).by_path[one].total == 1
    facts = store.track("config-1", one)
    assert facts is not None and track_play_counts(facts) == (4, 1)


def test_without_a_clear_answer_the_tokens_account_stays_unknown(tmp_path: Path) -> None:
    plex = _home(2)
    # Account 3 plays exactly when account 2 does: no account has most of the matches.
    plex.history.extend(
        [
            FakeHistory(5, 3, "1", NOW - 10 * DAY),
            FakeHistory(6, 3, "2", NOW - 5 * DAY),
            FakeHistory(7, 3, "3", NOW - 4 * DAY),
        ]
    )
    store = PlexPlaysStore(tmp_path / "cache")
    _read(plex, tmp_path, store)
    read = store.published("config-1")
    assert read is not None and read.token is None and not read.token_account_found
    lonely = PlexPlaysStore(tmp_path / "other")
    _read(FakePlex(tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"], plays=3)]), tmp_path, lonely)
    read = lonely.published("config-1")
    assert read is not None and read.token is None and not read.token_account_found


# ---- the recent history, checked again ---------------------------------------------------------
def test_a_later_read_keeps_plays_plex_no_longer_lists(tmp_path: Path) -> None:
    plex = FakePlex(
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"])],
        history=[
            FakeHistory(1, 1, "1", NOW - 40 * DAY),
            FakeHistory(2, 2, "1", NOW - 10 * DAY),
            FakeHistory(3, 2, "1", NOW - 2 * DAY),
        ],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    _read(plex, tmp_path, store)
    # Someone removed two plays in Plex: one inside the window, one older than it.
    plex.history = [entry for entry in plex.history if entry.history_id == 3]
    # 0.8.64 (review T1011d): a read only adds plays, however many reads miss one.
    for _read_again in range(2):
        result = _read(plex, tmp_path, store)
        assert result["dropped_plays"] == 0 and result["new_plays"] == 0
        snapshot = store.snapshot("config-1")
        assert snapshot is not None and snapshot.history_plays == {1: 1, 2: 2}
    window = NOW - int(HISTORY_RECHECK.total_seconds())
    history_query = [query for _m, path, query, _h in plex.requests if "history" in path][-1]
    assert history_query["viewedAt>"] == [str(window)]
    # Read all plays again lists everything, twice. 0.8.64 (review T1011e): unless the server
    # says the token is its admin's, only plays of the accounts the lists named can go.
    result = _read(plex, tmp_path, store, again=True)
    assert result["dropped_plays"] == 1 and result["new_plays"] == 0
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and snapshot.history_plays == {1: 1, 2: 1}
    # The admin's token sees every account's plays, so the other account's play goes too.
    plex.admin = True
    result = _read(plex, tmp_path, store, again=True)
    assert result["dropped_plays"] == 1 and result["new_plays"] == 0
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and snapshot.history_plays == {2: 1}
    read = store.published("config-1")
    assert read is not None and read.dropped == 1


def test_nothing_is_dropped_when_the_history_is_not_read(tmp_path: Path) -> None:
    plex = FakePlex(
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"])],
        history=[FakeHistory(1, 2, "1", NOW - 2 * DAY)],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    _read(plex, tmp_path, store)
    plex.history = []
    plex.refuse_history = 403
    result = _read(plex, tmp_path, store)
    assert result["status"] == "read" and result["dropped_plays"] == 0
    # A read without the history counts none of it (review item 13), but keeps it.
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and snapshot.history_plays == {}
    plex.refuse_history = None
    plex.history = [FakeHistory(1, 2, "1", NOW - 2 * DAY)]
    result = _read(plex, tmp_path, store)
    assert result["dropped_plays"] == 0 and result["new_plays"] == 0
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and snapshot.history_plays == {2: 1}


def test_a_stopped_read_drops_nothing(tmp_path: Path) -> None:
    class Stopping(FakePlex):
        """Asked to stop once it lists the history."""

        def __call__(self, method: str, url: str, *rest: Any) -> bytes:
            stop.append("history" in url)
            return super().__call__(method, url, *rest)

    stop: list[bool] = []
    plex = Stopping(
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"])],
        history=[FakeHistory(1, 2, "1", NOW - 2 * DAY), FakeHistory(2, 2, "1", NOW - DAY)],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    _read(plex, tmp_path, store)
    plex.history = plex.history[1:]
    stop.clear()
    result = _read(plex, tmp_path, store, is_cancelled=lambda: any(stop))
    assert result["status"] == "stopped" and plex.paths("history")
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and snapshot.history_plays == {2: 2}
    with closing(sqlite3.connect(store.path)) as db:
        assert db.execute("SELECT COUNT(*) FROM listed").fetchone()[0] == 0


# ---- the Library's facets and a track ----------------------------------------------------------
def _facets(tmp_path: Path) -> PlexPlaysStore:
    plex = FakePlex(
        tracks=[
            FakeTrack("1", [f"{PLEX_ROOT}/played.mp3"], plays=2, rating=6),
            FakeTrack("2", [f"{PLEX_ROOT}/other.mp3"]),
            FakeTrack("3", [f"{PLEX_ROOT}/never.mp3"]),
            FakeTrack("4", [f"{PLEX_ROOT}/Café.mp3"], rating=9),
        ],
        history=[
            FakeHistory(1, 2, "2", NOW - 2 * DAY),
            FakeHistory(2, 2, "9", NOW - DAY),
        ],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    _read(plex, tmp_path, store)
    return store


def test_the_library_facets_list_paths_by_what_plex_holds(tmp_path: Path) -> None:
    store = _facets(tmp_path)

    def paths(facet: Any) -> set[str]:
        return set(json.loads(store.library_paths("config-1", facet)))

    played, other, never, cafe = (
        _key(tmp_path, name) for name in ("played.mp3", "other.mp3", "never.mp3", "Café.mp3")
    )
    decomposed = unicodedata.normalize("NFD", cafe)
    assert paths("matched") == {played, other, never, cafe, decomposed}
    assert paths("rated") == {played, cafe, decomposed}
    # Yours (a play count) or anyone's (a play in the history).
    assert paths("played") == {played, other}
    assert store.library_paths("other-config", "matched") == "[]"
    assert PlexPlaysStore(tmp_path / "none").library_paths("config-1", "matched") == "[]"


def test_a_new_read_replaces_the_remembered_facet(tmp_path: Path) -> None:
    store = _facets(tmp_path)
    before = json.loads(store.library_paths("config-1", "played"))
    plex = FakePlex(tracks=[FakeTrack("3", [f"{PLEX_ROOT}/never.mp3"], plays=1)])
    _read(plex, tmp_path, PlexPlaysStore(tmp_path / "cache"))
    after = json.loads(store.library_paths("config-1", "played"))
    assert after != before and _key(tmp_path, "never.mp3") in after


def test_a_track_gives_its_match_rating_and_everyones_plays(tmp_path: Path) -> None:
    store = _facets(tmp_path)
    played = store.track("config-1", _key(tmp_path, "played.mp3"))
    assert played is not None and played.matched and played.user_rating == 6.0
    assert track_play_counts(played) == (2, 0)
    other = store.track("config-1", _key(tmp_path, "other.mp3"))
    assert other is not None and track_play_counts(other) == (0, 1)
    missing = store.track("config-1", _key(tmp_path, "nowhere.mp3"))
    assert missing is not None and not missing.matched and missing.history == {}
    assert store.track("other-config", _key(tmp_path, "played.mp3")) is None


def test_a_cache_from_an_earlier_build_gains_the_new_columns(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    cache.mkdir()
    with closing(sqlite3.connect(cache / STORE_NAME)) as db:
        db.executescript(
            "CREATE TABLE reads (key TEXT PRIMARY KEY, configuration TEXT NOT NULL, "
            "server_id TEXT NOT NULL, library_key TEXT NOT NULL, started_at TEXT NOT NULL, "
            "published_at TEXT, tracks INTEGER NOT NULL DEFAULT 0, "
            "outside INTEGER NOT NULL DEFAULT 0, history_read INTEGER NOT NULL DEFAULT 0, "
            "history_note TEXT NOT NULL DEFAULT '');"
            "CREATE TABLE items (read TEXT NOT NULL, rating_key TEXT NOT NULL, "
            "part INTEGER NOT NULL, path_key TEXT NOT NULL, view_count INTEGER NOT NULL, "
            "last_viewed_at INTEGER, PRIMARY KEY (read, rating_key, part)) WITHOUT ROWID;"
        )
    store = PlexPlaysStore(cache)
    assert store.published("config-1") is None
    _read(FakePlex(tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"], rating=5)]), tmp_path, store)
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and snapshot.items[0].user_rating == 5.0
