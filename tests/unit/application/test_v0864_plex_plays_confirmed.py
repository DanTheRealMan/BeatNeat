"""0.8.64 (reviews T1011c and T1011d): the Plex plays cache names the token's account only on
positive evidence, never drops a play on its absence, and counts an item's plays on one path
everywhere.

* The token is account 1 only when the server's admin check answers and its root reports it is
  signed in to Plex; a refusal (401, 403, 404) says nothing and never marks the token refused.
  Otherwise a complete history's plays name the account only when nothing contradicts them: no
  other account matching any track, no play later than a track's last played time, no play on a
  track listed as never played. An incomplete history names none.
* A read only adds plays. Read all plays again lists the whole history twice and drops the plays
  both lists left out, only when both were complete and alike; otherwise it changes nothing. A
  row that could not be read (no account, an array for its type) makes a read incomplete.
* An item counts once, on its first file; several items on one path add up there; a play count
  Plex carried over to a new item is not added to the old item's history. The figures, the
  Library's Played filter and track details agree.

Fake Plex server and synthetic names only.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest
from tests.unit.application.plex_plays_support import FakeHistory, FakePlex, FakeTrack
from tests.unit.application.test_v0864_plex_plays_library import DAY, NOW, PLEX_ROOT, _key, _read

from beatneat.application import plex_integration
from beatneat.application.plex_plays import (
    EVERYONE,
    KEPT_CHANGED,
    KEPT_REFUSED,
    PlexPlaysKeeper,
    plays_by_path,
    track_play_counts,
)
from beatneat.db.plex_plays import PlexPlaysStore

LAST = NOW - DAY


def _tracks(count: int, last: int | None = LAST) -> list[FakeTrack]:
    return [
        FakeTrack(str(key), [f"{PLEX_ROOT}/{key}.mp3"], plays=1, last=last)
        for key in range(1, count + 1)
    ]


def _token(store: PlexPlaysStore) -> int | None:
    read = store.published("config-1")
    assert read is not None
    return read.token


def _accounts(tmp_path: Path) -> dict[str, dict[str, Any]]:
    status = PlexPlaysKeeper(tmp_path / "cache").status("config-1")
    return {item["name"]: item for item in status["accounts"]}


# ---- whose plays ---------------------------------------------------------------------------------
def test_the_server_naming_the_token_its_admins_names_the_first_account(tmp_path: Path) -> None:
    # The plays alone could not say (one track, another account's play).
    plex = FakePlex(tracks=_tracks(1, None), history=[FakeHistory(1, 2, "1", LAST)], admin=True)
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["token_account_found"]
    assert _token(store) == 1 and plex.paths("/myplex/account")
    accounts = _accounts(tmp_path)
    assert accounts["Listener A"]["yours"] and not accounts["Listener B"]["yours"]


def test_an_admin_answer_from_a_server_not_signed_in_says_nothing(tmp_path: Path) -> None:
    # 0.8.64 (review T1011d): the answer counts only with the root reporting it signed in.
    plex = FakePlex(
        tracks=_tracks(1, None),
        history=[FakeHistory(1, 2, "1", LAST)],
        admin=True,
        signed_in=False,
    )
    store = PlexPlaysStore(tmp_path / "cache")
    assert not _read(plex, tmp_path, store)["token_account_found"]
    assert _token(store) is None


@pytest.mark.parametrize("status", [401, 403, 404])
def test_a_refused_admin_check_says_nothing_and_the_plays_still_decide(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    # 0.8.64 (review T1011d): a refusal is no evidence either way, and the probe never tells
    # the shared credential check the token was refused.
    rejected: list[dict[str, Any]] = []
    monkeypatch.setattr(
        plex_integration.CREDENTIALS, "rejected", lambda *_a, **k: rejected.append(k)
    )
    history = [FakeHistory(key, 1, str(key), LAST) for key in range(1, 4)]
    plex = _Refusing(tracks=_tracks(3), history=history, refuse_admin=status)
    store = PlexPlaysStore(tmp_path / "cache")
    result = _read(plex, tmp_path, store)
    assert result["status"] == "read" and result["token_account_found"], result
    assert _token(store) == 1 and plex.paths("/myplex/account")
    assert rejected == []


def test_the_admin_check_answers_nothing_but_true_or_none(monkeypatch: pytest.MonkeyPatch) -> None:
    rejected: list[dict[str, Any]] = []
    monkeypatch.setattr(
        plex_integration.CREDENTIALS, "rejected", lambda *_a, **k: rejected.append(k)
    )
    for status in (401, 403, 404):
        assert _Refusing(refuse_admin=status).client().token_is_admin() is None
    assert FakePlex(admin=True).client().token_is_admin() is True
    assert FakePlex().client().token_is_admin() is None
    assert rejected == []
    # Any other request refused with 401 still tells it.
    with pytest.raises(plex_integration.PlexAccessRefusedError):
        next(iter(FakePlex(refuse_history=401).client().iter_play_history("7")))
    assert [item["http_status"] for item in rejected] == [401]


def test_the_root_says_whether_the_server_is_signed_in() -> None:
    assert FakePlex().client().status().signed_in is True
    assert FakePlex(signed_in=False).client().status().signed_in is False


def test_an_incomplete_history_names_no_account(tmp_path: Path) -> None:
    # 0.8.64 (review T1011d): Listener A's three rows come without their account, so only
    # Listener B seems to match; an incomplete history can't say whose the listing is.
    plex = _Answering(
        tracks=_tracks(3),
        history=[
            *(FakeHistory(key, 1, str(key), LAST) for key in range(1, 4)),
            *(FakeHistory(key + 3, 2, str(key), LAST) for key in range(1, 4)),
        ],
    )
    plex.no_account = frozenset({1, 2, 3})
    store = PlexPlaysStore(tmp_path / "cache")
    result = _read(plex, tmp_path, store)
    assert result["status"] == "read" and not result["history_complete"]
    assert not result["token_account_found"] and _token(store) is None


def test_another_accounts_match_on_one_track_leaves_the_account_unknown(tmp_path: Path) -> None:
    plex = FakePlex(
        tracks=_tracks(4),
        history=[
            *(FakeHistory(key, 2, str(key), LAST) for key in range(1, 5)),
            FakeHistory(9, 1, "1", LAST),
        ],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    assert not _read(plex, tmp_path, store)["token_account_found"]
    assert _token(store) is None
    assert not any(item["yours"] for item in _accounts(tmp_path).values())


def test_a_play_later_than_the_listed_time_leaves_the_account_unknown(tmp_path: Path) -> None:
    plex = FakePlex(
        tracks=_tracks(5),
        history=[
            *(FakeHistory(key, 2, str(key), LAST) for key in range(1, 5)),
            FakeHistory(5, 2, "5", LAST + 60),
        ],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    assert not _read(plex, tmp_path, store)["token_account_found"]


def test_plays_on_tracks_listed_unplayed_leave_the_account_unknown(tmp_path: Path) -> None:
    plex = FakePlex(
        tracks=[*_tracks(3), FakeTrack("4", [f"{PLEX_ROOT}/4.mp3"])],
        history=[
            *(FakeHistory(key, 2, str(key), LAST) for key in range(1, 4)),
            FakeHistory(4, 2, "4", LAST - DAY),
        ],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    assert not _read(plex, tmp_path, store)["token_account_found"]


def test_a_play_made_while_the_listing_was_read_is_no_contradiction(tmp_path: Path) -> None:
    plex = FakePlex(
        tracks=_tracks(3),
        history=[
            *(FakeHistory(key, 2, str(key), LAST) for key in range(1, 4)),
            # After the read began (the listing was read before it).
            FakeHistory(4, 2, "1", NOW + 10),
        ],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["token_account_found"]
    assert _token(store) == 2


@dataclass
class _Refusing(FakePlex):
    """Its admin check refuses with ``refuse_admin`` (an HTTP status)."""

    refuse_admin: int = 403

    def __call__(self, method: str, url: str, headers: Any, *rest: Any) -> bytes:
        if urlparse(url).path == "/myplex/account":
            self.requests.append((method, "/myplex/account", {}, dict(headers)))
            raise plex_integration._http_error(self.refuse_admin)
        return super().__call__(method, url, headers, *rest)


# ---- a read only adds plays ----------------------------------------------------------------------
class _Answering(FakePlex):
    """Its history answers leave out the plays in ``hidden`` and send those in ``no_account``
    without their account (a track row the read cannot use) and those in ``array_type`` with an
    array for their type. ``changing`` leaves out the plays in it on every other full list."""

    hidden: frozenset[int] = frozenset()
    no_account: frozenset[int] = frozenset()
    array_type: frozenset[int] = frozenset()
    changing: frozenset[int] = frozenset()
    lists: int = 0

    def __call__(self, method: str, url: str, headers: Any, *rest: Any) -> bytes:
        body = json.loads(super().__call__(method, url, headers, *rest))
        if urlparse(url).path.endswith("/history/all"):
            container = body["MediaContainer"]
            if headers.get("X-Plex-Container-Start", "0") == "0":
                self.lists += 1
            hidden = self.hidden | (self.changing if self.lists % 2 else frozenset())
            rows = [row for row in container["Metadata"] if _id(row) not in hidden]
            for row in rows:
                if _id(row) in self.no_account:
                    del row["accountID"]
                if _id(row) in self.array_type:
                    row["type"] = ["track"]
            # One page holds the whole history here: its size and total are its rows.
            container.update(Metadata=rows, size=len(rows), totalSize=len(rows))
        return json.dumps(body).encode()


def _id(row: dict[str, Any]) -> int:
    return int(str(row["historyKey"]).rsplit("/", 1)[1])


def _two_plays() -> _Answering:
    return _Answering(
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"])],
        history=[FakeHistory(1, 2, "1", NOW - DAY), FakeHistory(2, 2, "1", NOW - 2 * DAY)],
    )


def _plays(store: PlexPlaysStore) -> dict[int, int]:
    snapshot = store.snapshot("config-1")
    assert snapshot is not None
    return dict(snapshot.history_plays)


def test_a_play_plex_no_longer_lists_stays_counted(tmp_path: Path) -> None:
    # 0.8.64 (review T1011d): Plex's paged history can't prove a play is gone (a listing
    # reordered between pages can leave the same play out of reads in a row).
    plex = _two_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 2
    plex.hidden = frozenset({2})
    for day in range(1, 5):
        result = _read(plex, tmp_path, store, clock=lambda day=day: NOW + day * DAY)
        assert result["status"] == "read" and result["dropped_plays"] == 0, result
    assert _plays(store) == {2: 2}


def test_read_all_plays_again_drops_a_play_both_lists_leave_out(tmp_path: Path) -> None:
    plex = _two_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 2
    plex.hidden = frozenset({2})
    before = len(plex.paths("/history/all"))
    result = _read(plex, tmp_path, store, again=True)
    assert result["status"] == "read" and result["again"], result
    assert result["dropped_plays"] == 1 and _plays(store) == {2: 1}
    # Two full lists (no time filter), one after the other.
    lists = [query for _m, path, query, _h in plex.requests if "history" in path][before:]
    assert len(lists) == 2 and all("viewedAt>" not in query for query in lists)
    read = store.published("config-1")
    assert read is not None and read.dropped == 1
    assert PlexPlaysKeeper(tmp_path / "cache").status("config-1")["plays_dropped"] == 1


def test_read_all_plays_again_keeps_the_plays_when_the_lists_differ(tmp_path: Path) -> None:
    plex = _two_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 2
    published = store.published("config-1")
    plex.changing = frozenset({2})
    result = _read(plex, tmp_path, store, again=True)
    assert result["status"] == "kept" and result["message"] == KEPT_CHANGED, result
    assert _plays(store) == {2: 2}
    assert store.published("config-1") == published


def test_read_all_plays_again_lists_a_row_without_its_account_by_its_id(
    tmp_path: Path,
) -> None:
    # 0.8.64 (review T1011e): an entry with its id but without its account is listed, so its
    # stored play stays, and it no longer stops the re-read (an entry without an id does).
    plex = _two_plays()
    plex.admin = True
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 2
    plex.hidden, plex.no_account = frozenset({2}), frozenset({1})
    result = _read(plex, tmp_path, store, again=True)
    assert result["status"] == "read" and result["dropped_plays"] == 1, result
    assert _plays(store) == {2: 1}


def test_read_all_plays_again_keeps_the_plays_when_plex_refuses_the_history(
    tmp_path: Path,
) -> None:
    plex = _two_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 2
    published = store.published("config-1")
    plex.refuse_history = 403
    result = _read(plex, tmp_path, store, again=True)
    assert result["status"] == "kept" and result["message"] == KEPT_REFUSED, result
    assert store.published("config-1") == published and _plays(store) == {2: 2}


def test_a_track_row_without_its_account_makes_the_read_incomplete(tmp_path: Path) -> None:
    plex = _two_plays()
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["history_complete"]
    plex.hidden = frozenset({2})
    plex.no_account = frozenset({1})
    result = _read(plex, tmp_path, store)
    assert result["status"] == "read" and not result["history_complete"]
    assert result["dropped_plays"] == 0 and _plays(store) == {2: 2}


def test_a_row_with_an_array_for_its_type_is_skipped_and_makes_the_read_incomplete(
    tmp_path: Path,
) -> None:
    # 0.8.64 (review T1011d): it failed the whole read ("unhashable type: 'list'").
    plex = _two_plays()
    plex.array_type = frozenset({1})
    store = PlexPlaysStore(tmp_path / "cache")
    result = _read(plex, tmp_path, store)
    assert result["status"] == "read" and not result["history_complete"], result
    assert result["new_plays"] == 1 and _plays(store) == {2: 1}


def test_an_empty_answer_keeps_the_only_accounts_plays(tmp_path: Path) -> None:
    plex = FakePlex(
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"])],
        history=[FakeHistory(1, 1, "1", NOW - DAY)],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["new_plays"] == 1
    assert _accounts(tmp_path)["Listener A"]["in_last_read"]
    # Another connection, or a narrower view: Plex answers with no play at all.
    plex.history = []
    for _attempt in range(3):
        result = _read(plex, tmp_path, store)
        assert result["status"] == "read" and result["dropped_plays"] == 0, result
    assert _plays(store) == {1: 1}
    assert not _accounts(tmp_path)["Listener A"]["in_last_read"]


# ---- one path per item ---------------------------------------------------------------------------
def _surfaces(tmp_path: Path, plex: FakePlex, name: str) -> tuple[int, int, bool]:
    """A path's plays in the figures, in its track details, and whether it is Played."""

    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    snapshot = store.snapshot("config-1")
    assert snapshot is not None
    path = _key(tmp_path, name)
    found = plays_by_path(snapshot, EVERYONE).by_path.get(path)
    facts = store.track("config-1", path)
    details = 0 if facts is None else sum(track_play_counts(facts))
    played = path in json.loads(store.library_paths("config-1", "played"))
    return (0 if found is None else found.total), details, played


def test_two_items_on_one_path_add_up_on_every_surface(tmp_path: Path) -> None:
    plex = FakePlex(
        tracks=[
            FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"], plays=2),
            FakeTrack("2", [f"{PLEX_ROOT}/one.mp3"], plays=3),
        ],
        history=[FakeHistory(1, 2, "2", NOW - DAY)],
    )
    assert _surfaces(tmp_path, plex, "one.mp3") == (5, 5, True)


def test_a_two_file_item_counts_once_on_its_first_file(tmp_path: Path) -> None:
    plex = FakePlex(
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3", f"{PLEX_ROOT}/two.mp3"], plays=2)],
        history=[FakeHistory(1, 1, "1", NOW - DAY)],
    )
    assert _surfaces(tmp_path, plex, "one.mp3") == (2, 2, True)
    assert _surfaces(tmp_path, plex, "two.mp3") == (0, 0, False)


@pytest.mark.parametrize("admin", [True, None])
def test_a_carried_play_count_and_the_old_items_history_are_not_added(
    tmp_path: Path, admin: bool | None
) -> None:
    # 0.8.64 (review T1011d): Plex gave the file a new item and kept its play count, while the
    # history still names the old item: the same two plays, counted once (the larger), whether
    # or not the token's account is known.
    plex = FakePlex(
        admin=admin,
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"], plays=2)],
        history=[FakeHistory(key, 1, "1", NOW - key * DAY) for key in (1, 2)],
    )
    assert _surfaces(tmp_path, plex, "one.mp3") == (2, 2, True)
    plex.tracks[0].rating_key = "9"
    assert _surfaces(tmp_path, plex, "one.mp3") == (2, 2, True)


# ---- an earlier 0.8.64 build's cache -------------------------------------------------------------
def test_a_cache_without_the_listed_accounts_still_reads_before_the_next_write(
    tmp_path: Path,
) -> None:
    # 0.8.64 (review T1011d): the cache opens read-only, so a column added later is missing
    # until the next read writes; the published read, the status and the Played filter stay.
    plex = FakePlex(
        tracks=[FakeTrack("1", [f"{PLEX_ROOT}/one.mp3"], plays=1)],
        history=[FakeHistory(1, 1, "1", NOW - DAY)],
    )
    store = PlexPlaysStore(tmp_path / "cache")
    assert _read(plex, tmp_path, store)["status"] == "read"
    with closing(sqlite3.connect(store.path)) as db, db:
        db.execute("ALTER TABLE reads DROP COLUMN visible")
    earlier = PlexPlaysStore(tmp_path / "cache")
    read = earlier.published("config-1")
    assert read is not None and read.visible is None
    assert all(item["in_last_read"] for item in _accounts(tmp_path).values())
    played = json.loads(earlier.library_paths("config-1", "played"))
    assert _key(tmp_path, "one.mp3") in played
