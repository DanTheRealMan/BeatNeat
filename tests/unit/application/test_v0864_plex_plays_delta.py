"""0.8.64 (review T1011b): the Plex plays cache keeps what Plex still holds, and whose plays
they are stays unknown unless the plays clearly say.

* The token's account is named only when the plays clearly say (enough tracks, no rival);
  otherwise it stays unknown: the listing's counts stay this connection's, Everyone counts the
  larger of a track's play count and its history count, and one account counts its history.
* A history listing that changed while it was read (a page repeating part of an earlier one)
  never prunes the cache: the read tries again, then fails and the last read stays.
* A read never drops a stored play, whatever it fetched to fill a gap (review T1011d); only
  Read all plays again does, when two full lists agree (see test_v0864_plex_plays_confirmed.py).
* A track's details include the plays its file had under an earlier item.
* An automation mark in another spelling (spacing, key order) is the same mark.

Fake Plex server and synthetic names only.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
from tests.unit.application.genre_history_support import TRACKS, build_library
from tests.unit.application.plex_plays_support import SERVER, FakeHistory, FakePlex, FakeTrack
from tests.unit.application.test_v0864_plex_plays_library import DAY, NOW, PLEX_ROOT, _key, _read
from tests.unit.db.test_library_plex_facet import _publish

from beatneat.application import plex_plays
from beatneat.application.genre_history.plays import PlexPlays
from beatneat.application.plex_integration import PlexClient, PlexListingChangedError
from beatneat.application.plex_plays import EVERYONE, plays_by_path, track_play_counts
from beatneat.automation.analytics_operations import AnalyticsOperations
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.plex_plays import PlexHistoryEntry, PlexPlaysItem, PlexPlaysStore
from beatneat.domain.analytics import AnalyticsFacet
from beatneat.domain.genre_marks import GenreMark
from beatneat.ui.library_track_evidence import _plex_fields


def _status(tmp_path: Path) -> dict[str, Any]:
    return plex_plays.PlexPlaysKeeper(tmp_path / "cache").status("config-1")


# ---- whose plays ---------------------------------------------------------------------------------
def test_one_play_beside_a_clock_skew_leaves_the_account_unknown(tmp_path: Path) -> None:
    last = NOW - DAY
    plex = FakePlex(
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"], plays=1, last=last)],
        # Listener B's play is six seconds off (a clock skew); Listener A's falls on the time.
        history=[FakeHistory(1, 2, "1", last - 6), FakeHistory(2, 1, "1", last)],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    result = _read(plex, tmp_path, store)
    assert result["status"] == "read" and not result["token_account_found"]
    status = _status(tmp_path)
    assert not status["your_account_found"]
    assert not any(account["yours"] for account in status["accounts"])


def test_two_accounts_playing_at_once_leave_the_account_unknown(tmp_path: Path) -> None:
    last = NOW - DAY
    plex = FakePlex(
        tracks=[
            FakeTrack(str(key), [f"{PLEX_ROOT}/{key}.mp3"], plays=2, last=last - key * DAY)
            for key in range(1, 5)
        ],
        history=[
            FakeHistory(key * 10 + account, account, str(key), last - key * DAY)
            for key in range(1, 5)
            for account in (1, 2)
        ],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    status = _status(tmp_path)
    assert not status["your_account_found"]
    assert not any(account["yours"] for account in status["accounts"])


def test_an_unknown_account_keeps_the_listing_counts_with_the_connection(tmp_path: Path) -> None:
    # This connection's account never played the track; Listener A did, once.
    plex = FakePlex(
        tracks=[
            FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"]),
            FakeTrack("2", [f"{PLEX_ROOT}/two.mp3"], plays=3, last=NOW - 50 * DAY),
        ],
        history=[FakeHistory(1, 1, "1", NOW - DAY), FakeHistory(2, 1, "2", NOW - 2 * DAY)],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    one = store.track("config-1", _key(tmp_path, "one.mp3"))
    assert one is not None and not one.read.token_account_found
    assert track_play_counts(one) == (0, 1)
    # The connection's three plays may include Listener A's: the larger counts, never twice.
    two = store.track("config-1", _key(tmp_path, "two.mp3"))
    assert two is not None and track_play_counts(two) == (3, 0)
    snapshot = store.snapshot("config-1")
    assert snapshot is not None
    everyone = plays_by_path(snapshot, EVERYONE, lambda paths: paths)
    assert everyone.by_path[_key(tmp_path, "one.mp3")].total == 1
    assert everyone.by_path[_key(tmp_path, "two.mp3")].total == 3
    assert everyone.by_path[_key(tmp_path, "two.mp3")].undated == 2
    assert "couldn't tell" in everyone.note
    fields = {label: (value, tip) for label, value, tip in _plex_fields(two, datetime.now(UTC))}
    assert fields["Plex plays"][0] == "3" and "couldn't tell" in fields["Plex plays"][1]
    # One account: its history only (the listing is not known to be its).
    listener = plays_by_path(snapshot, "Listener A", lambda paths: paths)
    assert {path: plays.total for path, plays in listener.by_path.items()} == {
        _key(tmp_path, "one.mp3"): 1,
        _key(tmp_path, "two.mp3"): 1,
    }


def test_the_account_is_named_when_three_tracks_last_plays_are_its(tmp_path: Path) -> None:
    plex = FakePlex(
        tracks=[
            FakeTrack(str(key), [f"{PLEX_ROOT}/{key}.mp3"], plays=2, last=NOW - key * DAY)
            for key in range(1, 4)
        ],
        history=[
            *(FakeHistory(key, 2, str(key), NOW - key * DAY + 1) for key in range(1, 4)),
            # Listener A played track 1 earlier: no match, and no rival.
            FakeHistory(9, 1, "1", NOW - 20 * DAY),
        ],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["token_account_found"]
    status = _status(tmp_path)
    assert [(item["name"], item["yours"]) for item in status["accounts"]] == [
        ("Listener A", False),
        ("Listener B", True),
    ]


# ---- a listing that changed while it was read ----------------------------------------------------
class _TwoAtATime(PlexClient):
    def iter_play_history(self, library_key: str, **keywords: Any) -> Any:
        return super().iter_play_history(library_key, page_size=2, **keywords)


class _OverlappingHistory(FakePlex):
    """Its second history page repeats one entry of the first and loses the oldest, with the
    window and total asked for (``overlaps``: how many history reads do so)."""

    overlaps = 0

    def client(self, **keywords: Any) -> PlexClient:
        return _TwoAtATime(SERVER, token="synthetic-token", transport=self, **keywords)

    def __call__(self, method: str, url: str, headers: Any, *rest: Any) -> bytes:
        body = json.loads(super().__call__(method, url, headers, *rest))
        if urlparse(url).path.endswith("/history/all"):
            start = int(headers["X-Plex-Container-Start"])
            container = body["MediaContainer"]
            if self.overlaps and start == 2:
                self.overlaps -= 1
                container["Metadata"] = [self._entry(entry) for entry in self.history[1:3]]
            container.update(offset=start, size=len(container["Metadata"]), totalSize=4)
        return json.dumps(body).encode()


def _four_plays() -> _OverlappingHistory:
    return _OverlappingHistory(
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"])],
        history=[FakeHistory(key, 2, "1", NOW - (5 - key) * DAY) for key in (4, 3, 2, 1)],
    )


def test_a_page_repeating_part_of_an_earlier_one_is_a_changed_listing() -> None:
    plex = _four_plays()
    plex.overlaps = 1
    with pytest.raises(PlexListingChangedError, match="changed while it was read"):
        list(plex.client().iter_play_history("7"))


def test_a_partly_overlapping_page_never_drops_a_play_still_on_plex(tmp_path: Path) -> None:
    plex = _four_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 4
    before = store.published("config-1")
    plex.overlaps = 99
    result = _read(plex, tmp_path, store)
    assert result["status"] == "failed" and "changed while it was read" in result["message"]
    assert store.published("config-1") == before
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and snapshot.history_plays == {2: 4}


def test_a_listing_that_changed_once_is_read_again(tmp_path: Path) -> None:
    plex = _four_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 4
    plex.overlaps = 1
    result = _read(plex, tmp_path, store)
    assert result["status"] == "read" and result["dropped_plays"] == 0, result
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and snapshot.history_plays == {2: 4}


# ---- a read only adds plays ----------------------------------------------------------------------
def test_an_older_play_stays_after_the_first_read_in_more_than_30_days(tmp_path: Path) -> None:
    old = FakeHistory(1, 2, "1", NOW - 45 * DAY)
    plex = FakePlex(tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"])], history=[old])
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store, clock=lambda: NOW - 43 * DAY)["new_plays"] == 1
    # The gap is filled from the newest stored play.
    recent = [FakeHistory(3, 2, "1", NOW - DAY), FakeHistory(4, 2, "1", NOW - 2 * DAY)]
    plex.history = [FakeHistory(2, 2, "1", NOW - 33 * DAY), *recent]
    result = _read(plex, tmp_path, store)
    assert result["new_plays"] == 3 and result["dropped_plays"] == 0, result
    history = [query for _m, path, query, _h in plex.requests if "history" in path][-1]
    assert history["viewedAt>"] == [str(NOW - 45 * DAY - 1)]
    # 0.8.64 (review T1011d): a play Plex no longer lists stays, inside the 30 days too, until
    # Read all plays again drops it (and the older one).
    plex.history = plex.history[:2]
    assert _read(plex, tmp_path, store)["dropped_plays"] == 0
    assert _read(plex, tmp_path, store)["dropped_plays"] == 0
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and snapshot.history_plays == {2: 4}
    assert _read(plex, tmp_path, store, again=True)["dropped_plays"] == 2
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and snapshot.history_plays == {2: 2}


# ---- only the accounts Plex listed are checked ---------------------------------------------------
def test_a_narrower_history_does_not_delete_another_accounts_play(tmp_path: Path) -> None:
    own = FakeHistory(1, 1, "1", NOW - DAY)
    other = FakeHistory(2, 2, "1", NOW - 2 * DAY)
    plex = FakePlex(
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"], plays=1, last=own.viewed_at)],
        history=[own, other],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 2
    # The same configuration now answers with Listener A's plays only.
    plex.history = [own]
    result = _read(plex, tmp_path, store)
    assert result["status"] == "read" and result["dropped_plays"] == 0, result
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and snapshot.history_plays == {1: 1, 2: 1}


def test_one_accounts_only_recent_play_missing_is_kept_and_comes_back(tmp_path: Path) -> None:
    recent = FakeHistory(4, 2, "1", NOW - DAY)
    old = FakeHistory(3, 2, "1", NOW - 40 * DAY)
    plex = FakePlex(tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"])], history=[old, recent])
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 2
    # 0.8.64 (review T1011c): Plex lists nothing of the last 30 days now, so no play of
    # Listener B at all: an empty answer cannot tell a removal from a narrower view.
    plex.history = [old]
    assert _read(plex, tmp_path, store)["dropped_plays"] == 0
    assert _read(plex, tmp_path, store)["dropped_plays"] == 0
    listener_b = next(
        item for item in _status(tmp_path)["accounts"] if item["name"] == "Listener B"
    )
    assert not listener_b["in_last_read"]
    plex.history = [old, recent]
    result = _read(plex, tmp_path, store)
    assert result["new_plays"] == 0 and result["dropped_plays"] == 0
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and snapshot.history_plays == {2: 2}


def test_a_removed_play_stays_until_read_all_plays_again(tmp_path: Path) -> None:
    kept = FakeHistory(1, 2, "1", NOW - DAY)
    removed = FakeHistory(2, 2, "1", NOW - 2 * DAY)
    plex = FakePlex(tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"])], history=[kept, removed])
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 2
    plex.history = [kept]
    # 0.8.64 (review T1011d): reads in a row without it prove nothing; the owner's Read all
    # plays again drops it.
    assert _read(plex, tmp_path, store)["dropped_plays"] == 0
    assert _read(plex, tmp_path, store)["dropped_plays"] == 0
    assert _read(plex, tmp_path, store, again=True)["dropped_plays"] == 1


def test_an_account_with_no_play_listed_keeps_its_plays(tmp_path: Path) -> None:
    plays = [
        FakeHistory(1, 1, "1", NOW - DAY),
        FakeHistory(2, 2, "1", NOW - 2 * DAY),
        FakeHistory(3, 3, "1", NOW - 3 * DAY),
    ]
    plex = FakePlex(tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"])], history=plays)
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 3
    # 0.8.64 (review T1011c): Listener B's only play is not listed. The others' plays say
    # nothing about what this connection may see of Listener B, so it stays.
    plex.history = [plays[0], plays[2]]
    assert _read(plex, tmp_path, store)["dropped_plays"] == 0
    assert _read(plex, tmp_path, store)["dropped_plays"] == 0
    snapshot = store.snapshot("config-1")
    assert snapshot is not None and snapshot.history_plays == {1: 1, 2: 1, 3: 1}
    seen = {item["name"]: item["in_last_read"] for item in _status(tmp_path)["accounts"]}
    assert seen["Listener A"] and not seen["Listener B"]


# ---- a track's details after Plex gave its file a new item ---------------------------------------
def test_track_details_keep_the_plays_of_the_files_earlier_item(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    key = normalize_path(tmp_path / "Music" / "one.mp3")
    _publish(cache, [PlexPlaysItem("1", 0, key, 0)], [PlexHistoryEntry("h1", 2, "1", NOW - DAY)])
    # Plex lists the same file under a new item, with a play of its own.
    _publish(cache, [PlexPlaysItem("2", 0, key, 0)], [PlexHistoryEntry("h2", 1, "2", NOW)])
    store = PlexPlaysStore(cache)
    snapshot = store.snapshot("known")
    assert snapshot is not None
    assert plays_by_path(snapshot, EVERYONE, lambda paths: paths).by_path[key].total == 2
    facts = store.track("known", key)
    assert facts is not None and facts.matched and facts.rating_key == "2"
    assert facts.history == {1: 1, 2: 1}
    assert sum(track_play_counts(facts)) == 2


# ---- a mark in another spelling ------------------------------------------------------------------
def test_a_reformatted_played_mark_opens_the_same_tracks(tmp_path: Path) -> None:
    factory, _ = build_library(tmp_path, TRACKS[:1])
    track = f"{PLEX_ROOT}/000 {TRACKS[0].title}.mp3"
    plex = FakePlex(tracks=[FakeTrack("1", [track], plays=1)])
    assert _read(plex, tmp_path, PlexPlaysStore(tmp_path / "cache"))["status"] == "read"
    source = PlexPlays(tmp_path / "cache", "config-1")
    api = AnalyticsOperations(factory, document=lambda value: value, plays_sources=lambda: [source])
    mark = GenreMark("played", family="rock", grain="year", period="unknown")
    canonical = mark.facet()
    expected = api.tracks(facet=canonical.document())
    assert expected["total"] == 1
    spaced = json.dumps(json.loads(canonical.value), indent=2, sort_keys=True)
    actual = api.tracks(facet=AnalyticsFacet(canonical.dimension, spaced).document())
    assert actual["total"] == 1 and actual["items"] == expected["items"]
